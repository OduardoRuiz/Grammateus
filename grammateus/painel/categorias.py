"""Rotas de categorias e gastos fixos (aba Ajustes). Tudo que GRAVA exige `confirmado: true`,
JSON, mesma origem (o guarda do acesso) e Pydantic com extra="forbid".

Dá para: cadastrar/apagar palavras-chave de categoria e corrigir a lista de gastos fixos
(excluir um que não é fixo, incluir um que é). A troca manual por nome continua em
`/api/reclassificar` e vale mais que as palavras.
"""

from collections.abc import Callable
from datetime import date
from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import sessionmaker

from grammateus.modulos.financeiro.servicos import categorias, recorrentes


class _Gravacao(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    confirmado: Literal[True]


class NovaRegra(_Gravacao):
    palavra: str = Field(min_length=1, max_length=60)
    categoria: str = Field(min_length=1, max_length=40)


class RegraReferencia(_Gravacao):
    palavra: str = Field(min_length=1, max_length=60)


class AjusteDeFixo(_Gravacao):
    nome: str = Field(min_length=1, max_length=120)
    acao: Literal["excluir", "incluir"]
    valor_centavos: int | None = Field(default=None, ge=1, le=recorrentes.VALOR_MAXIMO_CENTAVOS)
    dia: int | None = Field(default=None, ge=1, le=31)


class FixoReferencia(_Gravacao):
    nome: str = Field(min_length=1, max_length=120)


def _estado(fabrica: sessionmaker, hoje: date) -> dict[str, Any]:
    with fabrica() as sessao:
        regras = categorias.carregar_regras_do_dono(sessao)
        ajustes = recorrentes.carregar_ajustes(sessao)
        fixos = recorrentes.detectar_fixos(sessao, hoje)
    return {
        "categorias": list(categorias.CATEGORIAS),
        "regras": [{"palavra": p, "categoria": c} for p, c in sorted(regras.items())],
        "fixos": [
            {"nome": f.nome, "valor_centavos": f.valor_esperado_centavos, "dia": f.dia_tipico}
            for f in fixos
        ],
        "ajustes_de_fixos": [
            {"nome": a.nome, "acao": a.acao, "valor_centavos": a.valor_centavos, "dia": a.dia}
            for a in sorted(ajustes.values(), key=lambda a: a.nome)
        ],
    }


def instalar_categorias(app: FastAPI, fabrica: sessionmaker, hoje: Callable[[], date]) -> None:
    """Registra as rotas de categorias e fixos."""

    @app.get("/api/categorias/ajustes")
    def ler() -> dict[str, Any]:
        return _estado(fabrica, hoje())

    @app.post("/api/categorias/regra")
    def adicionar(entrada: NovaRegra) -> dict[str, Any]:
        with fabrica() as sessao:
            categorias.adicionar_regra(sessao, entrada.palavra, entrada.categoria)
            sessao.commit()
        return _estado(fabrica, hoje())

    @app.post("/api/categorias/regra/apagar")
    def apagar(entrada: RegraReferencia) -> dict[str, Any]:
        with fabrica() as sessao:
            categorias.remover_regra(sessao, entrada.palavra)
            sessao.commit()
        return _estado(fabrica, hoje())

    @app.post("/api/fixos/ajustar")
    def ajustar(entrada: AjusteDeFixo) -> dict[str, Any]:
        with fabrica() as sessao:
            recorrentes.ajustar_fixo(sessao, entrada.nome, entrada.acao, entrada.valor_centavos, entrada.dia)
            sessao.commit()
        return _estado(fabrica, hoje())

    @app.post("/api/fixos/desfazer")
    def desfazer(entrada: FixoReferencia) -> dict[str, Any]:
        with fabrica() as sessao:
            recorrentes.desfazer_ajuste_fixo(sessao, entrada.nome)
            sessao.commit()
        return _estado(fabrica, hoje())
