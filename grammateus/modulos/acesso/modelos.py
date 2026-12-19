"""Tabelas do acesso ao painel: um único usuário (o dono) e as sessões abertas.

Guarda só o HASH da senha e o HASH do token de sessão. O segredo do 2FA fica no banco (que já sai
criptografado no backup); ele é necessário em claro para calcular o código.
"""

from datetime import datetime

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from grammateus.nucleo.banco import Base


class AcessoUsuario(Base):
    """O dono. Só existe uma linha (id 1)."""

    __tablename__ = "acesso_usuario"

    id: Mapped[int] = mapped_column(primary_key=True)
    senha_hash: Mapped[str] = mapped_column(String(200))
    totp_segredo: Mapped[str] = mapped_column(String(64))
    totp_ultimo_passo: Mapped[int] = mapped_column(Integer, default=0)  # impede reusar o mesmo código
    falhas: Mapped[int] = mapped_column(Integer, default=0)
    bloqueado_ate: Mapped[datetime | None] = mapped_column(DateTime, default=None)
    criado_em: Mapped[datetime] = mapped_column(DateTime)


class AcessoSessao(Base):
    """Uma sessão aberta. O token em si só existe no cookie do navegador; aqui fica o hash."""

    __tablename__ = "acesso_sessoes"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    criada_em: Mapped[datetime] = mapped_column(DateTime)
    expira_em: Mapped[datetime] = mapped_column(DateTime, index=True)


class AcessoPasskey(Base):
    """Uma passkey (Face ID, Touch ID, chave de segurança) cadastrada. Só a chave PÚBLICA fica aqui."""

    __tablename__ = "acesso_passkeys"

    id: Mapped[int] = mapped_column(primary_key=True)
    credencial_id: Mapped[str] = mapped_column(String(400), unique=True)  # base64url
    chave_publica: Mapped[str] = mapped_column(String(300))  # base64url do DER (SubjectPublicKeyInfo)
    contador: Mapped[int] = mapped_column(Integer, default=0)
    apelido: Mapped[str] = mapped_column(String(40))
    criada_em: Mapped[datetime] = mapped_column(DateTime)
