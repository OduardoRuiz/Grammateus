"""Banco SQLite: cria a conexão com WAL e chaves estrangeiras ligadas."""

from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

EM_MEMORIA = ":memory:"


class Base(DeclarativeBase):
    """Base de todas as tabelas do projeto."""


def _ligar_pragmas(conexao, _registro) -> None:
    """Ajusta cada conexão nova: chaves estrangeiras, WAL e espera por trava."""
    cursor = conexao.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def criar_motor(caminho: Path | str = EM_MEMORIA) -> Engine:
    """Cria o motor do SQLite; ':memory:' serve para os testes."""
    if str(caminho) == EM_MEMORIA:
        motor = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    else:
        Path(caminho).parent.mkdir(parents=True, exist_ok=True)
        motor = create_engine(f"sqlite:///{Path(caminho).as_posix()}")
    event.listen(motor, "connect", _ligar_pragmas)
    return motor


def criar_fabrica_sessao(motor: Engine) -> sessionmaker[Session]:
    """Devolve a fábrica de sessões ligada ao motor."""
    return sessionmaker(bind=motor, expire_on_commit=False)


def criar_tabelas(motor: Engine) -> None:
    """Cria as tabelas que ainda não existem."""
    Base.metadata.create_all(motor)
