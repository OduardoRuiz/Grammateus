"""Testes dos comandos novos: importar/revisar contrato, backup e Telegram. Tudo FALSO."""

import json
import sqlite3
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import select

from grammateus.modulos.contratos.modelos import Contrato, Trecho
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from scripts import backup as cmd_backup
from scripts import importar_contrato, revisar_contrato
from scripts import telegram as cmd_telegram
from tests.contrato_falso import FICHA, TEXTO, EmbeddingsFalso, resposta_ficha
from tests.llm_falso import LLMFalso, texto

HOJE = date(2026, 7, 10)
ANON = {"cpf_eduardo": "111.444.777-35", "nome_eduardo": "Beltrano Álvaro+de Tal Souza"}


@pytest.fixture
def config(tmp_path: Path) -> Configuracao:
    (tmp_path / "entrada").mkdir()
    (tmp_path / "entrada" / "plano.md").write_text(TEXTO, encoding="utf-8")
    return Configuracao(_env_file=None, pasta_dados=tmp_path, anon=ANON)


def _contratos(config):
    with criar_fabrica_sessao(criar_motor(config.caminho_banco))() as s:
        return s.scalars(select(Contrato)).all(), s.scalars(select(Trecho)).all()


def _importar(config, args=("plano.md", "plano_saude", "plano de saúde"), llm=None):
    return importar_contrato.main(list(args), config, HOJE, llm or LLMFalso([resposta_ficha()]), EmbeddingsFalso())


# ---------- importar_contrato ----------


def test_importa_contrato_e_avisa_para_revisar(config, capsys):
    assert _importar(config) == 0
    saida = capsys.readouterr().out
    assert "Importado 'plano_saude': 4 trechos, embeddings: sim." in saida and "NÃO está revisada" in saida
    assert "apague o original" in saida
    contratos, trechos = _contratos(config)
    assert len(contratos) == 1 and len(trechos) == 4 and not contratos[0].ficha_revisada
    assert "Beltrano" not in " ".join(t.texto for t in trechos)


def test_importacao_nao_apaga_nem_altera_o_original(config):
    caminho = config.pasta_entrada / "plano.md"
    antes = caminho.read_bytes()
    _importar(config)
    assert caminho.read_bytes() == antes


def test_importacao_e_idempotente(config, capsys):
    _importar(config)
    capsys.readouterr()
    assert _importar(config, llm=LLMFalso([resposta_ficha()])) == 1
    assert "já foi importado" in capsys.readouterr().out and len(_contratos(config)[0]) == 1


def test_ficha_ruim_da_ia_nao_grava_nada(config, capsys):
    assert _importar(config, llm=LLMFalso([texto("sem json")])) == 1
    assert "Não importei nada" in capsys.readouterr().out
    contratos, trechos = _contratos(config)
    assert contratos == [] and trechos == []


@pytest.mark.parametrize("args", [(), ("a", "b"), ("a", "b", "c", "d")])
def test_uso_errado(config, args, capsys):
    assert importar_contrato.main(list(args), config) == 2 and "Uso:" in capsys.readouterr().out


def test_arquivo_fora_da_pasta_de_entrada_e_recusado(config, capsys):
    assert _importar(config, args=("../plano.md", "plano_saude", "t")) == 1
    assert _importar(config, args=("nao_existe.md", "plano_saude", "t")) == 1


def test_sem_valores_anon_recusa(tmp_path, capsys):
    (tmp_path / "entrada").mkdir()
    (tmp_path / "entrada" / "p.md").write_text(TEXTO, encoding="utf-8")
    cfg = Configuracao(_env_file=None, pasta_dados=tmp_path)
    assert importar_contrato.main(["p.md", "abc", "t"], cfg, HOJE, LLMFalso([]), None) == 1
    assert "ANON__" in capsys.readouterr().out


def test_sem_chave_da_api_diz_o_que_falta(config, capsys):
    assert importar_contrato.main(["plano.md", "abc", "t"], config, HOJE) == 1
    assert "MISTRAL_CHAVE_API" in capsys.readouterr().out


