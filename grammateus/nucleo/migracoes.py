"""Evolução do esquema do SQLite sem perder dados.

O banco continua sendo um SQLite comum. A versão do esquema fica no próprio arquivo
(`PRAGMA user_version`). Regras:
- tabela NOVA é criada sozinha (create_all), sem passo;
- mudança numa tabela que já existe é um PASSO numerado (ex.: ALTER TABLE ... ADD COLUMN ...),
  aplicado uma vez, em ordem, cada um numa transação (se falhar, desfaz e para);
- antes de aplicar qualquer passo, o banco é copiado para um arquivo de segurança ao lado
  (se a cópia falhar, nada é feito); o sistema nunca apaga essas cópias;
- banco com versão MAIOR que a do código é recusado (não rodar código velho em banco novo);
- banco criado antes das versões (sem versão, mas com tabelas) conta como versão 1.
As mensagens nunca trazem dados do banco.
"""

import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from sqlalchemy import Engine

from grammateus.nucleo.banco import Base
from grammateus.nucleo.config import ConfiguracaoInvalida

VERSAO_BASE = 1  # o esquema como estava quando as versões nasceram


class MigracaoErro(ConfiguracaoInvalida):
    """O banco não está pronto (os scripts mostram a mensagem em vez de 'erro inesperado')."""


class VersaoDoBancoMaior(MigracaoErro):
    """O banco é de uma versão mais nova que este código."""


class CopiaDeSegurancaFalhou(MigracaoErro):
    """Não deu para copiar o banco antes de migrar; nada foi alterado."""


class MigracaoFalhou(MigracaoErro):
    """Um passo falhou e foi desfeito."""


class Passo(NamedTuple):
    """Uma mudança numa tabela existente: leva o banco da versão anterior para 'versao'."""

    versao: int
    descricao: str
    aplicar: Callable[[sqlite3.Connection], None]


# Passos oficiais, em ordem (versao 2, 3, ...). Vazio: o esquema atual é a versão 1.
PASSOS: tuple[Passo, ...] = ()


def versao_alvo(passos: tuple[Passo, ...] = PASSOS) -> int:
    """A versão que o código espera; confere que os passos são 2, 3, 4... sem buracos."""
    for esperado, passo in enumerate(passos, start=VERSAO_BASE + 1):
        if passo.versao != esperado:
            raise ValueError(f"Os passos de migração precisam ser numerados em sequência (esperado {esperado}).")
    return VERSAO_BASE + len(passos)


def _versao(conexao: sqlite3.Connection) -> int:
    return int(conexao.execute("PRAGMA user_version").fetchone()[0])


def _tem_tabelas(conexao: sqlite3.Connection) -> bool:
    achou = conexao.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' LIMIT 1")
    return achou.fetchone() is not None


def _copiar(conexao: sqlite3.Connection, caminho: Path, versao: int, agora: datetime) -> Path:
    """Copia o banco para um arquivo ao lado (API de backup do SQLite, consistente mesmo com WAL)."""
    destino = caminho.with_name(f"{caminho.name}.antes-v{versao}-{agora:%Y%m%d-%H%M%S}.bak")
    if destino.exists():
        raise CopiaDeSegurancaFalhou("Já existe uma cópia de segurança com esse nome; nada foi alterado.")
    copia = None
    try:
        copia = sqlite3.connect(destino)
        conexao.backup(copia)
    except (sqlite3.Error, OSError):
        if copia is not None:
            copia.close()
        destino.unlink(missing_ok=True)  # só o arquivo parcial que acabamos de criar
        raise CopiaDeSegurancaFalhou("Não consegui copiar o banco antes de migrar; nada foi alterado.") from None
    copia.close()
    return destino


def _aplicar(conexao: sqlite3.Connection, passo: Passo) -> None:
    """Um passo, numa transação: ou entra inteiro (com a nova versão) ou nada muda."""
    conexao.execute("BEGIN")
    try:
        passo.aplicar(conexao)
        conexao.execute(f"PRAGMA user_version = {int(passo.versao)}")
        conexao.execute("COMMIT")
    except Exception:
        conexao.execute("ROLLBACK")
        raise MigracaoFalhou(f"O passo {passo.versao} da migração falhou e foi desfeito.") from None


def migrar(
    motor: Engine, caminho: Path | None, agora: datetime, passos: tuple[Passo, ...] = PASSOS
) -> int:
    """Deixa o banco na versão do código. Devolve a versão final.

    'caminho' é o arquivo do banco (None para banco em memória, que não tem cópia de segurança).
    """
    alvo = versao_alvo(passos)
    bruta = motor.raw_connection()
    conexao: sqlite3.Connection = bruta.driver_connection
    modo_antigo = conexao.isolation_level
    conexao.isolation_level = None  # transações controladas aqui (o modo padrão não abre BEGIN para DDL)
    try:
        atual = _versao(conexao)
        if atual > alvo:
            raise VersaoDoBancoMaior("Este banco é de uma versão mais nova que o programa; atualize o programa.")
        if atual == 0 and not _tem_tabelas(conexao):
            Base.metadata.create_all(motor)  # banco novo: já nasce na versão atual
            conexao.execute(f"PRAGMA user_version = {alvo}")
            return alvo
        atual = max(atual, VERSAO_BASE)  # banco de antes das versões
        pendentes = [p for p in passos if p.versao > atual]
        if pendentes and caminho is not None:
            _copiar(conexao, caminho, atual, agora)
        for passo in pendentes:
            _aplicar(conexao, passo)
        Base.metadata.create_all(motor)  # tabelas novas (os passos só cuidam das que já existiam)
        conexao.execute(f"PRAGMA user_version = {alvo}")
        return alvo
    finally:
        conexao.isolation_level = modo_antigo
        bruta.close()
