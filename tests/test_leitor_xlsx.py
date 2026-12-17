"""Testes do leitor da fatura em xlsx. Dados FALSOS (gerados por fatura_falsa.py)."""

import io
import zipfile
from datetime import date

import pytest
from fatura_falsa import fatura_exemplo, montar_xlsx

from grammateus.modulos.financeiro.servicos import leitor_xlsx
from grammateus.modulos.financeiro.servicos.leitor_xlsx import XlsxInvalido, ler_fatura_xlsx

# 46266 = 2026-09-01 (dias desde 1899-12-30)
LANCAMENTOS = [
    (46266, "Mercado    Bom Preco", 23.99),
    (46258, "Estorno Loja", -9.68),
    (46266, "Pagamento Com Saldo", -100.0),
]


def test_le_final_do_cartao_e_lancamentos():
    fatura = ler_fatura_xlsx(fatura_exemplo(LANCAMENTOS, final="4321"))
    assert fatura.cartao_bruto == "4321"
    assert [t.data for t in fatura.transacoes] == [date(2026, 9, 1), date(2026, 8, 24), date(2026, 9, 1)]
    assert [t.fitid for t in fatura.transacoes] == [None, None, None]


def test_compra_vira_saida_e_estorno_vira_entrada():
    fatura = ler_fatura_xlsx(fatura_exemplo(LANCAMENTOS))
    assert [t.valor_centavos for t in fatura.transacoes] == [-2399, 968, 10000]


def test_descricao_tem_espacos_repetidos_juntados():
    fatura = ler_fatura_xlsx(fatura_exemplo(LANCAMENTOS))
    assert fatura.transacoes[0].memo == "Mercado Bom Preco"


def test_valor_do_excel_com_ruido_binario_arredonda_para_centavos():
    fatura = ler_fatura_xlsx(fatura_exemplo([(46266, "Loja", 46.210000000000001), (46266, "Loja", 0.285)]))
    assert [t.valor_centavos for t in fatura.transacoes] == [-4621, -29]  # 0,285 arredonda para cima


def test_nome_cabecalho_agencia_e_conta_nao_viram_lancamento():
    fatura = ler_fatura_xlsx(fatura_exemplo(LANCAMENTOS))
    assert len(fatura.transacoes) == 3
    textos = " ".join(t.memo for t in fatura.transacoes) + repr(fatura)
    assert "Beltrano" not in textos and "98765" not in textos and "1234" not in textos


def test_subtotal_vem_com_sinal_de_extrato():
    fatura = ler_fatura_xlsx(fatura_exemplo(LANCAMENTOS, subtotal=14.31))
    assert fatura.subtotal_centavos == -1431


def test_titulos_e_rotulos_com_espacos_nas_pontas():
    """A fatura real traz 'Subtotal  ' (espaços no fim)."""
    linhas = [
        {"B": "Cartao X - final 5555  "},
        {"B": " Data ", "C": "Lançamento  ", "E": " Valor"},
        {"B": 46266, "C": "  Loja  ", "E": 10},
        {"D": "Subtotal  ", "E": 10},
    ]
    fatura = ler_fatura_xlsx(montar_xlsx(linhas))
    assert (fatura.transacoes[0].memo, fatura.cartao_bruto, fatura.subtotal_centavos) == ("Loja", "5555", -1000)


def test_sem_linha_de_subtotal_fica_vazio():
    assert ler_fatura_xlsx(fatura_exemplo(LANCAMENTOS)).subtotal_centavos is None


def test_titulos_com_outra_caixa_e_sem_acento():
    linhas = [
        {"B": "Cartao X - FINAL 5555"},
        {"B": "DATA", "C": "LANCAMENTO", "E": "VALOR"},
        {"B": 46266, "C": "Loja", "E": 10},
    ]
    assert ler_fatura_xlsx(montar_xlsx(linhas)).cartao_bruto == "5555"


