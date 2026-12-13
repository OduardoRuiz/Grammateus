"""Testes do leitor de OFX e do separador de memo. Dados FALSOS."""

from datetime import date

import pytest

from grammateus.modulos.financeiro.servicos.leitor_ofx import OfxInvalido, ler_ofx
from grammateus.modulos.financeiro.servicos.memo import OPERACAO_DESCONHECIDA, separar_memo

OFX = """OFXHEADER:100
<OFX>
<BANKACCTFROM>
<BANKID>0341
<ACCTID>98765-4
<ACCTTYPE>CHECKING
</BANKACCTFROM>
<BANKTRANLIST>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20261207100000[-03:EST]
<TRNAMT>-4.00
<FITID>20261207001
<CHECKNUM>11111111111
<MEMO>PIX TRANSF FULANO 07 12
</STMTTRN>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20261208100000[-03:EST]
<TRNAMT>1.234,50
<FITID>20261208002
<NAME>SALARIO EMPRESA
</STMTTRN>
</BANKTRANLIST>
</OFX>
"""


def test_le_conta_e_transacoes():
    extrato = ler_ofx(OFX)
    assert extrato.conta_bruta == "98765-4"
    assert len(extrato.transacoes) == 2
    primeira, segunda = extrato.transacoes
    assert primeira.data == date(2026, 12, 7)
    assert primeira.valor_centavos == -400
    assert primeira.memo == "PIX TRANSF FULANO 07 12"
    assert primeira.fitid == "20261207001"
    assert segunda.data == date(2026, 12, 8)
    assert segunda.valor_centavos == 123450  # vírgula decimal e ponto de milhar
    assert segunda.memo == "SALARIO EMPRESA"  # sem MEMO, usa NAME


def test_valor_com_ponto_decimal_e_sinal():
    extrato = ler_ofx(OFX.replace("1.234,50", "-70.02"))
    assert extrato.transacoes[1].valor_centavos == -7002


def test_valores_pequenos_nao_perdem_centavos():
    extrato = ler_ofx(OFX.replace("-4.00", "-0.07"))
    assert extrato.transacoes[0].valor_centavos == -7


def test_sem_transacoes_devolve_lista_vazia():
    extrato = ler_ofx("<OFX><BANKACCTFROM><ACCTID>98765-4</BANKACCTFROM></OFX>")
    assert extrato.transacoes == []


def test_sem_conta_recusa():
    with pytest.raises(OfxInvalido):
        ler_ofx(OFX.replace("<ACCTID>98765-4", ""))


@pytest.mark.parametrize(
    "velho, novo",
    [
        ("<DTPOSTED>20261207100000[-03:EST]", "<DTPOSTED>abc"),
        ("<DTPOSTED>20261207100000[-03:EST]", "<DTPOSTED>20261340100000"),
        ("<TRNAMT>-4.00", "<TRNAMT>abc"),
        ("<TRNAMT>-4.00", ""),
        ("<DTPOSTED>20261207100000[-03:EST]", ""),
    ],
)
def test_transacao_invalida_recusa_sem_citar_valores(velho, novo):
    with pytest.raises(OfxInvalido) as erro:
        ler_ofx(OFX.replace(velho, novo))
    assert "98765" not in str(erro.value)
    assert "FULANO" not in str(erro.value)


def test_tags_em_minusculas_tambem_sao_lidas():
    extrato = ler_ofx(OFX.replace("<ACCTID>", "<acctid>").replace("<MEMO>", "<memo>"))
    assert extrato.conta_bruta == "98765-4"
    assert extrato.transacoes[0].memo == "PIX TRANSF FULANO 07 12"


def test_data_com_espaco_no_meio_e_recusada():
    with pytest.raises(OfxInvalido):
        ler_ofx(OFX.replace("20261207100000[-03:EST]", "2026 120"))


def test_erro_diz_o_numero_da_transacao():
    with pytest.raises(OfxInvalido, match="Transação 1:"):
        ler_ofx(OFX.replace("<TRNAMT>-4.00", "<TRNAMT>abc"))
    with pytest.raises(OfxInvalido, match="Transação 2:"):
        ler_ofx(OFX.replace("<DTPOSTED>20261208100000[-03:EST]", ""))


def test_fitid_vazio_vira_none():
    extrato = ler_ofx(OFX.replace("<FITID>20261207001", "<FITID>"))
    assert extrato.transacoes[0].fitid is None


def test_esquemas_recusam_campo_extra_e_sao_imutaveis():
    from pydantic import ValidationError

    from grammateus.modulos.financeiro.esquemas import TransacaoLida

    with pytest.raises(ValidationError):
        TransacaoLida(data=date(2026, 1, 1), valor_centavos=1, memo="x", extra="y")
    transacao = TransacaoLida(data=date(2026, 1, 1), valor_centavos=1, memo="x")
    with pytest.raises(ValidationError):
        transacao.memo = "outro"


def test_memo_e_conta_nao_aparecem_no_repr():
    texto = repr(ler_ofx(OFX))
    assert "FULANO" not in texto and "98765" not in texto


# ---------- separar_memo ----------


@pytest.mark.parametrize(
    "memo, esperado",
    [
        ("PIX TRANSF FLAVIO 08 12", ("PIX TRANSF", "FLAVIO")),
        ("PIX TRANSF FLAVIO 08/12", ("PIX TRANSF", "FLAVIO")),
        ("pix qrs Mercado Bom  07 12", ("PIX QRS", "MERCADO BOM")),
        ("PIX TRANSF FLAVIO", ("PIX TRANSF", "FLAVIO")),
        ("PIX TRANSF 08 12", ("PIX TRANSF", None)),
        ("PIX TRANSF", ("PIX TRANSF", None)),
        ("DA COMGAS", ("DA", "COMGAS")),
        ("PAY Games", ("PAY", "GAMES")),
        ("DEV PIX FULANO 01 12", ("DEV PIX", "FULANO")),
        ("PAG BOLETO ACME 03 12", ("PAG BOLETO", "ACME")),
        ("JUROS LIMITE DA CONTA", ("JUROS LIMITE", None)),
        ("IOF", ("IOF", None)),
        ("FATURA PAGA 1234", ("FATURA PAGA", None)),
        ("REC BILHETE", ("REC BILHETE", None)),
        ("ALGO NOVO 08 12", (OPERACAO_DESCONHECIDA, None)),
        ("", (OPERACAO_DESCONHECIDA, None)),
    ],
)
def test_separar_memo(memo, esperado):
    assert separar_memo(memo) == esperado


def test_espacos_repetidos_e_quebras_sao_normalizados():
    assert separar_memo("PIX  TRANSF   FLAVIO  08 12") == ("PIX TRANSF", "FLAVIO")
    assert separar_memo("PIX\tQRS\nLOJA") == ("PIX QRS", "LOJA")
    assert separar_memo("  IOF  ") == ("IOF", None)


def test_operacao_nao_casa_no_meio_de_outra_palavra():
    assert separar_memo("PAYMENT XYZ") == (OPERACAO_DESCONHECIDA, None)
    assert separar_memo("DAVI SILVA") == (OPERACAO_DESCONHECIDA, None)
    assert separar_memo("IOFX") == (OPERACAO_DESCONHECIDA, None)


def test_data_no_meio_do_nome_nao_e_removida():
    assert separar_memo("PIX TRANSF ANA 12 34 PEREIRA") == ("PIX TRANSF", "ANA 12 34 PEREIRA")
