"""Rotas da aba Contratos: ver a ficha de cada contrato e APROVAR a revisão.

Só mostra a ficha (números e prazos, nada pessoal) e o estado da revisão. Aprovar grava, então exige
`confirmado: true` (e o resto da camada segura). O apelido vem validado (nunca caminho nem id). Corrigir a
ficha e apagar o original continuam sendo do dono (scripts.revisar_contrato; apagar o arquivo é com você).
"""

from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from grammateus.modulos.contratos.esquemas import Ficha
from grammateus.modulos.contratos.modelos import Contrato, Trecho
from grammateus.modulos.contratos.servicos import fichas

PADRAO_APELIDO = r"^[a-z0-9_]{2,40}$"


class AprovarFicha(BaseModel):
    """Pedido de aprovação. Sem `confirmado: true` nem chega ao serviço."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    apelido: str = Field(pattern=PADRAO_APELIDO)
    confirmado: Literal[True]


def _contrato_json(c: Contrato, trechos: int) -> dict[str, Any]:
    ficha = Ficha.model_validate_json(c.ficha_json)
    return {
        "apelido": c.apelido,
        "tipo": c.tipo,
        "importado_em": c.importado_em.isoformat(),
        "revisada": c.ficha_revisada,
        "trechos": trechos,
        "ficha": ficha.model_dump(mode="json"),
    }


def instalar_contratos(app: FastAPI, fabrica: sessionmaker) -> None:
    """Registra as rotas da aba Contratos."""

    @app.get("/api/contratos")
    def listar() -> dict[str, Any]:
        with fabrica() as sessao:
            contagens = dict(sessao.execute(select(Trecho.contrato_id, func.count()).group_by(Trecho.contrato_id)).all())
            contratos = sessao.scalars(select(Contrato).order_by(Contrato.apelido)).all()
            return {"contratos": [_contrato_json(c, contagens.get(c.id, 0)) for c in contratos]}

    @app.post("/api/contratos/aprovar")
    def aprovar(entrada: AprovarFicha) -> dict[str, bool]:
        with fabrica() as sessao:
            fichas.aprovar_ficha(sessao, entrada.apelido)
            sessao.commit()
        return {"ok": True}
