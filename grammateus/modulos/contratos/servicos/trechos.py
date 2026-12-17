"""Divide o contrato (já anonimizado) em trechos, cada um com a cláusula de onde veio."""

from dataclasses import dataclass

TAMANHO_MAXIMO = 1200
MAX_CLAUSULA = 120


@dataclass(frozen=True)
class TrechoNovo:
    """Um pedaço do contrato: a cláusula (título) e o texto."""

    clausula: str | None
    texto: str


def _quebrar(texto: str) -> list[str]:
    """Junta parágrafos até o tamanho máximo; parágrafo maior que o máximo é cortado em pedaços."""
    pedacos: list[str] = []
    atual = ""
    for paragrafo in (p.strip() for p in texto.split("\n\n") if p.strip()):
        while len(paragrafo) > TAMANHO_MAXIMO:
            if atual:
                pedacos.append(atual)
                atual = ""
            pedacos.append(paragrafo[:TAMANHO_MAXIMO])
            paragrafo = paragrafo[TAMANHO_MAXIMO:]
        if atual and len(atual) + len(paragrafo) + 2 > TAMANHO_MAXIMO:
            pedacos.append(atual)
            atual = ""
        atual = f"{atual}\n\n{paragrafo}" if atual else paragrafo
    if atual:
        pedacos.append(atual)
    return pedacos


def dividir(markdown: str) -> list[TrechoNovo]:
    """Cada título '## ...' abre uma seção; o texto antes do primeiro título fica sem cláusula."""
    secoes: list[tuple[str | None, list[str]]] = [(None, [])]
    for linha in markdown.split("\n"):
        if linha.startswith("## "):
            secoes.append((linha[3:].strip()[:MAX_CLAUSULA], []))
        else:
            secoes[-1][1].append(linha)
    trechos: list[TrechoNovo] = []
    for clausula, linhas in secoes:
        for pedaco in _quebrar("\n".join(linhas)):
            trechos.append(TrechoNovo(clausula, pedaco))
    return trechos