def test_lancamentos_depois_do_subtotal_nao_entram():
    linhas = [
        {"B": "Cartao X - final 5555"},
        {"B": "Data", "C": "Lançamento", "E": "Valor"},
        {"B": 46266, "C": "Loja", "E": 10},
        {"D": "Subtotal", "E": 10},
        {"B": 46266, "C": "Texto solto", "E": 99},
    ]
    assert len(ler_fatura_xlsx(montar_xlsx(linhas)).transacoes) == 1


def test_texto_inline_tambem_e_lido():
    planilha = (
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'
        '<row r="1"><c r="B1" t="inlineStr"><is><t>Cartao X - final 5555</t></is></c></row>'
        '<row r="2"><c r="B2" t="inlineStr"><is><t>Data</t></is></c>'
        '<c r="C2" t="inlineStr"><is><t>Lançamento</t></is></c>'
        '<c r="E2" t="inlineStr"><is><t>Valor</t></is></c></row>'
        '<row r="3"><c r="B3"><v>46266</v></c><c r="C3" t="inlineStr"><is><t>Loja</t></is></c>'
        '<c r="E3"><v>5</v></c></row></sheetData></worksheet>'
    )
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", planilha)
    fatura = ler_fatura_xlsx(saida.getvalue())
    assert (fatura.cartao_bruto, fatura.transacoes[0].memo) == ("5555", "Loja")


# ---------- arquivos ruins: erro com nome, sem citar valores ----------


def _linhas_ruins(*lancamentos: dict[str, object]) -> bytes:
    return montar_xlsx(
        [{"B": "Cartao X - final 5555"}, {"B": "Data", "C": "Lançamento", "E": "Valor"}, *lancamentos]
    )


@pytest.mark.parametrize(
    "conteudo",
    [
        b"isto nao e um zip",
        b"",
        montar_xlsx([{"B": "Cartao X - final 5555"}]),  # sem tabela
        montar_xlsx([{"B": "Data", "C": "Lançamento", "E": "Valor"}, {"B": 46266, "C": "L", "E": 1}]),  # sem cartão
        _linhas_ruins(),  # sem lançamentos
        _linhas_ruins({"B": "26/09/2026", "C": "Loja", "E": 10}),  # data em texto
        _linhas_ruins({"B": 46266, "C": "Loja", "E": "dez reais"}),  # valor em texto
        _linhas_ruins({"B": 46266, "C": "Loja"}),  # sem valor
        _linhas_ruins({"B": 46266, "E": 10}),  # sem descrição
        _linhas_ruins({"B": 46266, "C": "Loja", "E": 10}, {"B": 46267, "E": 5}),  # linha do meio incompleta
        _linhas_ruins({"C": "Loja", "E": 10}),  # sem data
    ],
)
def test_arquivo_invalido_da_erro_com_nome(conteudo):
    with pytest.raises(XlsxInvalido):
        ler_fatura_xlsx(conteudo)


def test_erro_nao_cita_valores_do_arquivo():
    with pytest.raises(XlsxInvalido) as erro:
        ler_fatura_xlsx(_linhas_ruins({"B": 46266, "C": "Loja Secreta", "E": "valor-secreto"}))
    assert "Secreta" not in str(erro.value) and "secreto" not in str(erro.value)


def test_linha_de_resumo_com_data_e_valor_sem_lancamento_nao_e_o_cabecalho():
    linhas = [
        {"B": "Cartao X - final 5555"},
        {"B": "Data", "E": "Valor"},  # parece o cabeçalho, mas falta 'Lançamento'
        {"B": "Data", "C": "Lançamento", "E": "Valor"},
        {"B": 46266, "C": "Loja", "E": 10},
    ]
    assert len(ler_fatura_xlsx(montar_xlsx(linhas)).transacoes) == 1


def test_valor_solto_sem_o_rotulo_subtotal_nao_e_subtotal():
    linhas = [
        {"B": "Cartao X - final 5555"},
        {"B": "Data", "C": "Lançamento", "E": "Valor"},
        {"B": 46266, "C": "Loja", "E": 10},
        {"D": "Total geral", "E": 99},
    ]
    assert ler_fatura_xlsx(montar_xlsx(linhas)).subtotal_centavos is None


