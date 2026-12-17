"""Testes da importação da fatura do cartão. Dados FALSOS."""

import hashlib
from datetime import date

import pytest
from fatura_falsa import fatura_exemplo
from sqlalchemy import select

from grammateus.modulos.financeiro.modelos import ArquivoImportado, Conta, Transacao
from grammateus.modulos.financeiro.servicos.importacao import (
    ArquivoJaImportado,
    RotuloDeOutroTipo,
    importar_ofx,
)
from grammateus.modulos.financeiro.servicos.importacao_cartao import (
    CartaoNaoRegistrado,
    SubtotalNaoBate,
    importar_fatura,
)
from grammateus.modulos.financeiro.servicos.leitor_xlsx import XlsxInvalido
from grammateus.nucleo.anonimizador import Anonimizador, VazamentoDetectado
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas

HOJE = date(2026, 12, 13)
SETEMBRO_01 = 46266  # 2026-09-01
AGOSTO_24 = 46258  # 2026-08-24

LANCAMENTOS = [
    (SETEMBRO_01, "Mercado    Bom Preco", 23.99),
    (AGOSTO_24, "Estorno Loja", -9.68),
    (SETEMBRO_01, "Pagamento Com Saldo", -100.0),
]


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        yield s


@pytest.fixture
def anon() -> Anonimizador:
    return Anonimizador(
        {
            "conta_itau": "98765-4",
            "cartao_itau": "7777|8888",
            "nome_eduardo": "Beltrano Álvaro+de Tal Souza",
        }
    )


def _linhas(sessao) -> list[Transacao]:
    return list(sessao.scalars(select(Transacao).order_by(Transacao.id)))


def test_importa_compras_e_estornos_no_cartao(sessao, anon):
    r = importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS, final="7777"), HOJE)
    assert (r.conta, r.lidas, r.novas, r.duplicadas) == ("cartao_itau", 2, 2, 0)
    assert [(t.data, t.valor_centavos, t.operacao, t.contraparte) for t in _linhas(sessao)] == [
        (date(2026, 9, 1), -2399, "COMPRA CARTAO", "MERCADO BOM PRECO"),
        (date(2026, 8, 24), 968, "DEV CARTAO", "ESTORNO LOJA"),
    ]


def test_conta_criada_e_do_tipo_cartao(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS), HOJE)
    assert [(c.rotulo, c.tipo) for c in sessao.scalars(select(Conta))] == [("cartao_itau", "cartao")]


@pytest.mark.parametrize("nome", ["Pagamento Com Saldo", "PAGAMENTO COM SALDO", "pagamento antecipado"])
def test_pagamento_da_fatura_nao_vira_lancamento(sessao, anon, nome):
    importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Loja", 10.0), (SETEMBRO_01, nome, -50.0)]), HOJE)
    assert [t.contraparte for t in _linhas(sessao)] == ["LOJA"]


def test_compra_com_nome_de_pagamento_mas_valor_de_compra_fica(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Pagamento Boleto Loja", 80.0)]), HOJE)
    assert [(t.valor_centavos, t.operacao) for t in _linhas(sessao)] == [(-8000, "COMPRA CARTAO")]


def test_estorno_que_so_cita_pagamento_no_meio_fica(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Estorno Pagamento Loja", -30.0)]), HOJE)
    assert [(t.valor_centavos, t.operacao) for t in _linhas(sessao)] == [(3000, "DEV CARTAO")]


def test_linha_de_valor_zero_nao_e_estorno_nem_pagamento(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Pagamento Teste", 0.0)]), HOJE)
    assert [(t.valor_centavos, t.operacao) for t in _linhas(sessao)] == [(0, "COMPRA CARTAO")]


def test_pagamento_acentuado_tambem_e_ignorado(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Loja", 10.0), (SETEMBRO_01, "Pagaménto X", -5.0)]), HOJE)
    assert len(_linhas(sessao)) == 1


# ---------- conferência do subtotal ----------


def test_subtotal_que_bate_importa(sessao, anon):
    r = importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS, subtotal=14.31), HOJE)  # 23,99 - 9,68
    assert r.novas == 2


def test_subtotal_que_nao_bate_recusa_e_nao_grava(sessao, anon):
    with pytest.raises(SubtotalNaoBate) as erro:
        importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS, subtotal=14.32), HOJE)
    assert "14" not in str(erro.value)  # não cita valores
    assert _linhas(sessao) == [] and list(sessao.scalars(select(ArquivoImportado))) == []


def test_sem_subtotal_na_fatura_importa_sem_conferir(sessao, anon):
    assert importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS), HOJE).novas == 2


# ---------- privacidade ----------


def test_nome_abreviado_e_cartao_na_descricao_sao_anonimizados(sessao, anon):
    lancamentos = [(SETEMBRO_01, "Pix Beltrano A T Souza cartao 8888", 10.0)]
    importar_fatura(sessao, anon, fatura_exemplo(lancamentos), HOJE)
    [t] = _linhas(sessao)
    assert "Beltrano" not in t.descricao and "8888" not in t.descricao
    assert "[NOME EDUARDO]" in t.descricao and "[CARTAO ITAU]" in t.descricao


