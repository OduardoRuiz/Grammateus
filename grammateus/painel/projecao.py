"""Rotas da aba Projeção: gastos cadastrados (pontuais e mensais) + fatura do cartão, mês a mês.

Quem grava (cadastrar e apagar) exige `confirmado: true`, JSON, mesma origem e Pydantic com extra="forbid".
A descrição digitada passa pelo anonimizador (falha fechada) antes de ser gravada.
"""

from collections.abc import Callable
from datetime import date
from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import sessionmaker

from grammateus.modulos.financeiro.servicos import orcamento, projecao
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.nucleo.anonimizador import AnonimizacaoErro, Anonimizador
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.painel.erros import AnonimizacaoIndisponivel, TextoBloqueado

MAX_DIGITADO = 200  # teto do navegador; o serviço corta de verdade em 60


class NovoGasto(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    descricao: str = Field(min_length=1, max_length=MAX_DIGITADO)
    valor_centavos: int = Field(ge=1, le=LIMITE_MAXIMO_CENTAVOS)
    tipo: Literal["pontual", "mensal"]
    data: date | None = None
    dia_do_mes: int | None = Field(default=None, ge=1, le=31)
    confirmado: Literal[True]


class GastoReferencia(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int = Field(ge=1)
    confirmado: Literal[True]


def _estado(fabrica: sessionmaker, hoje: date, dia_fechamento: int, limite_env: int | None) -> dict[str, Any]:
    with fabrica() as sessao:
        limite = orcamento.limite_em_uso(sessao, limite_env)
        p = projecao.projetar(sessao, hoje, dia_fechamento, limite_centavos=limite)
        lista = projecao.cadastrados(sessao)
        gastos = [
            {
                "id": g.id,
                "descricao": g.descricao,
                "valor_centavos": g.valor_centavos,
                "tipo": g.tipo,
                "data": g.data.isoformat() if g.data else None,
                "dia_do_mes": g.dia_do_mes,
            }
            for g in lista
        ]
    return {
        "dia_fechamento": dia_fechamento,
        "fatura_aberta": {
            "ultimo_fechamento": p.fatura_aberta.ultimo_fechamento.isoformat(),
            "fecha_em": p.fatura_aberta.fecha_em.isoformat(),
            "gasto_ate_hoje_centavos": p.fatura_aberta.gasto_ate_hoje_centavos,
        },
        "media_das_faturas_centavos": p.media_das_faturas_centavos,
        "limite_centavos": p.limite_centavos,
        "meses": [
            {
                "ano": m.ano,
                "mes": m.mes,
                "total_centavos": m.total_centavos,
                "parcelas_centavos": m.parcelas_centavos,
                "previsto_centavos": m.previsto_centavos,
                "sobra_centavos": m.sobra_centavos,
                "itens": [
                    {
                        "origem": i.origem,
                        "descricao": i.descricao,
                        "valor_centavos": i.valor_centavos,
                        "data": i.data.isoformat() if i.data else None,
                    }
                    for i in m.itens
                ],
            }
            for m in p.meses
        ],
        "cadastrados": gastos,
    }


def instalar_projecao(
    app: FastAPI,
    fabrica: sessionmaker,
    hoje: Callable[[], date],
    anonimizador: Anonimizador | None,
    config: Configuracao,
) -> None:
    """Registra as rotas da aba Projeção."""

    def seguro(texto: str) -> str:
        if anonimizador is None:
            raise AnonimizacaoIndisponivel("Defina os valores ANON__ no .env para gravar textos.")
        try:
            return anonimizador.anonimizar(texto)
        except AnonimizacaoErro:
            raise TextoBloqueado("O texto foi bloqueado pela anonimização e não foi gravado.") from None

    dia = config.dia_fechamento_cartao
    limite_env = config.limite_mensal_centavos

    @app.get("/api/projecao")
    def ler() -> dict[str, Any]:
        return _estado(fabrica, hoje(), dia, limite_env)

    @app.post("/api/projecao/gasto")
    def cadastrar(entrada: NovoGasto) -> dict[str, Any]:
        texto = seguro(entrada.descricao)
        with fabrica() as sessao:
            try:
                projecao.cadastrar(
                    sessao, texto, entrada.valor_centavos, entrada.tipo, hoje(), entrada.data, entrada.dia_do_mes
                )
                sessao.commit()
            except ErroDeNegocio:
                sessao.rollback()
                raise
        return _estado(fabrica, hoje(), dia, limite_env)

    @app.post("/api/projecao/gasto/apagar")
    def apagar(entrada: GastoReferencia) -> dict[str, Any]:
        with fabrica() as sessao:
            try:
                projecao.apagar(sessao, entrada.id)
                sessao.commit()
            except ErroDeNegocio:
                sessao.rollback()
                raise
        return _estado(fabrica, hoje(), dia, limite_env)
