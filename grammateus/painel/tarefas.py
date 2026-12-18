"""Rotas da aba Tarefas e lembretes. Toda rota que GRAVA exige `confirmado: true` (o botão só manda
depois do clique do dono), JSON, mesma origem (o guarda do acesso) e passa por Pydantic com extra="forbid".
O texto digitado passa pelo anonimizador (falha fechada) antes de ser gravado.
"""

from collections.abc import Callable
from datetime import date, datetime, time
from typing import Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from grammateus.modulos.lembretes.servicos import agenda
from grammateus.modulos.lembretes.servicos.agenda import LembreteInvalido
from grammateus.modulos.tarefas.modelos import Tarefa
from grammateus.modulos.tarefas.servicos import tarefas
from grammateus.modulos.tarefas.servicos.tarefas import TarefaVista
from grammateus.nucleo.anonimizador import AnonimizacaoErro, Anonimizador
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.painel.erros import AnonimizacaoIndisponivel, TextoBloqueado

MAX_DIGITADO = 200  # teto do que o navegador manda; o serviço corta de verdade em 80


class Gravacao(BaseModel):
    """Base de todo pedido que grava: sem `confirmado: true` nem chega ao serviço."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    confirmado: Literal[True]


class NovaTarefa(Gravacao):
    texto: str = Field(min_length=1, max_length=MAX_DIGITADO)
    vence_dia: date | None = None
    vence_hora: time | None = None
    pai_id: int | None = Field(default=None, ge=1)


class TarefaReferencia(Gravacao):
    id: int = Field(ge=1)


class NovoLembrete(Gravacao):
    texto: str = Field(min_length=1, max_length=MAX_DIGITADO)
    data: date
    hora: time
    repete_diario: bool = False
    exige_confirmacao: bool = False


class EdicaoDeLembrete(NovoLembrete):
    id: int = Field(ge=1)


def _tarefa_json(t: TarefaVista) -> dict[str, Any]:
    return {
        "id": t.id,
        "texto": t.texto,
        "vence_dia": t.vence_dia.isoformat() if t.vence_dia else None,
        "vence_hora": t.vence_hora.strftime("%H:%M") if t.vence_hora else None,
        "atrasada": t.atrasada,
        "concluida_em": t.concluida_em.isoformat(timespec="minutes") if t.concluida_em else None,
        "com_lembrete": t.com_lembrete,
        "subtarefas": [_tarefa_json(s) for s in t.subtarefas],
    }


def instalar_tarefas(
    app: FastAPI,
    fabrica: sessionmaker,
    agora: Callable[[], datetime],
    anonimizador: Anonimizador | None,
) -> None:
    """Registra as rotas da aba Tarefas e lembretes."""

    def seguro(texto: str) -> str:
        if anonimizador is None:
            raise AnonimizacaoIndisponivel("Defina os valores ANON__ no .env para gravar textos.")
        try:
            return anonimizador.anonimizar(texto)
        except AnonimizacaoErro:
            raise TextoBloqueado("O texto foi bloqueado pela anonimização e não foi gravado.") from None

    @app.get("/api/tarefas")
    def listar() -> dict[str, Any]:
        """Tarefas abertas (com subtarefas), histórico e os lembretes que não pertencem a uma tarefa."""
        agora_ = agora()
        with fabrica() as sessao:
            abertas, historico = tarefas.listar(sessao, agora_)
            ligados = {t for t in sessao.scalars(select(Tarefa.lembrete_id)) if t is not None}
            lembretes = [
                {
                    "id": x.id,
                    "texto": x.texto,
                    "base_em": x.base_em.isoformat(timespec="minutes"),
                    "proximo_em": x.proximo_em.isoformat(timespec="minutes"),
                    "repete_diario": x.repete_diario,
                    "exige_confirmacao": x.exige_confirmacao,
                }
                for x in agenda.listar(sessao)
                if x.id not in ligados
            ]
        return {
            "agora": agora_.isoformat(timespec="minutes"),
            "abertas": [_tarefa_json(t) for t in abertas],
            "historico": [_tarefa_json(t) for t in historico],
            "lembretes": lembretes,
        }

    @app.post("/api/tarefas")
    def criar(entrada: NovaTarefa) -> dict[str, Any]:
        texto = seguro(entrada.texto)
        with fabrica() as sessao:
            try:
                tarefa = tarefas.criar(sessao, texto, agora(), entrada.vence_dia, entrada.vence_hora, entrada.pai_id)
                sessao.commit()
            except ErroDeNegocio:
                sessao.rollback()
                raise
            return {"id": tarefa.id}

    def _acao(entrada: TarefaReferencia, executar: Callable[[Any, int], object]) -> dict[str, bool]:
        with fabrica() as sessao:
            try:
                executar(sessao, entrada.id)
                sessao.commit()
            except ErroDeNegocio:
                sessao.rollback()
                raise
        return {"ok": True}

    @app.post("/api/tarefas/concluir")
    def concluir(entrada: TarefaReferencia) -> dict[str, bool]:
        return _acao(entrada, lambda s, i: tarefas.concluir(s, i, agora()))

    @app.post("/api/tarefas/reabrir")
    def reabrir(entrada: TarefaReferencia) -> dict[str, bool]:
        return _acao(entrada, tarefas.reabrir)

    @app.post("/api/tarefas/excluir")
    def excluir(entrada: TarefaReferencia) -> dict[str, bool]:
        return _acao(entrada, tarefas.excluir)

    @app.post("/api/lembretes")
    def criar_lembrete(entrada: NovoLembrete) -> dict[str, int]:
        texto = seguro(entrada.texto)
        with fabrica() as sessao:
            try:
                lembrete = agenda.criar(
                    sessao, texto, datetime.combine(entrada.data, entrada.hora), agora(),
                    repete_diario=entrada.repete_diario, exige_confirmacao=entrada.exige_confirmacao,
                )  # fmt: skip
                sessao.commit()
            except ErroDeNegocio:
                sessao.rollback()
                raise
            return {"id": lembrete.id}

    @app.post("/api/lembretes/editar")
    def editar_lembrete(entrada: EdicaoDeLembrete) -> dict[str, bool]:
        texto = seguro(entrada.texto)
        with fabrica() as sessao:
            try:
                if sessao.scalar(select(Tarefa.id).where(Tarefa.lembrete_id == entrada.id)) is not None:
                    raise LembreteInvalido("Esse aviso pertence a uma tarefa: edite a tarefa.")
                agenda.editar(
                    sessao, entrada.id, texto, datetime.combine(entrada.data, entrada.hora), agora(),
                    entrada.repete_diario, entrada.exige_confirmacao,
                )  # fmt: skip
                sessao.commit()
            except ErroDeNegocio:
                sessao.rollback()
                raise
        return {"ok": True}

    @app.post("/api/lembretes/cancelar")
    def cancelar_lembrete(entrada: TarefaReferencia) -> dict[str, bool]:
        return _acao(entrada, agenda.cancelar)