def test_erro_inesperado_nao_vaza_detalhe(config, capsys):
    class Bomba:
        def conversar(self, m, f):
            raise RuntimeError("segredo-do-erro")

    assert importar_contrato.main(["plano.md", "abc", "t"], config, HOJE, Bomba(), None) == 1
    saida = capsys.readouterr().out
    assert "RuntimeError" in saida and "segredo" not in saida


# ---------- revisar_contrato ----------


def test_revisar_mostra_aprova_e_substitui(config, capsys):
    _importar(config)
    capsys.readouterr()
    assert revisar_contrato.main(["plano_saude"], config) == 0
    saida = capsys.readouterr().out
    assert "revisada: NÃO" in saida and '"vigencia_meses": 12' in saida

    assert revisar_contrato.main(["plano_saude", "--aprovar"], config) == 0
    revisar_contrato.main(["plano_saude"], config)
    assert "revisada: sim" in capsys.readouterr().out

    (config.pasta_entrada / "nova.json").write_text(json.dumps({**FICHA, "vigencia_meses": 24}), encoding="utf-8")
    assert revisar_contrato.main(["plano_saude", "--substituir", "nova.json"], config) == 0
    revisar_contrato.main(["plano_saude"], config)
    saida = capsys.readouterr().out
    assert "revisada: NÃO" in saida and '"vigencia_meses": 24' in saida


def test_revisar_ficha_invalida_nao_altera(config, capsys):
    _importar(config)
    (config.pasta_entrada / "ruim.json").write_text('{"inicio": "valor-secreto"}', encoding="utf-8")
    assert revisar_contrato.main(["plano_saude", "--substituir", "ruim.json"], config) == 1
    saida = capsys.readouterr().out
    assert "inválidos" in saida and "secreto" not in saida
    assert json.loads(_contratos(config)[0][0].ficha_json)["vigencia_meses"] == 12


def test_revisar_contrato_inexistente(config, capsys):
    assert revisar_contrato.main(["nada"], config) == 1
    assert "Não há contrato" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args", [[], ["a", "--aprovar", "x"], ["a", "--substituir"], ["a", "--outra"], ["a", "b"], ["a", "--aprovar", "--aprovar", "x"]]
)
def test_revisar_uso_errado(config, args, capsys):
    assert revisar_contrato.main(args, config) == 2 and "Uso:" in capsys.readouterr().out


# ---------- backup (comando) ----------


@pytest.fixture
def config_backup(tmp_path: Path) -> Configuracao:
    banco = tmp_path / "banco.sqlite"
    ligacao = sqlite3.connect(banco)
    ligacao.execute("CREATE TABLE t (x TEXT)")
    ligacao.execute("INSERT INTO t VALUES ('alfa')")
    ligacao.commit()
    ligacao.close()
    return Configuracao(
        _env_file=None, pasta_dados=tmp_path, backup_senha="senha-falsa-de-teste-123", backup_destino=tmp_path.parent / (tmp_path.name + "_bk")
    )


def test_comando_backup_cria_e_restaura(config_backup, tmp_path, capsys):
    assert cmd_backup.main([], config_backup, datetime(2026, 12, 15, 3, 0, 0)) == 0
    saida = capsys.readouterr().out
    assert "grammateus-backup-20261215-030000.bin" in saida and "Backups guardados: 1." in saida
    arquivo = config_backup.backup_destino / "grammateus-backup-20261215-030000.bin"
    assert cmd_backup.main(["--restaurar", str(arquivo), str(tmp_path / "novo")], pedir_senha=lambda: "senha-falsa-de-teste-123") == 0
    ligacao = sqlite3.connect(tmp_path / "novo" / "banco.sqlite")
    assert ligacao.execute("SELECT x FROM t").fetchall() == [("alfa",)]
    ligacao.close()


def test_comando_backup_senha_errada_na_restauracao(config_backup, tmp_path, capsys):
    cmd_backup.main([], config_backup, datetime(2026, 12, 15, 3, 0, 0))
    arquivo = next(config_backup.backup_destino.iterdir())
    assert cmd_backup.main(["--restaurar", str(arquivo), str(tmp_path / "n")], pedir_senha=lambda: "outra-senha-qualquer") == 1
    assert "Senha errada" in capsys.readouterr().out


