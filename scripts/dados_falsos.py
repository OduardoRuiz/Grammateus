"""Gera arquivos FALSOS (OFX e fatura xlsx) no mesmo formato dos reais.

Servem aos testes e ao banco de demonstração. Nomes, contas, cartões e valores são
inventados: nada aqui vem de dado pessoal.
"""

import io
import zipfile
from datetime import date
from decimal import Decimal
from xml.sax.saxutils import escape

EPOCA_EXCEL = date(1899, 12, 30)
CABECALHO = ("Data", "Lançamento", "Parcelamento", "Valor", "", "Titularidade", "Nome")


def serial_excel(dia: date) -> int:
    """Número de dias desde 1899-12-30, como o Excel guarda as datas."""
    return (dia - EPOCA_EXCEL).days


# ---------- OFX ----------


def montar_ofx(conta: str, lancamentos: list[tuple[date, int, str]]) -> bytes:
    """OFX falso com (data, valor em centavos, memo). Saída é negativa, como no banco."""
    blocos = []
    for numero, (dia, centavos, memo) in enumerate(lancamentos, start=1):
        valor = f"{Decimal(centavos) / 100:.2f}"
        blocos.append(
            f"<STMTTRN>\n<TRNTYPE>OTHER\n"
            f"<DTPOSTED>{dia:%Y%m%d}100000[-03:EST]\n<TRNAMT>{valor}\n"
            f"<FITID>{dia:%Y%m%d}{numero:03d}\n<MEMO>{memo}\n</STMTTRN>\n"
        )
    ofx = (
        f"OFXHEADER:100\n<OFX>\n<BANKACCTFROM>\n<BANKID>0341\n<ACCTID>{conta}\n"
        f"<ACCTTYPE>CHECKING\n</BANKACCTFROM>\n<BANKTRANLIST>\n{''.join(blocos)}</BANKTRANLIST>\n</OFX>\n"
    )
    return ofx.encode("cp1252")


# ---------- fatura do cartão em xlsx ----------


def _letra(indice: int) -> str:
    return "ABCDEFGHIJ"[indice]


def _celula(referencia: str, valor: object, compartilhados: list[str]) -> str:
    """Texto vai para o sharedStrings; número fica como número."""
    if isinstance(valor, (int, float)):
        return f'<c r="{referencia}"><v>{valor}</v></c>'
    compartilhados.append(str(valor))
    return f'<c r="{referencia}" t="s"><v>{len(compartilhados) - 1}</v></c>'


def montar_xlsx(linhas: list[dict[str, object]]) -> bytes:
    """Cada linha é {coluna: valor}, na ordem do arquivo (a primeira linha é a 1)."""
    compartilhados: list[str] = []
    xml_linhas = []
    for numero, linha in enumerate(linhas, start=1):
        celulas = "".join(_celula(f"{col}{numero}", v, compartilhados) for col, v in linha.items())
        xml_linhas.append(f'<row r="{numero}">{celulas}</row>')
    planilha = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(xml_linhas)}</sheetData></worksheet>'
    )
    textos = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        + "".join(f"<si><t>{escape(t)}</t></si>" for t in compartilhados)
        + "</sst>"
    )
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as zip_:
        zip_.writestr("xl/worksheets/sheet1.xml", planilha)
        zip_.writestr("xl/sharedStrings.xml", textos)
    return saida.getvalue()


def fatura_exemplo(
    lancamentos: list[tuple],
    final: str = "7777",
    subtotal: float | None = None,
    nome: str = "Beltrano A T Souza",
) -> bytes:
    """Fatura com cabeçalho pessoal (nome, agência, conta) e a tabela de lançamentos.

    lancamentos: (data como número do Excel, descrição, valor no sinal da planilha[, parcelamento]).
    """
    linhas: list[dict[str, object]] = [
        {"B": "Nome", "C": nome},
        {"B": "Agência", "C": "1234"},
        {"B": "Conta", "C": "98765-4"},
        {"B": "Fatura Paga - Janeiro/2027"},
        {"B": "Cartão", "G": "Valor", "I": "Vencimento"},
        {"B": f"Cartao Teste Visa - final {final}", "G": 46.21, "I": 46279},
        {"B": "Lançamentos"},
        {_letra(i + 1): titulo for i, titulo in enumerate(CABECALHO) if titulo},
    ]
    for data, descricao, valor, *parcelamento in lancamentos:  # 4º item opcional: texto da coluna Parcelamento
        linha = {"B": data, "C": descricao, "E": valor, "G": "Titular", "H": nome}
        if parcelamento:
            linha["D"] = parcelamento[0]
        linhas.append(linha)
    linhas.append({})
    if subtotal is not None:
        linhas.append({"D": "Subtotal", "E": subtotal})
    linhas.append({"B": "Importante saber"})
    return montar_xlsx(linhas)
