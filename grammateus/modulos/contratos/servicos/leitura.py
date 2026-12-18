"""Lê o contrato (PDF, Markdown ou texto) e devolve Markdown simples, ainda NÃO anonimizado.

O texto só existe na memória: quem chama anonimiza antes de gravar qualquer coisa.
"""

import io
import re

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from grammateus.nucleo.erros import ErroDeNegocio

EXTENSOES = {".pdf", ".md", ".txt"}
MAX_BYTES = 20 * 1024 * 1024
MAX_PAGINAS = 300
_TITULO = re.compile(r"^\s*(cl[áa]usula|cap[ií]tulo|se[çc][ãa]o|artigo|art\.)\b.*$", re.IGNORECASE)


class ContratoIlegivel(ErroDeNegocio):
    """O arquivo não é um contrato legível (formato, tamanho, sem texto, protegido)."""


def _texto_do_pdf(conteudo: bytes) -> str:
    try:
        leitor = PdfReader(io.BytesIO(conteudo))
        if leitor.is_encrypted:
            raise ContratoIlegivel("O PDF está protegido por senha.")
        if len(leitor.pages) > MAX_PAGINAS:
            raise ContratoIlegivel("O PDF tem páginas demais.")
        return "\n\n".join((pagina.extract_text() or "") for pagina in leitor.pages)
    except PyPdfError:
        raise ContratoIlegivel("Não consegui abrir o PDF.") from None


def paginas_do_pdf(conteudo: bytes) -> int | None:
    """Quantas páginas tem o PDF (None se não der para abrir). Só para mostrar na prévia."""
    try:
        return len(PdfReader(io.BytesIO(conteudo)).pages)
    except PyPdfError:
        return None


def para_markdown(texto: str) -> str:
    """Normaliza espaços e marca como título (##) as linhas que começam uma cláusula, capítulo ou artigo."""
    linhas = []
    for linha in texto.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        linha = re.sub(r"[ \t]+", " ", linha).strip()
        linhas.append(f"## {linha}" if linha and _TITULO.match(linha) and not linha.startswith("#") else linha)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(linhas)).strip()


def ler_contrato(conteudo: bytes, extensao: str) -> str:
    """Devolve o texto em Markdown. Recusa tamanho, formato ou arquivo sem texto."""
    if extensao.lower() not in EXTENSOES:
        raise ContratoIlegivel("Formato não aceito: use PDF, Markdown ou texto.")
    if not conteudo or len(conteudo) > MAX_BYTES:
        raise ContratoIlegivel("Arquivo vazio ou grande demais.")
    if extensao.lower() == ".pdf":
        bruto = _texto_do_pdf(conteudo)
    else:
        try:
            bruto = conteudo.decode("utf-8")
        except UnicodeDecodeError:
            raise ContratoIlegivel("O texto não está em UTF-8.") from None
    markdown = para_markdown(bruto)
    if len(markdown) < 50:
        raise ContratoIlegivel("Quase não há texto no arquivo (PDF escaneado? isso não é lido aqui).")
    return markdown
