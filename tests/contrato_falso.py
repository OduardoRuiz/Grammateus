"""Contrato, PDF e embeddings FALSOS para os testes (CPF e nome inventados)."""

import json

from grammateus.nucleo.llm import RespostaLLM

TEXTO = """CONTRATO DE PLANO DE SAUDE

Contratante: Beltrano Álvaro de Tal Souza, CPF 111.444.777-35.

Cláusula 1 - Da vigência
O contrato começa em 2026-01-10 e dura 12 meses.

Cláusula 5 - Das carências
Parto: 300 dias. Consultas: 30 dias. Ressonância magnética: 180 dias.

Cláusula 8 - Da rescisão
Multa de 20% das mensalidades restantes. Aviso prévio de 30 dias.
"""

FICHA = {
    "inicio": "2026-01-10",
    "vigencia_meses": 12,
    "mensalidade_centavos": 50000,
    "multa_tipo": "percentual_do_restante",
    "multa_percentual": 20,
    "aviso_previo_dias": 30,
    "carencias": [
        {"procedimento": "parto", "dias": 300},
        {"procedimento": "consulta", "dias": 30},
        {"procedimento": "ressonância magnética", "dias": 180},
    ],
}


def resposta_ficha(ficha: dict | None = None, cercada: bool = False) -> RespostaLLM:
    corpo = json.dumps(FICHA if ficha is None else ficha)
    return RespostaLLM(texto=f"```json\n{corpo}\n```" if cercada else corpo)


class EmbeddingsFalso:
    """Vetor por contagem de palavras (16 posições): textos com palavras iguais ficam parecidos."""

    def __init__(self) -> None:
        self.recebidos: list[list[str]] = []

    def vetores(self, textos: list[str]) -> list[list[float]]:
        self.recebidos.append(list(textos))
        saida = []
        for t in textos:
            v = [0.0] * 16
            for palavra in t.lower().split():
                v[sum(map(ord, palavra.strip(".,:-"))) % 16] += 1.0
            saida.append(v)
        return saida


def pdf_simples(linhas: list[str]) -> bytes:
    """Monta um PDF mínimo (uma página, fonte Helvetica) com as linhas de texto."""
    escapado = [l.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for l in linhas]
    fluxo = "BT /F1 12 Tf 14 TL 50 750 Td " + " ".join(f"({l}) Tj T*" for l in escapado) + " ET"
    objetos = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(fluxo)} >>\nstream\n{fluxo}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    saida = b"%PDF-1.4\n"
    posicoes = []
    for i, corpo in enumerate(objetos, start=1):
        posicoes.append(len(saida))
        saida += f"{i} 0 obj\n{corpo}\nendobj\n".encode("latin-1")
    inicio_xref = len(saida)
    saida += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode()
    for p in posicoes:
        saida += f"{p:010d} 00000 n \n".encode()
    saida += f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{inicio_xref}\n%%EOF".encode()
    return saida


def pdf_com_paginas(n: int, texto: str = "Pagina") -> bytes:
    """PDF mínimo com 'n' páginas, cada uma com uma linha de texto."""
    objetos = ["<< /Type /Catalog /Pages 2 0 R >>"]
    filhos = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objetos.append(f"<< /Type /Pages /Kids [{filhos}] /Count {n} >>")
    fonte = 3 + 2 * n
    for i in range(n):
        fluxo = f"BT /F1 12 Tf 50 750 Td ({texto} {i}) Tj ET"
        objetos.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 {fonte} 0 R >> >> >>"
        )
        objetos.append(f"<< /Length {len(fluxo)} >>\nstream\n{fluxo}\nendstream")
    objetos.append("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    saida = b"%PDF-1.4\n"
    posicoes = []
    for i, corpo in enumerate(objetos, start=1):
        posicoes.append(len(saida))
        saida += f"{i} 0 obj\n{corpo}\nendobj\n".encode("latin-1")
    inicio_xref = len(saida)
    saida += f"xref\n0 {len(objetos) + 1}\n0000000000 65535 f \n".encode()
    for pos in posicoes:
        saida += f"{pos:010d} 00000 n \n".encode()
    saida += f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{inicio_xref}\n%%EOF".encode()
    return saida
