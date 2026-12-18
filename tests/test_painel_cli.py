"""Testes do comando que sobe o painel. O servidor de verdade nunca sobe aqui."""

import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from grammateus.modulos.acesso.servicos import login, senha_e_totp
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from scripts import painel
from scripts.painel import ArgumentosInvalidos, BancoNaoEncontrado, main, preparar
from scripts.popular_demo import popular


def _banco(caminho: Path) -> None:
    motor = criar_motor(caminho)
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as sessao:
        popular(sessao, date(2026, 12, 13))
        sessao.commit()
    motor.dispose()


def _logado(app, config: Configuracao, base_url: str = "http://localhost") -> TestClient:
    """O banco real exige login: cria o acesso FALSO no mesmo arquivo e entra (a demonstração não precisa)."""
    segredo, senha = senha_e_totp.gerar_segredo_totp(), "senha-falsa-de-teste-1"
    agora, epoch = datetime(2026, 12, 13, 10, 0), time.time()
    motor = criar_motor(config.caminho_banco)
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as sessao:
        login.configurar(sessao, senha, segredo, senha_e_totp.codigo_totp(segredo, int(epoch // 30) - 1), agora, epoch - 30)
        sessao.commit()
    motor.dispose()
    cliente = TestClient(app, base_url=base_url)
    codigo = senha_e_totp.codigo_totp(segredo, int(epoch // 30))
    assert cliente.post("/api/acesso/entrar", json={"senha": senha, "codigo": codigo}).status_code == 200
    return cliente


@pytest.fixture
def config(tmp_path: Path) -> Configuracao:
    return Configuracao(_env_file=None, pasta_dados=tmp_path)


@pytest.fixture
def com_demo(config) -> Configuracao:
    _banco(config.pasta_dados / "demo" / "banco_demo.sqlite")
    return config


@pytest.fixture
def servidor_falso(monkeypatch) -> dict:
    chamadas: dict = {}
    monkeypatch.setattr(painel.uvicorn, "run", lambda app, **kw: chamadas.update(app=app, **kw))
    return chamadas


# ---------- argumentos ----------


def test_porta_padrao_e_8000(com_demo):
    assert preparar(["--demo"], com_demo)[1] == 8000


def test_porta_escolhida(com_demo):
    assert preparar(["--demo", "--porta", "8010"], com_demo)[1] == 8010
    assert preparar(["--porta", "1024", "--demo"], com_demo)[1] == 1024


@pytest.mark.parametrize(
    "args",
    [["--porta"], ["--porta", "abc"], ["--porta", "80"], ["--porta", "70000"], ["--porta", "-1"],
     ["--rede"], ["--demo", "x"], ["--host", "0.0.0.0"], ["demo"]],
)  # fmt: skip
def test_argumentos_invalidos(com_demo, args):
    with pytest.raises(ArgumentosInvalidos):
        preparar(args, com_demo)


def test_porta_65535_ainda_vale(com_demo):
    assert preparar(["--porta", "65535", "--demo"], com_demo)[1] == 65535
    for porta in ("65536", "1023"):
        with pytest.raises(ArgumentosInvalidos):
            preparar(["--porta", porta, "--demo"], com_demo)


# ---------- qual banco ----------


def test_demo_usa_o_banco_de_demonstracao_e_o_painel_responde(com_demo):
    app, _ = preparar(["--demo"], com_demo)
    d = TestClient(app, base_url="http://localhost").get("/api/historico").json()
    assert len(d["meses"]) >= 13


def test_sem_demo_usa_o_banco_real(config):
    _banco(config.caminho_banco)
    app, _ = preparar([], config)
    assert _logado(app, config).get("/api/historico").status_code == 200


def test_sem_demo_nao_olha_o_banco_de_demonstracao(com_demo):
    with pytest.raises(BancoNaoEncontrado):
        preparar([], com_demo)  # só existe o de demonstração


def test_banco_inexistente_nao_e_criado(config):
    with pytest.raises(BancoNaoEncontrado, match="popular_demo"):
        preparar(["--demo"], config)
    with pytest.raises(BancoNaoEncontrado, match="Importe"):
        preparar([], config)
    assert not config.caminho_banco.exists() and not (config.pasta_dados / "demo").exists()


def test_demo_define_um_limite_se_o_env_nao_tem(com_demo):
    app, _ = preparar(["--demo"], com_demo)
    mentor = TestClient(app, base_url="http://localhost").get("/api/mes").json()["mentor"]
    assert mentor["disponivel"] is True and mentor["limite"]["centavos"] == 700000


def test_demo_respeita_o_limite_do_env(config):
    _banco(config.pasta_dados / "demo" / "banco_demo.sqlite")
    com_limite = Configuracao(_env_file=None, pasta_dados=config.pasta_dados, limite_mensal=Decimal("3000"))
    app, _ = preparar(["--demo"], com_limite)
    mentor = TestClient(app, base_url="http://localhost").get("/api/mes").json()["mentor"]
    assert mentor["limite"]["centavos"] == 300000


def test_sem_demo_nao_inventa_limite(config):
    _banco(config.caminho_banco)
    app, _ = preparar([], config)
    mentor = _logado(app, config).get("/api/mes").json()["mentor"]
    assert mentor["disponivel"] is False


def test_hosts_do_env_chegam_ao_painel(config):
    _banco(config.caminho_banco)
    com_host = Configuracao(_env_file=None, pasta_dados=config.pasta_dados, painel_hosts="meu-pc.exemplo.ts.net")
    app, _ = preparar([], com_host)
    assert _logado(app, com_host, "http://meu-pc.exemplo.ts.net").get("/api/historico").status_code == 200


# ---------- main ----------


def test_main_sobe_so_em_127_0_0_1(com_demo, servidor_falso, capsys):
    assert main(["--demo", "--porta", "8123"], com_demo) == 0
    assert (servidor_falso["host"], servidor_falso["port"]) == ("127.0.0.1", 8123)
    assert "http://127.0.0.1:8123" in capsys.readouterr().out


def test_main_nunca_escuta_na_rede(com_demo, servidor_falso):
    main(["--demo"], com_demo)
    assert servidor_falso["host"] not in ("0.0.0.0", "::", "")  # noqa: S104


def test_main_uso_errado(com_demo, servidor_falso, capsys):
    assert main(["--rede"], com_demo) == 2
    assert "Uso" in capsys.readouterr().out
    assert servidor_falso == {}


def test_main_sem_banco(config, servidor_falso, capsys):
    assert main(["--demo"], config) == 1
    assert "Não subi o painel: Banco não encontrado" in capsys.readouterr().out
    assert servidor_falso == {}


def test_main_erro_inesperado_sem_detalhes(com_demo, servidor_falso, monkeypatch, capsys):
    def explode(*_a, **_k):
        raise RuntimeError("segredo 111.444.777-35")

    monkeypatch.setattr(painel, "criar_app", explode)
    assert main(["--demo"], com_demo) == 1
    saida = capsys.readouterr().out
    assert "RuntimeError" in saida and "111.444" not in saida
    assert servidor_falso == {}


def test_painel_sem_pasta_dados_diz_o_que_falta(monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("PASTA_DADOS", raising=False)
    monkeypatch.setitem(Configuracao.model_config, "env_file", tmp_path / ".env")
    assert main(["--demo"]) == 1
    assert "falta definir PASTA_DADOS no .env" in capsys.readouterr().out


def test_demo_sem_chave_sobe_sem_chat_e_avisa(com_demo, capsys):
    app, _ = preparar(["--demo"], com_demo)
    assert "falta definir MISTRAL_CHAVE_API" in capsys.readouterr().out
    cliente = TestClient(app, base_url="http://localhost")
    assert cliente.get("/api/chat/status").json() == {"disponivel": False}


def test_demo_com_chave_liga_o_chat(com_demo):
    from tests.llm_falso import LLMFalso

    app, _ = preparar(["--demo"], com_demo, llm=LLMFalso([]))
    assert TestClient(app, base_url="http://localhost").get("/api/chat/status").json() == {"disponivel": True}


def test_banco_real_sem_valores_anon_nao_liga_o_chat(config, capsys):
    from tests.llm_falso import LLMFalso

    _banco(config.caminho_banco)
    app, _ = preparar([], config, llm=LLMFalso([]))
    assert "defina os valores ANON__" in capsys.readouterr().out
    assert _logado(app, config).get("/api/chat/status").json() == {"disponivel": False}


def test_banco_real_com_anon_liga_o_chat(config):
    from tests.llm_falso import LLMFalso

    _banco(config.caminho_banco)
    config = config.model_copy(update={"anon": {"CPF_EDUARDO": "111.444.777-35"}})
    app, _ = preparar([], config, llm=LLMFalso([]))
    assert _logado(app, config).get("/api/chat/status").json() == {"disponivel": True}
