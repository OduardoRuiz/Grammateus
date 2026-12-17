"""Testes do banco de demonstração. Tudo inventado; banco em memória ou pasta temporária."""

from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import func, select

from grammateus.modulos.financeiro.modelos import ArquivoImportado, Conta, Transacao
from grammateus.modulos.financeiro.servicos.consultas import periodo_do_mes, resumo_do_periodo
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from scripts import popular_demo
from scripts.popular_demo import (
    MESES_COMPLETOS,
    _compras_do_cartao,
    _dia,
    _lancamentos_do_banco,
    _meses_do_demo,
    main,
    popular,
)

HOJE = date(2026, 12, 13)


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        yield s


@pytest.fixture
def config(tmp_path: Path) -> Configuracao:
    return Configuracao(_env_file=None, pasta_dados=tmp_path)


def _resumo(sessao, ano, mes):
    return resumo_do_periodo(sessao, periodo_do_mes(ano, mes))


# ---------- o que é gerado ----------


def test_meses_do_demo_sao_12_completos_mais_o_atual():
    meses = _meses_do_demo(HOJE)
    assert len(meses) == MESES_COMPLETOS + 1
    assert (meses[0], meses[-2], meses[-1]) == ((2025, 12), (2026, 11), (2026, 12))


def test_meses_do_demo_atravessam_a_virada_do_ano():
    assert _meses_do_demo(date(2026, 1, 20))[-3:] == [(2025, 11), (2025, 12), (2026, 1)]


def test_mesmos_dados_para_a_mesma_data():
    assert _lancamentos_do_banco(2026, 5) == _lancamentos_do_banco(2026, 5)
    assert _compras_do_cartao(2026, 5) == _compras_do_cartao(2026, 5)
    assert _lancamentos_do_banco(2026, 5) != _lancamentos_do_banco(2026, 6)


def test_dia_31_em_mes_curto_vira_o_ultimo_dia():
    assert _dia(2026, 4, 31) == date(2026, 4, 30)
    assert _dia(2026, 2, 31) == date(2026, 2, 28)


def test_fatura_paga_do_mes_e_o_total_do_cartao_do_mes_anterior():
    pagamento = [x for x in _lancamentos_do_banco(2026, 6) if x[2] == "FATURA PAGA"]
    esperado = sum(v for _, d, v in _compras_do_cartao(2026, 5) if not d.startswith("Pagamento"))
    assert [p[1] for p in pagamento] == [-esperado]


def test_janeiro_olha_a_fatura_de_dezembro_do_ano_anterior():
    [pagamento] = [x for x in _lancamentos_do_banco(2026, 1) if x[2] == "FATURA PAGA"]
    esperado = sum(v for _, d, v in _compras_do_cartao(2025, 12) if not d.startswith("Pagamento"))
    assert pagamento[1] == -esperado


# ---------- popular ----------


def test_popular_importa_banco_e_cartao(sessao):
    r = popular(sessao, HOJE)
    assert r.meses == 13
    assert r.lancamentos_banco > 200 and r.lancamentos_cartao > 100
    assert sessao.scalar(select(func.count()).select_from(Transacao)) == r.lancamentos_banco + r.lancamentos_cartao
    assert {(c.rotulo, c.tipo) for c in sessao.scalars(select(Conta))} == {
        ("conta_demo", "conta"),
        ("cartao_demo", "cartao"),
    }


def test_nada_depois_de_hoje(sessao):
    popular(sessao, HOJE)
    assert sessao.scalar(select(func.max(Transacao.data))) <= HOJE


def test_o_proprio_dia_de_hoje_entra(sessao):
    popular(sessao, date(2026, 12, 5))  # dia do salário e do Spotify
    assert sessao.scalar(select(func.max(Transacao.data)).where(Transacao.data >= date(2026, 12, 1))) == date(2026, 12, 5)
    nomes = {t.contraparte for t in sessao.scalars(select(Transacao).where(Transacao.data == date(2026, 12, 5)))}
    assert "SPOTIFY STOCKHOLM" in nomes  # compra do cartão no dia
    descricoes = [d for d in sessao.scalars(select(Transacao.descricao).where(Transacao.data == date(2026, 12, 5)))]
    assert "TED SALARIO EMPRESA ALFA" in descricoes  # lançamento do banco no dia


def test_mes_atual_sem_compras_ainda_no_cartao_nao_gera_fatura(sessao):
    popular(sessao, date(2026, 11, 2))  # a primeira compra de novembro é no dia 5
    novembro = select(func.count()).select_from(Transacao).join(Conta, Conta.id == Transacao.conta_id).where(
        Conta.tipo == "cartao", Transacao.data >= date(2026, 11, 1)
    )
    assert sessao.scalar(novembro) == 0
    assert sessao.scalar(select(func.max(Transacao.data))) <= date(2026, 11, 2)