def test_nada_pessoal_da_fatura_chega_ao_banco(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS, nome="Beltrano A T Souza"), HOJE)
    tudo = " ".join(f"{t.descricao} {t.operacao} {t.contraparte}" for t in _linhas(sessao))
    tudo += " ".join(c.rotulo for c in sessao.scalars(select(Conta)))
    for segredo in ("Beltrano", "Souza", "98765", "7777", "1234"):
        assert segredo not in tudo


def test_vazamento_aborta_sem_gravar(sessao, anon, monkeypatch):
    def vaza(self, texto):
        raise VazamentoDetectado("sobrou")

    monkeypatch.setattr(Anonimizador, "anonimizar", vaza)
    with pytest.raises(VazamentoDetectado):
        importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS), HOJE)
    assert _linhas(sessao) == []


def test_cartao_nao_registrado_recusa_e_nao_cita_o_final(sessao, anon):
    with pytest.raises(CartaoNaoRegistrado) as erro:
        importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS, final="5555"), HOJE)
    assert "5555" not in str(erro.value)
    assert _linhas(sessao) == []


def test_cartao_virtual_com_outro_final_tambem_e_reconhecido(sessao, anon):
    assert importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS, final="8888"), HOJE).conta == "cartao_itau"


# ---------- sem duplicar ----------


def test_mesmo_arquivo_duas_vezes_e_recusado(sessao, anon):
    arquivo = fatura_exemplo(LANCAMENTOS)
    importar_fatura(sessao, anon, arquivo, HOJE)
    with pytest.raises(ArquivoJaImportado):
        importar_fatura(sessao, anon, arquivo, HOJE)
    assert len(_linhas(sessao)) == 2


def test_fatura_que_se_sobrepoe_so_traz_as_novas(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS[:1]), HOJE)
    r = importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS), HOJE)
    assert (r.lidas, r.novas, r.duplicadas) == (2, 1, 1)
    assert len(_linhas(sessao)) == 2


def test_dois_cafes_iguais_no_mesmo_dia_nao_viram_um(sessao, anon):
    dois = [(SETEMBRO_01, "Cafe Bom", 9.0), (SETEMBRO_01, "Cafe Bom", 9.0)]
    importar_fatura(sessao, anon, fatura_exemplo(dois), HOJE)
    assert [t.ocorrencia for t in _linhas(sessao)] == [1, 2]


def test_arquivo_registrado_so_com_hash_e_contagens(sessao, anon):
    arquivo = fatura_exemplo(LANCAMENTOS)
    importar_fatura(sessao, anon, arquivo, HOJE)
    [arq] = sessao.scalars(select(ArquivoImportado))
    assert (arq.transacoes_lidas, arq.transacoes_novas, arq.importado_em) == (2, 2, HOJE)
    assert arq.sha256 == hashlib.sha256(arquivo).hexdigest()


def test_fatura_so_com_pagamentos_importa_zero_linhas(sessao, anon):
    r = importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Pagamento Com Saldo", -50.0)]), HOJE)
    assert (r.lidas, r.novas) == (0, 0)


# ---------- erros e tipos ----------


def test_arquivo_ruim_da_erro_do_leitor(sessao, anon):
    with pytest.raises(XlsxInvalido):
        importar_fatura(sessao, anon, b"nao e xlsx", HOJE)


def test_rotulo_ja_usado_por_conta_de_outro_tipo_e_recusado(sessao, anon):
    sessao.add(Conta(rotulo="cartao_itau", tipo="conta"))
    sessao.flush()
    with pytest.raises(RotuloDeOutroTipo):
        importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS), HOJE)


def test_ofx_continua_criando_conta_do_tipo_conta(sessao, anon):
    ofx = (
        "<OFX>\n<BANKACCTFROM>\n<ACCTID>98765-4\n</BANKACCTFROM>\n<STMTTRN>\n"
        "<DTPOSTED>20261207100000\n<TRNAMT>-4.00\n<FITID>1\n<MEMO>PIX TRANSF FLAVIO 07 12\n</STMTTRN>\n</OFX>\n"
    )
    importar_ofx(sessao, anon, ofx.encode("cp1252"), HOJE)
    importar_fatura(sessao, anon, fatura_exemplo(LANCAMENTOS), HOJE)
    assert {c.rotulo: c.tipo for c in sessao.scalars(select(Conta))} == {
        "conta_itau": "conta",
        "cartao_itau": "cartao",
    }


def test_credito_de_1_centavo_de_pagamento_tambem_e_ignorado(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Loja", 10.0), (SETEMBRO_01, "Pagamento Com Saldo", -0.01)]), HOJE)
    assert [t.contraparte for t in _linhas(sessao)] == ["LOJA"]


def test_estorno_de_1_centavo_e_devolucao(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Estorno Loja", -0.01)]), HOJE)
    assert [(t.valor_centavos, t.operacao) for t in _linhas(sessao)] == [(1, "DEV CARTAO")]
