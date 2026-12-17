"""Busca por sentido nos trechos do contrato (RAG). Devolve trechos COM a cláusula, para citar."""

import math
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from grammateus.modulos.contratos.modelos import Trecho
from grammateus.modulos.contratos.servicos.fichas import obter_contrato
from grammateus.modulos.contratos.servicos.ingestao import desempacotar_vetor
from grammateus.nucleo.embeddings import ClienteEmbeddings
from grammateus.nucleo.erros import ErroDeNegocio

LIMITE_PADRAO = 3
LIMITE_MAXIMO = 6


class BuscaIndisponivel(ErroDeNegocio):
    """Faltam os embeddings (sem chave da API, ou o contrato foi importado sem eles)."""


@dataclass(frozen=True)
class TrechoEncontrado:
    """Um trecho achado, com a cláusula e a semelhança (0 a 1)."""

    clausula: str | None
    texto: str
    semelhanca: float


def cosseno(a: list[float], b: list[float]) -> float:
    """Semelhança entre dois vetores (1 = mesma direção). Vetor nulo ou de tamanho diferente dá 0."""
    if len(a) != len(b):
        return 0.0
    normas = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / normas if normas else 0.0


def buscar(
    sessao: Session, embedder: ClienteEmbeddings | None, apelido: str, pergunta: str, limite: int = LIMITE_PADRAO
) -> list[TrechoEncontrado]:
    """Os trechos mais parecidos com a pergunta, do mais para o menos parecido."""
    contrato = obter_contrato(sessao, apelido)
    if embedder is None:
        raise BuscaIndisponivel("A busca por sentido não está configurada (falta a chave da API).")
    trechos = sessao.scalars(select(Trecho).where(Trecho.contrato_id == contrato.id).order_by(Trecho.ordem)).all()
    if not trechos or any(t.embedding is None for t in trechos):
        raise BuscaIndisponivel("Este contrato foi importado sem embeddings; reimporte com a chave configurada.")
    (vetor,) = embedder.vetores([pergunta])
    pontuados = [
        TrechoEncontrado(t.clausula, t.texto, cosseno(vetor, desempacotar_vetor(t.embedding or b""))) for t in trechos
    ]
    return sorted(pontuados, key=lambda t: t.semelhanca, reverse=True)[: max(1, min(limite, LIMITE_MAXIMO))]