def test_lancamento_chamado_subtotal_nao_vira_o_subtotal():
    linhas = [
        {"B": "Cartao X - final 5555"},
        {"B": "Data", "C": "Lançamento", "E": "Valor"},
        {"B": 46266, "C": "Subtotal", "E": 5},
    ]
    fatura = ler_fatura_xlsx(montar_xlsx(linhas))
    assert (len(fatura.transacoes), fatura.subtotal_centavos) == (1, None)


def test_descricao_so_com_espacos_e_recusada():
    with pytest.raises(XlsxInvalido):
        ler_fatura_xlsx(_linhas_ruins({"B": 46266, "C": "   ", "E": 10}))


def test_arquivo_de_21_mb_descompactado_e_recusado():
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", b"0" * (21 * 1024 * 1024))
    assert len(saida.getvalue()) < 1024 * 1024  # no disco é pequeno: o perigo é o tamanho aberto
    with pytest.raises(XlsxInvalido, match="grande demais"):
        ler_fatura_xlsx(saida.getvalue())


def test_zip_gigante_e_recusado(monkeypatch):
    monkeypatch.setattr(leitor_xlsx, "TAMANHO_MAXIMO", 10)
    with pytest.raises(XlsxInvalido, match="grande demais"):
        ler_fatura_xlsx(fatura_exemplo(LANCAMENTOS))


def test_zip_sem_planilha_e_recusado():
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w") as z:
        z.writestr("outra_coisa.txt", "x")
    with pytest.raises(XlsxInvalido, match="sem planilha"):
        ler_fatura_xlsx(saida.getvalue())


def _com_enchimento(conteudo: bytes, total: int) -> bytes:
    """Acrescenta um arquivo de zeros para o total descompactado ficar EXATAMENTE em 'total' bytes."""
    with zipfile.ZipFile(io.BytesIO(conteudo)) as zip_:
        atual = sum(i.file_size for i in zip_.infolist())
    saida = io.BytesIO(conteudo)
    with zipfile.ZipFile(saida, "a", zipfile.ZIP_DEFLATED) as zip_:
        zip_.writestr("enchimento.bin", bytes(total - atual))
    return saida.getvalue()


def test_limite_de_20_mib_descompactados_vale_ate_o_ultimo_byte():
    base = fatura_exemplo([(46266, "Loja", 1.0)])
    ler_fatura_xlsx(_com_enchimento(base, 20 * 1024 * 1024))  # exatamente no limite: passa
    with pytest.raises(XlsxInvalido, match="grande demais"):
        ler_fatura_xlsx(_com_enchimento(base, 20 * 1024 * 1024 + 1))


def test_celula_sem_valor_ou_com_valor_vazio_e_none():
    from xml.etree import ElementTree

    ns = leitor_xlsx.NS[1:-1]
    sem_v = ElementTree.fromstring(f'<c xmlns="{ns}" r="A1"/>')
    v_vazio = ElementTree.fromstring(f'<c xmlns="{ns}" r="A1"><v/></c>')
    com_v = ElementTree.fromstring(f'<c xmlns="{ns}" r="A1"><v>12</v></c>')
    assert leitor_xlsx._valor_da_celula(sem_v, []) is None
    assert leitor_xlsx._valor_da_celula(v_vazio, []) is None
    assert leitor_xlsx._valor_da_celula(com_v, []) == "12"


def test_erro_cita_o_numero_do_primeiro_lancamento():
    xlsx = montar_xlsx(
        [{"B": "Cartao X - final 5555"}, {"B": "Data", "C": "Lançamento", "E": "Valor"}, {"B": 46266, "C": "Loja", "E": "abc"}]
    )
    with pytest.raises(XlsxInvalido, match="Lançamento 1:"):
        ler_fatura_xlsx(xlsx)
