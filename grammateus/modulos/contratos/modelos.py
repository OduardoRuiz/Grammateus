"""Tabelas do módulo de contratos. Só texto JÁ ANONIMIZADO é gravado; o original nunca entra."""

from datetime import date

from sqlalchemy import Boolean, Date, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from grammateus.nucleo.banco import Base


class Contrato(Base):
    """Um contrato, identificado por um apelido (ex.: plano_saude). Sem caminho de arquivo."""

    __tablename__ = "contratos"

    id: Mapped[int] = mapped_column(primary_key=True)
    apelido: Mapped[str] = mapped_column(String(40), unique=True)
    tipo: Mapped[str] = mapped_column(String(40))
    sha256: Mapped[str] = mapped_column(String(64), unique=True)  # do original, para avisar de reimportação
    importado_em: Mapped[date] = mapped_column(Date)
    ficha_json: Mapped[str] = mapped_column(Text)  # a Ficha validada
    ficha_revisada: Mapped[bool] = mapped_column(Boolean, default=False)  # só o dono marca


class Trecho(Base):
    """Um pedaço do contrato (anonimizado), com a cláusula de onde veio e o vetor de busca."""

    __tablename__ = "trechos_contrato"

    id: Mapped[int] = mapped_column(primary_key=True)
    contrato_id: Mapped[int] = mapped_column(ForeignKey("contratos.id"), index=True)
    ordem: Mapped[int] = mapped_column(Integer)
    clausula: Mapped[str | None] = mapped_column(String(120), default=None)
    texto: Mapped[str] = mapped_column(Text)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary, default=None)  # floats de 32 bits
