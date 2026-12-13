"""Separa o texto do extrato (MEMO) em operação e nome da outra parte."""

import re

# Operações em que o resto do texto é o nome da outra parte (pessoa ou loja).
COM_CONTRAPARTE = ("PIX TRANSF", "PIX QRS", "DEV PIX", "PAG BOLETO", "PAY", "DA")
# Operações sem nome de terceiro (tarifas, juros, fatura do cartão etc.).
SEM_CONTRAPARTE = (
    "FATURA PAGA", "JUROS LIMITE", "IOF", "SEGURO CARTAO", "LIQUIDA OPERACAO",
    "REC BILHETE", "RENEGOCIACAO ITAU", "REND PAGO",
)  # fmt: skip
OPERACAO_DESCONHECIDA = "OUTRA"
OPERACAO_COMPRA_CARTAO = "COMPRA CARTAO"  # compra na fatura do cartão (xlsx)
OPERACAO_ESTORNO_CARTAO = "DEV CARTAO"  # estorno na fatura; "DEV" a põe em "devoluções"
DATA_NO_FIM = re.compile(r"\s+\d{2}[ /]\d{2}$")  # ex.: "08 12" ou "08/12"

_OPERACOES = COM_CONTRAPARTE + SEM_CONTRAPARTE


def separar_memo(descricao: str) -> tuple[str, str | None]:
    """Devolve (operacao, contraparte). A contraparte vem em maiúsculas, ou None."""
    texto = " ".join(descricao.split())
    for operacao in _OPERACOES:
        if texto.upper() == operacao or texto.upper().startswith(operacao + " "):
            if operacao not in COM_CONTRAPARTE:
                return operacao, None
            resto = DATA_NO_FIM.sub("", texto[len(operacao):]).strip()
            return operacao, (resto.upper() or None)
    return OPERACAO_DESCONHECIDA, None
