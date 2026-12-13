"""Testes do comando importar_cartao. Pasta temporária e dados FALSOS."""

from datetime import date
from pathlib import Path

import pytest
from fatura_falsa import fatura_exemplo
from sqlalchemy import select

from grammateus.modulos.financeiro.modelos import ArquivoImportado, Conta, Transacao
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.config import Configuracao
from scripts import importar_cartao
from scripts.importar_cartao import main

HOJE = date(2026, 1, 2)  # de propósito diferente de "hoje de verdade"
LANCAMENTOS = [(46266, "Loja Teste", 10.0), (46266, "Pagamento Com Saldo", -5.0)]


@pytest.fixture
def config(tmp_path: Path) -> Configuracao:
    (tmp_path / "entrada").mkdir()
    (tmp_path / "entrada" / "fatura.xlsx").write_bytes(fatura_exemplo(LANCAMENTOS, final="7777", subtotal=10.0))
    return Configuracao(_env_file=None, pasta_dados=tmp_path, anon={"cartao_itau": "7777", "nome_eduardo": "Beltrano Álvaro+de Tal Souza"})


def _consulta(config: Configuracao, modelo, *colunas):
    with criar_fabrica_sessao(criar_motor(config.caminho_banco))() as sessao:
        return list(sessao.execute(select(*colunas or (modelo,))).all())


def test_importa_e_grava_como_cartao(config, capsys):
    assert main(["fatura.xlsx"], config, HOJE) == 0
    saida = capsys.readouterr().out
    assert "Importado na cartao_itau: 1 lidas, 1 novas, 0 já existiam." in saida
    assert "apague o original" in saida
    assert _consulta(config, Transacao, Transacao.valor_centavos, Transacao.contraparte) == [(-1000, "LOJA TESTE")]
    assert _consulta(config, Conta, Conta.rotulo, Conta.tipo) == [("cartao_itau", "cartao")]
    assert _consulta(config, ArquivoImportado, ArquivoImportado.importado_em) == [(HOJE,)]


def test_nao_apaga_nem_altera_o_original(config):
    caminho = config.pasta_entrada / "fatura.xlsx"
    antes = caminho.read_bytes()
    main(["fatura.xlsx"], config, HOJE)
    assert caminho.read_bytes() == antes


def test_reimportar_avisa_e_nao_duplica(config, capsys):
    main(["fatura.xlsx"], config, HOJE)
    capsys.readouterr()
    assert main(["fatura.xlsx"], config, HOJE) == 1
    assert "já foi importado" in capsys.readouterr().out
    assert len(_consulta(config, Transacao)) == 1


def test_cartao_nao_registrado_nao_grava_e_nao_mostra_o_final(tmp_path, capsys):
    (tmp_path / "entrada").mkdir()
    (tmp_path / "entrada" / "f.xlsx").write_bytes(fatura_exemplo(LANCAMENTOS, final="7777"))
    config = Configuracao(_env_file=None, pasta_dados=tmp_path, anon={"cartao_outro": "1111"})
    assert main(["f.xlsx"], config, HOJE) == 1
    saida = capsys.readouterr().out
    assert "não está registrado" in saida and "7777" not in saida
    assert _consulta(config, Transacao) == []


def test_subtotal_que_nao_bate_nao_grava(tmp_path, capsys):
    (tmp_path / "entrada").mkdir()
    (tmp_path / "entrada" / "f.xlsx").write_bytes(fatura_exemplo(LANCAMENTOS, subtotal=99.0))
    config = Configuracao(_env_file=None, pasta_dados=tmp_path, anon={"cartao_itau": "7777"})
    assert main(["f.xlsx"], config, HOJE) == 1
    assert "não bate com o Subtotal" in capsys.readouterr().out
    assert _consulta(config, Transacao) == []


def test_arquivo_que_nao_e_xlsx_nao_importa(config, capsys):
    (config.pasta_entrada / "ruim.xlsx").write_bytes(b"nada")
    assert main(["ruim.xlsx"], config, HOJE) == 1
    assert "não é um xlsx válido" in capsys.readouterr().out


@pytest.mark.parametrize("nome", ["../fatura.xlsx", "sub/fatura.xlsx", "C:\\x.xlsx", ""])
def test_so_aceita_nome_sem_pasta(config, nome, capsys):
    assert main([nome], config, HOJE) == 1
    assert "só o nome do arquivo" in capsys.readouterr().out


def test_arquivo_inexistente(config, capsys):
    assert main(["nao_existe.xlsx"], config, HOJE) == 1
    assert "Arquivo não encontrado" in capsys.readouterr().out


def test_argumentos_errados_mostram_uso(capsys):
    assert main([]) == 2
    assert "importar_cartao" in capsys.readouterr().out


@pytest.fixture
def sessoes_fechadas(monkeypatch) -> list[bool]:
    """Espia a sessão do comando: guarda True cada vez que ela é fechada."""
    from scripts import comum

    fechadas: list[bool] = []
    original = comum.criar_fabrica_sessao

    def fabrica(motor):
        criar = original(motor)

        def nova():
            sessao = criar()
            fechar = sessao.close
            sessao.close = lambda: (fechadas.append(True), fechar())[1]
            return sessao

        return nova

    monkeypatch.setattr(comum, "criar_fabrica_sessao", fabrica)
    return fechadas


def test_sessao_e_fechada_ao_fim_com_sucesso(config, sessoes_fechadas):
    assert main(["fatura.xlsx"], config, HOJE) == 0
    assert sessoes_fechadas == [True]


def test_sessao_e_fechada_tambem_quando_da_erro(config, sessoes_fechadas):
    (config.pasta_entrada / "ruim.xlsx").write_bytes(b"nada")
    assert main(["ruim.xlsx"], config, HOJE) == 1
    assert sessoes_fechadas == [True]


def test_erro_inesperado_nao_mostra_detalhes_e_desfaz(config, monkeypatch, capsys):
    def explode(*_args, **_kwargs):
        raise RuntimeError("segredo 111.444.777-35")

    monkeypatch.setattr(importar_cartao, "importar_fatura", explode)
    assert main(["fatura.xlsx"], config, HOJE) == 1
    saida = capsys.readouterr().out
    assert "RuntimeError" in saida and "111.444" not in saida
    assert _consulta(config, Transacao) == []
