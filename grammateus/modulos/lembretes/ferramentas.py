"""Ferramentas de lembretes para a IA. A IA fala por texto, data e hora (nunca por número).

Criar e cancelar GRAVAM: viram um pedido de confirmação e só rodam depois do 'sim' do dono.
O relógio ('agora') vem do Contexto, nunca da IA; para "daqui a 2 horas" a IA manda 'em_minutos'.
"""

from datetime import date, datetime, time, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from grammateus.modulos.lembretes.servicos import agenda
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.nucleo.ferramentas import Ferramenta, RegistroFerramentas

MAX_MINUTOS = 60 * 24 * 365  # até um ano à frente


class SemRelogio(ErroDeNegocio):
    """O canal não informou o horário do sistema, então não dá para agendar."""


class ArgsSemParametros(BaseModel):
    """Ferramenta sem argumentos."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ArgsCriarLembrete(BaseModel):
    """Um lembrete: o texto e QUANDO (data+hora, só a hora, ou em_minutos)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    texto: str = Field(min_length=1, max_length=agenda.MAX_TEXTO, description="O que lembrar, curto e genérico")
    data: date | None = Field(default=None, description="AAAA-MM-DD; só com 'hora'. Sem data: a próxima vez que a hora chegar")
    hora: time | None = Field(default=None, description="HH:MM (24h)")
    em_minutos: int | None = Field(default=None, ge=1, le=MAX_MINUTOS, description="Alternativa: daqui a quantos minutos")
    repete_diario: bool = False
    exige_confirmacao: bool = Field(default=False, description="True para cobrar 'feito' (ex.: remédio)")

    @model_validator(mode="after")
    def _quando_coerente(self) -> "ArgsCriarLembrete":
        if self.em_minutos is not None and (self.hora is not None or self.data is not None):
            raise ValueError("use 'em_minutos' OU 'hora' (com data opcional), não os dois")
        if self.em_minutos is None and self.hora is None:
            raise ValueError("faltou o quando: informe 'hora' ou 'em_minutos'")
        if self.data is not None and self.hora is None:
            raise ValueError("'data' precisa vir com 'hora'")
        return self


class ArgsCancelarLembrete(BaseModel):
    """Qual lembrete cancelar: palavras do texto dele."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    trecho: str = Field(min_length=3, max_length=agenda.MAX_TEXTO, description="Palavras do texto do lembrete")


def _agora(contexto: Contexto) -> datetime:
    if contexto.agora is None:
        raise SemRelogio("Este canal não sabe a hora do sistema; não consigo agendar.")
    return contexto.agora


def quando_do_pedido(args: ArgsCriarLembrete, agora: datetime) -> datetime:
    """Resolve o pedido em um horário: 'em_minutos', data+hora, ou a próxima vez que a hora chegar."""
    if args.em_minutos is not None:
        return agora + timedelta(minutes=args.em_minutos)
    assert args.hora is not None  # garantido pelo validador
    dia = args.data or agora.date()
    quando = datetime.combine(dia, args.hora.replace(second=0, microsecond=0))
    if args.data is None and quando <= agora:
        quando += timedelta(days=1)
    return quando


DIAS_DA_SEMANA = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


def rotulo_do_dia(quando: datetime, agora: datetime) -> str:
    """'hoje', 'amanhã' ou 'sexta, 25/12' (com o ano se não for o atual)."""
    dias = (quando.date() - agora.date()).days
    if dias == 0:
        return "hoje"
    if dias == 1:
        return "amanhã"
    data = f"{quando:%d/%m}" if quando.year == agora.year else f"{quando:%d/%m/%Y}"
    return f"{DIAS_DA_SEMANA[quando.weekday()]}, {data}"


def _modo(repete: bool, cobra: bool) -> str:
    return (" Repete todo dia." if repete else "") + (" Vou cobrar o 'feito'." if cobra else "")


def _descrever_criar(contexto: Contexto, args: ArgsCriarLembrete) -> str:
    """Frase do pedido de confirmação, já com o horário calculado pelo código."""
    agora = _agora(contexto)
    quando = quando_do_pedido(args, agora)
    if quando <= agora:
        raise agenda.LembreteInvalido("Esse horário já passou.")
    return f"Agendar «{args.texto}» para {rotulo_do_dia(quando, agora)} às {quando:%H:%M}.{_modo(args.repete_diario, args.exige_confirmacao)}"


def _criar_lembrete(contexto: Contexto, args: ArgsCriarLembrete) -> dict[str, Any]:
    agora = _agora(contexto)
    quando = quando_do_pedido(args, agora)
    lembrete = agenda.criar(
        contexto.sessao, args.texto, quando, agora, repete_diario=args.repete_diario, exige_confirmacao=args.exige_confirmacao
    )
    return {
        "agendado_para": f"{lembrete.proximo_em:%d/%m/%Y %H:%M}",
        "texto": lembrete.texto,
        "mensagem": f"Agendado para {rotulo_do_dia(quando, agora)} às {quando:%H:%M}: «{lembrete.texto}».{_modo(args.repete_diario, args.exige_confirmacao)}",
    }


def _descrever_cancelar(contexto: Contexto, args: ArgsCancelarLembrete) -> str:
    return f"Cancelar o lembrete «{agenda.achar_por_trecho(contexto.sessao, args.trecho).texto}»."


def _cancelar_lembrete(contexto: Contexto, args: ArgsCancelarLembrete) -> dict[str, Any]:
    lembrete = agenda.achar_por_trecho(contexto.sessao, args.trecho)
    agenda.cancelar(contexto.sessao, lembrete.id)
    return {"cancelado": lembrete.texto, "mensagem": f"Cancelado: «{lembrete.texto}»."}


def _listar_lembretes(contexto: Contexto, _args: ArgsSemParametros) -> dict[str, Any]:
    return {
        "lembretes": [
            {
                "texto": x.texto,
                "proximo_aviso": f"{x.proximo_em:%d/%m/%Y %H:%M}",
                "todo_dia": x.repete_diario,
                "cobra_feito": x.exige_confirmacao,
                "aguardando_feito": x.aguardando,
            }
            for x in agenda.listar(contexto.sessao)
        ]
    }


FERRAMENTAS: tuple[Ferramenta, ...] = (
    Ferramenta(
        nome="listar_lembretes",
        descricao="Lista os lembretes e rotinas ativos (texto e próximo aviso).",
        argumentos=ArgsSemParametros,
        funcao=_listar_lembretes,
    ),
    Ferramenta(
        nome="criar_lembrete",
        descricao=(
            "Agenda um lembrete avisado pelo Telegram. Informe 'hora' (e 'data' se não for a próxima vez que a hora chegar) "
            "ou 'em_minutos'. Só crie se o dono disse o horário; se faltar, pergunte. Usa texto curto e genérico."
        ),
        argumentos=ArgsCriarLembrete,
        funcao=_criar_lembrete,
        grava=True,
        descrever=_descrever_criar,
    ),
    Ferramenta(
        nome="cancelar_lembrete",
        descricao="Cancela um lembrete ativo, achado por palavras do texto dele (nunca por número).",
        argumentos=ArgsCancelarLembrete,
        funcao=_cancelar_lembrete,
        grava=True,
        descrever=_descrever_cancelar,
    ),
)


def registrar_ferramentas(registro: RegistroFerramentas) -> None:
    """Registra as ferramentas de lembretes no registro do chat."""
    for ferramenta in FERRAMENTAS:
        registro.registrar(ferramenta)
