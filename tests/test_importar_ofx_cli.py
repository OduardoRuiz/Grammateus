"""Testes do comando importar_ofx. Pasta temporária e dados FALSOS."""

from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select

from grammateus.modulos.financeiro.modelos import ArquivoImportado, Transacao
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.config import Configuracao
from scripts import importar_ofx
from scripts.importar_ofx import ArquivoDeEntradaInvalido, main, resolver_arquivo

OFX = (
    "<OFX>\n<BANKACCTFROM>\n<ACCTID>98765-4\n</BANKACCTFROM>\n<STMTTRN>\n"
    "<DTPOSTED>20261207100000\n<TRNAMT>-4.00\n<FITID>1\n"
    "<MEMO>PIX TRANSF FLAVIO 07 12\n</STMTTRN>\n</OFX>\n"
)
HOJE = date(2026, 1, 2)  # de propósito diferente de "hoje de verdade"


@pytest.fixture
def config(tmp_path: Path) -> Configuracao:
    (tmp_path / "entrada").mkdir()
    (tmp_path / "entrada" / "extrato.ofx").write_bytes(OFX.encode("cp1252"))
    return Configuracao(_env_file=None, pasta_dados=tmp_path, anon={"conta_itau": "98765-4"})


def _linhas(config: Configuracao) -> list[Transacao]:
    with criar_fabrica_sessao(criar_motor(config.caminho_banco))() as sessao:
        return list(sessao.scalars(select(Transacao)))


def test_importa_e_grava_no_banco(config, capsys):
    assert main(["extrato.ofx"], config, HOJE) == 0
    saida = capsys.readouterr().out
    assert "Importado na conta_itau: 1 lidas, 1 novas, 0 já existiam." in saida
    assert "apague o original" in saida
    assert [(t.valor_centavos, t.contraparte) for t in _linhas(config)] == [(-400, "FLAVIO")]
    with criar_fabrica_sessao(criar_motor(config.caminho_banco))() as sessao:
        assert sessao.scalar(select(ArquivoImportado.importado_em)) == HOJE


def test_nao_apaga_nem_altera_o_original(config):
    caminho = config.pasta_entrada / "extrato.ofx"
    antes = caminho.read_bytes()
    main(["extrato.ofx"], config, HOJE)
    assert caminho.read_bytes() == antes


def test_reimportar_o_mesmo_arquivo_avisa_e_nao_duplica(config, capsys):
    main(["extrato.ofx"], config, HOJE)
    capsys.readouterr()
    assert main(["extrato.ofx"], config, HOJE) == 1
    assert "já foi importado" in capsys.readouterr().out
    assert len(_linhas(config)) == 1


def test_conta_nao_registrada_nao_grava(tmp_path, capsys):
    (tmp_path / "entrada").mkdir()
    (tmp_path / "entrada" / "x.ofx").write_bytes(OFX.encode("cp1252"))
    config = Configuracao(_env_file=None, pasta_dados=tmp_path, anon={"conta_outra": "11111-1"})
    assert main(["x.ofx"], config, HOJE) == 1
    saida = capsys.readouterr().out
    assert "não está registrada" in saida and "98765" not in saida
    assert _linhas(config) == []


def test_sem_valores_para_anonimizar_nao_importa(tmp_path, capsys):
    (tmp_path / "entrada").mkdir()
    (tmp_path / "entrada" / "x.ofx").write_bytes(OFX.encode("cp1252"))
    config = Configuracao(_env_file=None, pasta_dados=tmp_path)
    assert main(["x.ofx"], config, HOJE) == 1
    assert "Nenhum valor para anonimizar" in capsys.readouterr().out


@pytest.mark.parametrize("nome", ["../extrato.ofx", "sub/extrato.ofx", "C:\\x.ofx", ""])
def test_so_aceita_nome_sem_pasta(config, nome, capsys):
    assert main([nome], config, HOJE) == 1
    assert "só o nome do arquivo" in capsys.readouterr().out


def test_arquivo_inexistente_na_pasta_de_entrada(config, capsys):
    assert main(["nao_existe.ofx"], config, HOJE) == 1
    assert "Arquivo não encontrado" in capsys.readouterr().out


def test_resolver_arquivo(tmp_path):
    (tmp_path / "a.ofx").write_text("x")
    assert resolver_arquivo(tmp_path, "a.ofx") == tmp_path / "a.ofx"
    with pytest.raises(ArquivoDeEntradaInvalido):
        resolver_arquivo(tmp_path, "..")


def test_argumentos_errados_mostram_uso(capsys):
    assert main([]) == 2
    assert main(["a", "b"]) == 2
    assert "Uso" in capsys.readouterr().out


def test_erro_inesperado_nao_mostra_detalhes_e_desfaz(config, monkeypatch, capsys):
    def explode(*_args, **_kwargs):
        raise RuntimeError("segredo 111.444.777-35")

    monkeypatch.setattr(importar_ofx, "importar_ofx", explode)
    assert main(["extrato.ofx"], config, HOJE) == 1
    saida = capsys.readouterr().out
    assert "RuntimeError" in saida and "111.444" not in saida
    assert _linhas(config) == []


def test_arquivo_invalido_nao_importa(config, capsys):
    (config.pasta_entrada / "ruim.ofx").write_bytes(b"nada de ofx")
    assert main(["ruim.ofx"], config, HOJE) == 1
    assert "sem número de conta" in capsys.readouterr().out