def test_primeiro_dia_do_mes_nao_quebra_sem_compras_no_cartao(sessao):
    r = popular(sessao, date(2026, 12, 1))
    assert sessao.scalar(select(func.max(Transacao.data))) <= date(2026, 12, 1)
    assert r.lancamentos_banco > 0


def test_so_os_primeiros_meses_ficam_sem_fatura_do_cartao(sessao):
    popular(sessao, HOJE)
    meses = _meses_do_demo(HOJE)
    com_cartao = {
        (d.year, d.month)
        for d in sessao.scalars(
            select(Transacao.data).join(Conta, Conta.id == Transacao.conta_id).where(Conta.tipo == "cartao")
        )
    }
    assert [m in com_cartao for m in meses] == [False] * 3 + [True] * 10
    assert meses[3] == (2026, 3)  # dez/2025, jan e fev/2026 ficam sem cartão


def test_fatura_conta_nos_meses_sem_cartao_e_some_nos_outros(sessao):
    popular(sessao, HOJE)
    sem_cartao, com_cartao = _resumo(sessao, 2026, 1), _resumo(sessao, 2026, 6)
    assert sem_cartao.fatura_paga_centavos > 0 and sem_cartao.fatura_ja_detalhada_centavos == 0
    assert com_cartao.fatura_paga_centavos == 0 and com_cartao.fatura_ja_detalhada_centavos > 0


def test_mes_atual_e_parcial_e_a_fatura_de_dia_14_ainda_nao_saiu(sessao):
    popular(sessao, HOJE)
    atual = _resumo(sessao, 2026, 12)
    assert atual.fatura_paga_centavos == 0 and atual.fatura_ja_detalhada_centavos == 0
    assert atual.gastos_centavos > 0


def test_nome_do_titular_abreviado_e_anonimizado(sessao):
    popular(sessao, HOJE)
    textos = " ".join(f"{t.descricao} {t.contraparte}" for t in sessao.scalars(select(Transacao)))
    assert "Beltrano" not in textos.title() and "SOUZA" not in textos
    assert "[NOME DEMO]" in textos


def test_pagamento_com_saldo_nao_vira_lancamento(sessao):
    popular(sessao, HOJE)
    assert sessao.scalar(select(func.count()).select_from(Transacao).where(Transacao.descricao.ilike("pagamento%"))) == 0


def test_estorno_do_cartao_existe_como_devolucao(sessao):
    popular(sessao, HOJE)
    assert sessao.scalar(select(func.count()).select_from(Transacao).where(Transacao.operacao == "DEV CARTAO")) > 0


def test_arquivos_registrados(sessao):
    popular(sessao, HOJE)
    assert sessao.scalar(select(func.count()).select_from(ArquivoImportado)) == 13 + 10


def test_duas_execucoes_dao_o_mesmo_resultado():
    totais = []
    for _ in range(2):
        motor = criar_motor()
        criar_tabelas(motor)
        with criar_fabrica_sessao(motor)() as s:
            popular(s, HOJE)
            totais.append(s.scalar(select(func.sum(Transacao.valor_centavos))))
    assert totais[0] == totais[1]


# ---------- o comando ----------


def test_comando_cria_o_banco_na_pasta_demo_e_nao_toca_no_real(config, capsys):
    assert main([], config, HOJE) == 0
    assert (config.pasta_dados / "demo" / "banco_demo.sqlite").is_file()
    assert not config.caminho_banco.exists()
    saida = capsys.readouterr().out
    assert "13 meses" in saida and "demonstração criado" in saida


def test_comando_nao_recria_sem_pedir(config, capsys):
    main([], config, HOJE)
    capsys.readouterr()
    assert main([], config, HOJE) == 1
    assert "--refazer" in capsys.readouterr().out


def test_comando_refazer_recria_do_zero(config):
    main([], config, HOJE)
    caminho = config.pasta_dados / "demo" / "banco_demo.sqlite"
    antes = caminho.stat().st_mtime_ns
    assert main(["--refazer"], config, HOJE) == 0
    with criar_fabrica_sessao(criar_motor(caminho))() as s:
        assert s.scalar(select(func.count()).select_from(ArquivoImportado)) == 13 + 10
    assert caminho.stat().st_mtime_ns >= antes


