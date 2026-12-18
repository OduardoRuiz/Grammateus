"""Tabela de tarefas (lista tipo Google Tarefas). O texto é guardado JÁ ANONIMIZADO.

Uma tarefa pode não ter data (só fica na lista), ter só o dia (aparece atrasada depois dele) ou
ter dia e hora (aí também gera um lembrete no Telegram, ligado por `lembrete_id`). Subtarefa tem
`pai_id` (só um nível). Horários são locais, sem fuso, no relógio da máquina.
"""

from datetime import date, datetime, time

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Time
from sqlalchemy.orm import Mapped, mapped_column

from grammateus.nucleo.banco import Base


class Tarefa(Base):
    """Uma coisa a fazer."""

    __tablename__ = "tarefas"

    id: Mapped[int] = mapped_column(primary_key=True)
    texto: Mapped[str] = mapped_column(String(80))
    pai_id: Mapped[int | None] = mapped_column(ForeignKey("tarefas.id"), default=None, index=True)
    vence_dia: Mapped[date | None] = mapped_column(Date, default=None)
    vence_hora: Mapped[time | None] = mapped_column(Time, default=None)
    criada_em: Mapped[datetime] = mapped_column(DateTime)
    concluida_em: Mapped[datetime | None] = mapped_column(DateTime, default=None, index=True)
    lembrete_id: Mapped[int | None] = mapped_column(ForeignKey("lembretes.id"), default=None)
    avisos_atraso: Mapped[int] = mapped_column(Integer, default=0)  # quantas cobranças de atraso já saíram
    ultimo_aviso_em: Mapped[datetime | None] = mapped_column(DateTime, default=None)
