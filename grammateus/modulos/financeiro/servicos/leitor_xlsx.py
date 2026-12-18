"""Leitor da fatura do cartão em xlsx (Itaú). Só lê: não anonimiza nem grava.

Usa só a biblioteca padrão (um xlsx é um zip com XML), sem dependência nova.
"""

import io
import re
import unicodedata
import zipfile
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from xml.etree import ElementTree

from grammateus.modulos.financeiro.esquemas import FaturaLida, TransacaoLida

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
TAMANHO_MAXIMO = 20 * 1024 * 1024  # um xlsx de fatura é bem menor; barra "bomba" de zip
EPOCA_EXCEL = date(1899, 12, 30)
FINAL_DO_CARTAO = re.compile(r"final\s+(\d{4})", re.IGNORECASE)
PARCELA = re.compile(r"(\d{1,2})\s*(?:de|/)\s*(\d{1,2})", re.IGNORECASE)

Linha = dict[str, str]  # letra da coluna -> texto da célula


class XlsxInvalido(Exception):
    """O arquivo não tem o formato esperado. A mensagem não cita valores do arquivo."""


def _sem_acento(texto: str) -> str:
    """Minúsculo e sem acento, para achar os títulos das colunas (o texto já vem sem bordas)."""
    decomposto = unicodedata.normalize("NFKD", texto.casefold())
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def _coluna(referencia: str) -> str:
    """'B15' vira 'B'."""
    return re.match(r"[A-Z]+", referencia).group()  # type: ignore[union-attr]


def _textos_compartilhados(zip_: zipfile.ZipFile) -> list[str]:
    """Textos que a planilha guarda à parte (sharedStrings)."""
    if "xl/sharedStrings.xml" not in zip_.namelist():
        return []
    raiz = ElementTree.fromstring(zip_.read("xl/sharedStrings.xml"))
    return ["".join(t.text or "" for t in si.iter(f"{NS}t")) for si in raiz.findall(f"{NS}si")]


def _valor_da_celula(celula: ElementTree.Element, compartilhados: list[str]) -> str | None:
    """Texto ou número da célula, como texto. Vazia devolve None."""
    tipo = celula.get("t")
    if tipo == "inlineStr":
        return "".join(t.text or "" for t in celula.iter(f"{NS}t")) or None
    valor = celula.find(f"{NS}v")
    if valor is None or valor.text is None:
        return None
    if tipo == "s":
        return compartilhados[int(valor.text)]
    return valor.text


def _linhas(conteudo: bytes) -> list[Linha]:
    """Todas as linhas da primeira aba, só com as células preenchidas."""
    try:
        with zipfile.ZipFile(io.BytesIO(conteudo)) as zip_:
            if sum(i.file_size for i in zip_.infolist()) > TAMANHO_MAXIMO:
                raise XlsxInvalido("Arquivo grande demais para uma fatura.")
            abas = sorted(n for n in zip_.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
            if not abas:
                raise XlsxInvalido("Arquivo sem planilha.")
            compartilhados = _textos_compartilhados(zip_)
            raiz = ElementTree.fromstring(zip_.read(abas[0]))
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, IndexError, ValueError):
        raise XlsxInvalido("Arquivo não é um xlsx válido.") from None
    linhas: list[Linha] = []
    for linha in raiz.iter(f"{NS}row"):
        celulas: Linha = {}
        for celula in linha.findall(f"{NS}c"):
            valor = _valor_da_celula(celula, compartilhados)
            if valor is not None and valor.strip():  # célula só com espaços conta como vazia
                celulas[_coluna(celula.get("r", ""))] = valor.strip()  # a fatura real traz "Subtotal  "
        if celulas:
            linhas.append(celulas)
    return linhas


