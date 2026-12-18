"""Reconhece o tipo de um arquivo enviado pelo CONTEÚDO (o nome nunca é usado).

Só olha o começo dos bytes e a lista de nomes do zip; não abre o conteúdo de verdade (quem lê é cada importador).
"""

import io
import zipfile
from typing import Literal

TipoDeArquivo = Literal["extrato_ofx", "fatura_xlsx", "contrato_pdf", "contrato_texto"]
INICIO_DO_OFX = 4096  # o cabeçalho do OFX está nos primeiros bytes


def detectar_tipo(conteudo: bytes) -> TipoDeArquivo | None:
    """'extrato_ofx', 'fatura_xlsx', 'contrato_pdf', 'contrato_texto' ou None (não reconhecido)."""
    if not conteudo:
        return None
    if conteudo.startswith(b"%PDF-"):
        return "contrato_pdf"
    if conteudo.startswith(b"PK\x03\x04"):
        try:
            nomes = zipfile.ZipFile(io.BytesIO(conteudo)).namelist()
        except zipfile.BadZipFile:
            return None
        return "fatura_xlsx" if any(n.startswith("xl/worksheets/") for n in nomes) else None
    if b"\x00" in conteudo[:INICIO_DO_OFX]:
        return None  # binário desconhecido
    inicio = conteudo[:INICIO_DO_OFX].upper()
    if b"<OFX>" in inicio or b"OFXHEADER" in inicio:
        return "extrato_ofx"
    try:
        conteudo.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return "contrato_texto"
