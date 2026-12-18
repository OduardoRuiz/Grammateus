"""Tabela de lembretes e rotinas. O texto é guardado JÁ ANONIMIZADO."""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from grammateus.nucleo.banco import Base

ATIVO = "ativo"
CONCLUIDO = "concluido"
CANCELADO = "cancelado"
EXPIRADO = "expirado"  # exigia confirmação e o dono não respondeu


class Lembrete(Base):
    """Um aviso agendado. Horários são locais (sem fuso), no relógio da máquina."""

    __tablename__ = "lembretes"

    id: Mapped[int] = mapped_column(primary_key=True)
    texto: Mapped[str] = mapped_column(String(80))
    base_em: Mapped[datetime] = mapped_column(DateTime)  # horário combinado (a repetição diária parte dele)
    proximo_em: Mapped[datetime] = mapped_column(DateTime, index=True)  # quando o próximo aviso é devido
    repete_diario: Mapped[bool] = mapped_column(Boolean, default=False)
    exige_confirmacao: Mapped[bool] = mapped_column(Boolean, default=False)
    aguardando: Mapped[bool] = mapped_column(Boolean, default=False)  # avisou e espera o "feito"
    avisos: Mapped[int] = mapped_column(Integer, default=0)  # quantos avisos desta rodada já saíram
    estado: Mapped[str] = mapped_column(String(12), default=ATIVO, index=True)