def test_refazer_so_apaga_o_banco_de_demonstracao(config):
    (config.pasta_dados / "demo").mkdir()
    (config.pasta_dados / "demo" / "banco_demo.sqlite").write_bytes(b"velho")
    real = config.caminho_banco
    real.write_bytes(b"real")
    outro = config.pasta_dados / "demo" / "anotacao.txt"
    outro.write_text("meu")
    assert main(["--refazer"], config, HOJE) == 0
    assert real.read_bytes() == b"real" and outro.read_text() == "meu"


def test_refazer_tambem_limpa_sobras_do_wal(config):
    pasta = config.pasta_dados / "demo"
    pasta.mkdir()
    (pasta / "banco_demo.sqlite").write_bytes(b"velho")
    (pasta / "banco_demo.sqlite-wal").write_bytes(b"lixo-velho")
    (pasta / "banco_demo.sqlite-shm").write_bytes(b"lixo-velho")
    assert main(["--refazer"], config, HOJE) == 0
    for sobra in ("banco_demo.sqlite-wal", "banco_demo.sqlite-shm"):
        assert not (pasta / sobra).exists() or (pasta / sobra).read_bytes() != b"lixo-velho"


def test_refazer_apaga_as_sobras_ANTES_de_abrir_o_banco_novo(config, monkeypatch):
    pasta = config.pasta_dados / "demo"
    pasta.mkdir()
    for nome in ("banco_demo.sqlite", "banco_demo.sqlite-wal", "banco_demo.sqlite-shm"):
        (pasta / nome).write_bytes(b"velho")
    visto = {}
    original = popular_demo.criar_motor

    def espia(caminho):
        visto["antes"] = sorted(p.name for p in pasta.iterdir())
        return original(caminho)

    monkeypatch.setattr(popular_demo, "criar_motor", espia)
    assert main(["--refazer"], config, HOJE) == 0
    assert visto["antes"] == []


def test_sessao_e_fechada_no_fim(config, monkeypatch):
    fechadas = []
    original = popular_demo.criar_fabrica_sessao

    def fabrica(motor):
        criar = original(motor)

        def nova():
            sessao = criar()
            fechar = sessao.close
            sessao.close = lambda: (fechadas.append(True), fechar())[1]
            return sessao

        return nova

    monkeypatch.setattr(popular_demo, "criar_fabrica_sessao", fabrica)
    assert main([], config, HOJE) == 0
    assert fechadas == [True]


def test_argumentos_errados_mostram_uso(config, capsys):
    assert main(["--outra"], config, HOJE) == 2
    assert main(["--refazer", "x"], config, HOJE) == 2
    assert main(["--refazer", "--refazer"], config, HOJE) == 2
    assert "Uso" in capsys.readouterr().out


def test_erro_inesperado_nao_mostra_detalhes(config, monkeypatch, capsys):
    def explode(*_a, **_k):
        raise RuntimeError("segredo 111.444.777-35")

    monkeypatch.setattr(popular_demo, "popular", explode)
    assert main([], config, HOJE) == 1
    saida = capsys.readouterr().out
    assert "RuntimeError" in saida and "111.444" not in saida


def test_sem_data_usa_a_de_hoje(config, monkeypatch, capsys):
    capturado = {}

    def espia(sessao, hoje):
        capturado["hoje"] = hoje
        return popular_demo.ResultadoDemo(meses=0, lancamentos_banco=0, lancamentos_cartao=0)

    monkeypatch.setattr(popular_demo, "popular", espia)
    assert main([], config) == 0
    assert capturado["hoje"] == date.today()


def test_demo_tem_os_casos_que_exercitam_o_painel(sessao):
    """Estorno, compra fora do comum, e o 'Pagamento Com Saldo' ignorado pelo importador."""
    popular(sessao, HOJE)
    operacoes = {o for (o,) in sessao.execute(select(Transacao.operacao).distinct())}
    assert {"COMPRA CARTAO", "DEV CARTAO", "FATURA PAGA"} <= operacoes
    assert sessao.scalar(select(func.count()).where(Transacao.contraparte == "ESTORNO PETZ DIGITAL")) >= 1
    assert sessao.scalar(select(func.min(Transacao.valor_centavos)).where(Transacao.operacao == "COMPRA CARTAO")) <= -59900
    assert sessao.scalar(select(func.count()).where(Transacao.contraparte.like("PAGAMENTO COM SALDO%"))) == 0


def test_demo_cartao_so_nos_meses_depois_dos_tres_primeiros(sessao):
    popular(sessao, HOJE)
    meses = _meses_do_demo(HOJE)
    com_cartao = {
        (d.year, d.month) for (d,) in sessao.execute(select(Transacao.data).where(Transacao.operacao == "COMPRA CARTAO"))
    }
    assert len(meses) == 13
    assert not com_cartao & set(meses[:3])
    assert set(meses[3:12]) <= com_cartao <= set(meses[3:])
