"""Rotas do mentor na aba Projeção: boletos (digitados), assinaturas e parcelas do cartão.

Quem grava exige `confirmado: true`, JSON, mesma origem e Pydantic com extra="forbid". A descrição do boleto
passa pelo anonimizador (falha fechada) antes de ser gravada. Assinaturas e parcelas só são lidas.
"""

from collections.abc import Callable
from datetime import date
from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import sessionmaker

from grammateus.modulos.financeiro.servicos import assinaturas, boletos, parcelas
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.nucleo.anonimizador import AnonimizacaoErro, Anonimizador
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.painel.erros import AnonimizacaoIndisponivel, TextoBloqueado

MAX_DIGITADO = 200  # teto do navegador; o serviço corta de verdade em 60


class NovoBoleto(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    descricao: str = Field(min_length=1, max_length=MAX_DIGITADO)
    valor_centavos: int = Field(ge=1, le=LIMITE_MAXIMO_CENTAVOS)
    vencimento: date
    confirmado: Literal[True]


class BoletoReferencia(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int = Field(ge=1)
    confirmado: Literal[True]


def _boleto(b: Any, hoje: date) -> dict[str, Any]:
    return {
        "id": b.id,
        "descricao": b.descricao,
        "valor_centavos": b.valor_centavos,
        "vencimento": b.vencimento.isoformat(),
        "pago_em": b.pago_em.isoformat() if b.pago_em else None,
        "atrasado": b.pago_em is None and b.vencimento < hoje,
    }


def _estado(fabrica: sessionmaker, hoje: date) -> dict[str, Any]:
    with fabrica() as sessao:
        return {
            "boletos": [_boleto(b, hoje) for b in boletos.a_pagar(sessao)],
            "boletos_pagos": [_boleto(b, hoje) for b in boletos.pagos_recentes(sessao, hoje)],
            "assinaturas": [
                {"nome": a.nome, "valor_mensal_centavos": a.valor_mensal_centavos, "por_ano_centavos": a.por_ano_centavos}
                for a in assinaturas.detectar_assinaturas(sessao, hoje)
            ],
            "parcelamentos": [
                {"loja": p.loja, "valor_centavos": p.valor_centavos, "restantes": p.restantes, "total": p.total}
                for p in parcelas.em_andamento(sessao)
            ],
        }


def instalar_mentor(app: FastAPI, fabrica: sessionmaker, hoje: Callable[[], date], anonimizador: Anonimizador | None) -> None:
    """Registra as rotas de boletos, assinaturas e parcelas."""

    def seguro(texto: str) -> str:
        if anonimizador is None:
            raise AnonimizacaoIndisponivel("Defina os valores ANON__ no .env para gravar textos.")
        try:
            return anonimizador.anonimizar(texto)
        except AnonimizacaoErro:
            raise TextoBloqueado("O texto foi bloqueado pela anonimização e não foi gravado.") from None

    def gravar(acao: Callable[[Any], None]) -> dict[str, Any]:
        with fabrica() as sessao:
            try:
                acao(sessao)
                sessao.commit()
            except ErroDeNegocio:
                sessao.rollback()
                raise
        return _estado(fabrica, hoje())

    @app.get("/api/mentor")
    def ler() -> dict[str, Any]:
        return _estado(fabrica, hoje())

    @app.post("/api/boletos/novo")
    def novo(entrada: NovoBoleto) -> dict[str, Any]:
        texto = seguro(entrada.descricao)
        return gravar(lambda s: boletos.cadastrar(s, texto, entrada.valor_centavos, entrada.vencimento, hoje()))

    @app.post("/api/boletos/pagar")
    def pagar(entrada: BoletoReferencia) -> dict[str, Any]:
        return gravar(lambda s: boletos.marcar_pago(s, entrada.id, hoje()))

    @app.post("/api/boletos/desfazer")
    def desfazer(entrada: BoletoReferencia) -> dict[str, Any]:
        return gravar(lambda s: boletos.desmarcar_pago(s, entrada.id))

    @app.post("/api/boletos/apagar")
    def apagar(entrada: BoletoReferencia) -> dict[str, Any]:
        return gravar(lambda s: boletos.apagar(s, entrada.id))
