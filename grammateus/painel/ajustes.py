"""Rotas da aba Ajustes: o limite mensal. O valor do painel (no banco) vale mais que o LIMITE_MENSAL do .env.

Grava, então exige `confirmado: true` (e o resto da camada segura). O valor vem em centavos, inteiro.
"""

from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import sessionmaker

from grammateus.modulos.financeiro.servicos import orcamento
from grammateus.nucleo.config import Configuracao


class NovoLimite(BaseModel):
    """`limite_centavos: null` volta a valer o do .env. Sem `confirmado: true` nem chega ao serviço."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    limite_centavos: int | None = Field(default=None, ge=1, le=orcamento.LIMITE_MAXIMO_CENTAVOS)
    confirmado: Literal[True]


def _estado(fabrica: sessionmaker, config: Configuracao) -> dict[str, Any]:
    with fabrica() as sessao:
        do_painel = orcamento.limite_do_painel(sessao)
    do_env = config.limite_mensal_centavos
    origem = "painel" if do_painel is not None else ("env" if do_env is not None else None)
    return {"limite_centavos": do_painel if do_painel is not None else do_env, "origem": origem}


def instalar_ajustes(app: FastAPI, fabrica: sessionmaker, config: Configuracao) -> None:
    """Registra as rotas da aba Ajustes."""

    @app.get("/api/ajustes")
    def ler() -> dict[str, Any]:
        return _estado(fabrica, config)

    @app.post("/api/ajustes/limite")
    def definir(entrada: NovoLimite) -> dict[str, Any]:
        with fabrica() as sessao:
            orcamento.definir_limite(sessao, entrada.limite_centavos)
            sessao.commit()
        return _estado(fabrica, config)
