"""Registro dos avisos proativos JÁ enviados, para nunca repetir o mesmo aviso. Só a chave e a data."""

from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from grammateus.nucleo.banco import Base


class AvisoEnviado(Base):
    """Uma chave como 'limite:80:2026-12' ou 'contrato:plano_saude:2027-01-10:30'. Sem texto de mensagem."""

    __tablename__ = "avisos_enviados"

    chave: Mapped[str] = mapped_column(String(120), primary_key=True)
    enviado_em: Mapped[datetime] = mapped_column(DateTime)
