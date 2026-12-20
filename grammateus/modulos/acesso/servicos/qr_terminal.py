"""Desenha um QR code com caracteres no terminal (só na tela: nunca em arquivo nem em log)."""

import io


def qr_em_texto(conteudo: str) -> str | None:
    """Devolve o QR como texto para imprimir, ou None se não der (aí vale a chave em texto)."""
    try:
        import segno

        saida = io.StringIO()
        segno.make(conteudo, error="m").terminal(out=saida, compact=True, border=2)
        return saida.getvalue()
    except Exception:  # noqa: BLE001 - o QR é só comodidade; sem detalhes na tela
        return None


def imprimir_qr(conteudo: str) -> bool:
    """Imprime o QR. Devolve False se não conseguiu (terminal sem Unicode, biblioteca ausente...)."""
    texto = qr_em_texto(conteudo)
    if texto is None:
        return False
    try:
        print(texto)
    except UnicodeEncodeError:
        return False
    return True
