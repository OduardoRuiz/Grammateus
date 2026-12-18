"""Rotas das metas por categoria (aba Ajustes). Grava, então exige `confirmado: true` e o resto da camada segura."""

from collections.abc import Callable
from datetime import date
from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import sessionmaker

from grammateus.modulos.financeiro.servicos import metas
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS


class NovaMeta(BaseModel):
    """`limite_centavos: null` apaga a meta da categoria."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    categoria: str = Field(min_length=1, max_length=40)
    limite_centavos: int | None = Field(default=None, ge=1, le=LIMITE_MAXIMO_CENTAVOS)
    confirmado: Literal[True]


def _estado(fabrica: sessionmaker, hoje: date) -> dict[str, Any]:
    with fabrica() as sessao:
        situacoes = metas.situacao_das_metas(sessao, hoje)
    return {
        "metas": [
            {
                "categoria": s.categoria,
                "meta_centavos": s.meta_centavos,
                "gasto_centavos": s.gasto_centavos,
                "percentual": s.percentual,
            }
            for s in situacoes
        ]
    }


def instalar_metas(app: FastAPI, fabrica: sessionmaker, hoje: Callable[[], date]) -> None:
    """Registra as rotas das metas."""

    @app.get("/api/metas")
    def ler() -> dict[str, Any]:
        return _estado(fabrica, hoje())

    @app.post("/api/metas")
    def definir(entrada: NovaMeta) -> dict[str, Any]:
        with fabrica() as sessao:
            metas.definir_meta(sessao, entrada.categoria, entrada.limite_centavos)
            sessao.commit()
        return _estado(fabrica, hoje())
