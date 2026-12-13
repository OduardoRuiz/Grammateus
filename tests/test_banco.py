"""Testes do banco SQLite: pragmas, memória e arquivo."""

import threading

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from grammateus.nucleo.banco import (
    Base,
    criar_fabrica_sessao,
    criar_motor,
    criar_tabelas,
)


def test_chaves_estrangeiras_ligadas():
    motor = criar_motor()
    with motor.connect() as conexao:
        assert conexao.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_wal_ligado_em_arquivo(tmp_path):
    motor = criar_motor(tmp_path / "teste.sqlite")
    with motor.connect() as conexao:
        assert conexao.execute(text("PRAGMA journal_mode")).scalar() == "wal"


def test_cria_pasta_que_nao_existe(tmp_path):
    caminho = tmp_path / "nova" / "pasta" / "teste.sqlite"
    motor = criar_motor(caminho)
    with motor.connect():
        pass
    assert caminho.exists()


def test_chave_estrangeira_barra_linha_orfa():
    motor = criar_motor()
    with motor.begin() as conexao:
        conexao.execute(text("CREATE TABLE pai (id INTEGER PRIMARY KEY)"))
        conexao.execute(
            text(
                "CREATE TABLE filho (id INTEGER PRIMARY KEY, "
                "pai_id INTEGER NOT NULL REFERENCES pai(id))"
            )
        )
    with pytest.raises(IntegrityError):
        with motor.begin() as conexao:
            conexao.execute(text("INSERT INTO filho (pai_id) VALUES (999)"))


def test_memoria_compartilha_dados_entre_conexoes():
    motor = criar_motor()
    with motor.begin() as conexao:
        conexao.execute(text("CREATE TABLE t (x INTEGER)"))
        conexao.execute(text("INSERT INTO t VALUES (1)"))
    with motor.connect() as conexao:
        assert conexao.execute(text("SELECT x FROM t")).scalar() == 1


def test_espera_por_trava_configurada():
    motor = criar_motor()
    with motor.connect() as conexao:
        assert conexao.execute(text("PRAGMA busy_timeout")).scalar() == 5000


def test_memoria_funciona_em_outra_thread():
    """O FastAPI atende em outra thread: o banco em memória tem que ser o mesmo."""
    motor = criar_motor()
    with motor.begin() as conexao:
        conexao.execute(text("CREATE TABLE t (x INTEGER)"))
        conexao.execute(text("INSERT INTO t VALUES (7)"))
    resultado = []

    def ler() -> None:
        with motor.connect() as conexao:
            resultado.append(conexao.execute(text("SELECT x FROM t")).scalar())

    thread = threading.Thread(target=ler)
    thread.start()
    thread.join()
    assert resultado == [7]


class TabelaDeTesteBanco(Base):
    """Tabela só para os testes."""

    __tablename__ = "tabela_de_teste_banco"
    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str]


def test_criar_tabelas_cria_as_tabelas_da_base():
    motor = criar_motor()
    criar_tabelas(motor)
    assert "tabela_de_teste_banco" in inspect(motor).get_table_names()


def test_objeto_continua_legivel_depois_do_commit():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as sessao:
        item = TabelaDeTesteBanco(nome="falso")
        sessao.add(item)
        sessao.commit()
    # com a sessão fechada, ler o atributo não pode tentar ir ao banco
    assert item.nome == "falso"
    assert "nome" in vars(item)