def _achar_cabecalho(linhas: list[Linha]) -> tuple[int, dict[str, str]]:
    """Acha a linha com Data, Lançamento e Valor e devolve (posição, coluna de cada um)."""
    for posicao, linha in enumerate(linhas):
        colunas = {_sem_acento(texto): letra for letra, texto in linha.items()}
        if {"data", "lancamento", "valor"} <= colunas.keys():
            achadas = {nome: colunas[nome] for nome in ("data", "lancamento", "valor")}
            if "parcelamento" in colunas:  # só as compras parceladas têm texto nessa coluna
                achadas["parcelamento"] = colunas["parcelamento"]
            return posicao, achadas
    raise XlsxInvalido("Não achei a tabela de lançamentos (Data, Lançamento, Valor).")


def _achar_final_do_cartao(linhas: list[Linha]) -> str:
    """Pega os 4 dígitos de 'Itau Platinum Visa - final 1234' (primeira aparição)."""
    for linha in linhas:
        for texto in linha.values():
            achado = FINAL_DO_CARTAO.search(texto)
            if achado:
                return achado.group(1)
    raise XlsxInvalido("Não achei o final do cartão na fatura.")


def sufixo_de_parcela(texto: str | None) -> str:
    """'03 de 10' vira ' PARC 03/10' (vazio se não for uma parcela válida de 2 ou mais)."""
    achado = PARCELA.search(texto or "")
    if achado is None:
        return ""
    atual, total = int(achado.group(1)), int(achado.group(2))
    return f" PARC {atual:02d}/{total:02d}" if 2 <= total and 1 <= atual <= total else ""


def _ler_data(texto: str, numero: int) -> date:
    """Data do Excel (número de dias desde 1899-12-30)."""
    try:
        return EPOCA_EXCEL + timedelta(days=int(Decimal(texto)))
    except (InvalidOperation, OverflowError, ValueError):
        raise XlsxInvalido(f"Lançamento {numero}: data inválida.") from None


def _ler_centavos(texto: str, numero: int | str) -> int:
    """'-24.9' vira -2490, arredondando como o Excel mostra."""
    try:
        return int((Decimal(texto) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    except InvalidOperation:
        raise XlsxInvalido(f"Lançamento {numero}: valor inválido.") from None


def _achar_subtotal(restantes: list[Linha], coluna_valor: str) -> int | None:
    """Valor da linha 'Subtotal' que vem depois dos lançamentos (já com o sinal do extrato)."""
    for linha in restantes:
        if any(_sem_acento(texto) == "subtotal" for texto in linha.values()) and coluna_valor in linha:
            return -_ler_centavos(linha[coluna_valor], "Subtotal")
    return None


def ler_fatura_xlsx(conteudo: bytes) -> FaturaLida:
    """Lê a fatura: final do cartão, lançamentos (compra = negativo) e o subtotal impresso."""
    linhas = _linhas(conteudo)
    cartao = _achar_final_do_cartao(linhas)
    posicao, col = _achar_cabecalho(linhas)
    transacoes: list[TransacaoLida] = []
    restantes = linhas[posicao + 1 :]
    for numero, linha in enumerate(restantes, start=1):
        data, descricao = linha.get(col["data"]), linha.get(col["lancamento"])
        if descricao is None and (data is None or col["valor"] not in linha):  # fim: Subtotal ou rodapé
            break
        if data is None or descricao is None or col["valor"] not in linha:
            raise XlsxInvalido(f"Lançamento {numero}: faltam data, descrição ou valor.")
        transacoes.append(
            TransacaoLida(
                data=_ler_data(data, numero),
                valor_centavos=-_ler_centavos(linha[col["valor"]], numero),
                memo=" ".join(descricao.split()) + sufixo_de_parcela(linha.get(col.get("parcelamento", ""))),
            )
        )
    if not transacoes:
        raise XlsxInvalido("A fatura não tem lançamentos.")
    return FaturaLida(
        cartao_bruto=cartao,
        transacoes=transacoes,
        subtotal_centavos=_achar_subtotal(restantes[len(transacoes) :], col["valor"]),
    )