def test_comando_backup_sem_configuracao(tmp_path, capsys):
    cfg = Configuracao(_env_file=None, pasta_dados=tmp_path)
    assert cmd_backup.main([], cfg) == 1 and "BACKUP_SENHA" in capsys.readouterr().out


def test_comando_backup_sem_banco(tmp_path, capsys):
    cfg = Configuracao(_env_file=None, pasta_dados=tmp_path, backup_senha="senha-falsa-de-teste-123", backup_destino=tmp_path / "bk")
    assert cmd_backup.main([], cfg) == 1 and "não existe" in capsys.readouterr().out


@pytest.mark.parametrize("args", [["--x"], ["--restaurar"], ["--restaurar", "a"], ["--restaurar", "a", "b", "c"]])
def test_comando_backup_uso_errado(args, capsys):
    assert cmd_backup.main(args, None) == 2 and "Uso:" in capsys.readouterr().out


def test_comando_backup_restaurar_arquivo_inexistente(tmp_path, capsys):
    assert cmd_backup.main(["--restaurar", str(tmp_path / "nao.bin"), str(tmp_path / "n")], pedir_senha=lambda: "x") == 2


def test_backup_senha_curta_no_env_e_recusada(tmp_path, capsys):
    cfg = Configuracao(_env_file=None, pasta_dados=tmp_path, backup_senha="curta", backup_destino=tmp_path / "bk")
    (tmp_path / "banco.sqlite").write_bytes(b"")
    assert cmd_backup.main([], cfg) == 1 and "pelo menos" in capsys.readouterr().out


# ---------- telegram (comando) ----------


def _config_telegram(tmp_path, **mudancas):
    criar_tabelas(criar_motor(tmp_path / "banco.sqlite"))
    base = dict(pasta_dados=tmp_path, anon=ANON, telegram_token="123:falso", telegram_usuario=42)
    return Configuracao(_env_file=None, **{**base, **mudancas})


def test_telegram_prepara_o_bot(tmp_path):
    bot = cmd_telegram.preparar(_config_telegram(tmp_path), LLMFalso([]))
    assert bot._usuario == 42


@pytest.mark.parametrize(
    ("mudanca", "frase"),
    [({"telegram_token": None}, "TELEGRAM_TOKEN"), ({"telegram_usuario": None}, "TELEGRAM_USUARIO"), ({"anon": {}}, "ANON__")],
)
def test_telegram_sem_configuracao(tmp_path, mudanca, frase):
    from grammateus.nucleo.config import ConfiguracaoInvalida

    with pytest.raises(ConfiguracaoInvalida, match=frase):
        cmd_telegram.preparar(_config_telegram(tmp_path, **mudanca), LLMFalso([]))


def test_telegram_sem_banco(tmp_path):
    from grammateus.nucleo.config import ConfiguracaoInvalida

    cfg = Configuracao(_env_file=None, pasta_dados=tmp_path, anon=ANON, telegram_token="1:f", telegram_usuario=1)
    with pytest.raises(ConfiguracaoInvalida, match="banco"):
        cmd_telegram.preparar(cfg, LLMFalso([]))


def test_telegram_main_uso_errado(capsys):
    assert cmd_telegram.main(["x"]) == 2


def test_telegram_cria_a_tabela_de_lembretes_em_banco_antigo(tmp_path):
    """Banco criado antes dos lembretes: o bot cria a tabela que falta ao subir."""
    from sqlalchemy import inspect

    cfg = _config_telegram(tmp_path)
    motor = criar_motor(cfg.caminho_banco)
    from grammateus.modulos.lembretes.modelos import Lembrete

    Lembrete.__table__.drop(motor)
    assert "lembretes" not in inspect(motor).get_table_names()
    cmd_telegram.preparar(cfg, LLMFalso([]))
    assert "lembretes" in inspect(criar_motor(cfg.caminho_banco)).get_table_names()
