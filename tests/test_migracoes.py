"""Testes da evolução do esquema. Bancos e dados FALSOS."""

import sqlite3
from datetime import datetime

import pytest
from sqlalchemy import inspect, text

from grammateus.modulos.contratos import modelos as _contratos  # noqa: F401 - registra as tabelas
from grammateus.modulos.financeiro import modelos as _financeiro  # noqa: F401
from grammateus.modulos.lembretes import modelos as _lembretes  # noqa: F401
from grammateus.nucleo import migracoes
from grammateus.nucleo.banco import criar_motor
from grammateus.nucleo.migracoes import (
    CopiaDeSegurancaFalhou,
    MigracaoErro,
    MigracaoFalhou,
    Passo,
    VersaoDoBancoMaior,
    migrar,
    versao_alvo,
)

AGORA = datetime(2026, 12, 18, 9, 30, 5)


def _add_coluna(conexao: sqlite3.Connection) -> None:
    conexao.execute("ALTER TABLE lembretes ADD COLUMN cor TEXT DEFAULT 'azul'")


def _add_outra(conexao: sqlite3.Connection) -> None:
    conexao.execute("ALTER TABLE lembretes ADD COLUMN nota TEXT")


def _quebra_depois_de_mudar(conexao: sqlite3.Connection) -> None:
    conexao.execute("ALTER TABLE lembretes ADD COLUMN lixo TEXT")
    raise RuntimeError("segredo-do-banco-123")


P2 = Passo(2, "cor", _add_coluna)
P3 = Passo(3, "nota", _add_outra)


def _versao(motor) -> int:
    with motor.connect() as c:
        return c.exec_driver_sql("PRAGMA user_version").scalar_one()


def _colunas(motor, tabela="lembretes") -> set[str]:
    return {c["name"] for c in inspect(motor).get_columns(tabela)}


def _banco_antigo(tmp_path, nome="banco.sqlite"):
    """Banco 'de antes das versões': tem tabelas e dados, user_version 0."""
    caminho = tmp_path / nome
    motor = criar_motor(caminho)
    migrar(motor, caminho, AGORA)  # cria no esquema atual
    with motor.begin() as c:
        c.execute(text("PRAGMA user_version = 0"))
        c.execute(
            text(
                "INSERT INTO lembretes (texto, base_em, proximo_em, repete_diario, exige_confirmacao, aguardando, avisos, estado) "
                "VALUES ('tirar o lixo', '2026-12-19 17:00:00', '2026-12-19 17:00:00', 0, 0, 0, 0, 'ativo')"
            )
        )
    motor.dispose()
    return caminho


def _textos(motor) -> list[str]:
    with motor.connect() as c:
        return [r[0] for r in c.exec_driver_sql("SELECT texto FROM lembretes")]


# ---------- banco novo ----------


def test_banco_novo_em_memoria_nasce_na_versao_atual_com_todas_as_tabelas():
    motor = criar_motor()
    assert migrar(motor, None, AGORA) == versao_alvo() == _versao(motor)
    assert {"lembretes", "contratos", "contas"} <= set(inspect(motor).get_table_names())


def test_banco_novo_com_passos_nasce_ja_na_versao_final_sem_copia(tmp_path):
    caminho = tmp_path / "novo.sqlite"
    motor = criar_motor(caminho)
    assert migrar(motor, caminho, AGORA, (P2, P3)) == 3 and _versao(motor) == 3
    assert list(tmp_path.glob("*.bak")) == []  # banco vazio: nada a proteger


# ---------- banco de antes das versões ----------


def test_banco_antigo_sem_versao_vira_versao_1_sem_mexer_nos_dados(tmp_path):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    assert _versao(motor) == 0
    assert migrar(motor, caminho, AGORA) == 1 and _versao(motor) == 1
    assert _textos(motor) == ["tirar o lixo"] and list(tmp_path.glob("*.bak")) == []


def test_passos_mantem_os_dados_e_acrescentam_a_coluna_com_o_padrao(tmp_path):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    assert migrar(motor, caminho, AGORA, (P2, P3)) == 3
    assert {"cor", "nota"} <= _colunas(motor) and _textos(motor) == ["tirar o lixo"]
    with motor.connect() as c:
        assert c.exec_driver_sql("SELECT cor, nota FROM lembretes").one() == ("azul", None)
    assert _versao(motor) == 3


def test_copia_de_seguranca_tem_os_dados_antigos_e_nome_com_versao_e_hora(tmp_path):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    migrar(motor, caminho, AGORA, (P2,))
    copias = list(tmp_path.glob("*.bak"))
    assert [c.name for c in copias] == ["banco.sqlite.antes-v1-20261218-093005.bak"]
    ligacao = sqlite3.connect(copias[0])
    assert [r[0] for r in ligacao.execute("SELECT texto FROM lembretes")] == ["tirar o lixo"]
    assert "cor" not in {r[1] for r in ligacao.execute("PRAGMA table_info(lembretes)")}  # antes da mudança
    ligacao.close()


def test_rodar_duas_vezes_nao_muda_nada_nem_cria_outra_copia(tmp_path):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    migrar(motor, caminho, AGORA, (P2, P3))
    migrar(motor, caminho, AGORA.replace(minute=45), (P2, P3))
    assert _versao(motor) == 3 and len(list(tmp_path.glob("*.bak"))) == 1 and _textos(motor) == ["tirar o lixo"]


def test_so_aplica_os_passos_que_faltam(tmp_path):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    migrar(motor, caminho, AGORA, (P2,))
    migrar(motor, caminho, AGORA.replace(hour=10), (P2, P3))  # só o 3 roda
    assert _versao(motor) == 3 and [c.name[-28:] for c in sorted(tmp_path.glob("*.bak"))] == [
        "antes-v1-20261218-093005.bak",
        "antes-v2-20261218-103005.bak",
    ]


def test_tabela_nova_aparece_sem_passo(tmp_path):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    with motor.begin() as c:
        c.execute(text("DROP TABLE lembretes"))  # simula banco de antes dessa tabela existir
    migrar(motor, caminho, AGORA)
    assert "lembretes" in inspect(motor).get_table_names() and _versao(motor) == 1


# ---------- falhas ----------


def test_passo_que_falha_desfaz_tudo_dele_para_e_nao_vaza_o_erro(tmp_path):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    with pytest.raises(MigracaoFalhou) as erro:
        migrar(motor, caminho, AGORA, (Passo(2, "quebra", _quebra_depois_de_mudar),))
    assert "passo 2" in str(erro.value) and "segredo-do-banco-123" not in str(erro.value)
    assert "lixo" not in _colunas(motor) and _versao(motor) == 0 and _textos(motor) == ["tirar o lixo"]
    assert len(list(tmp_path.glob("*.bak"))) == 1  # a cópia ficou


def test_falha_no_terceiro_passo_deixa_o_banco_consistente_na_versao_2(tmp_path):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    with pytest.raises(MigracaoFalhou):
        migrar(motor, caminho, AGORA, (P2, Passo(3, "quebra", _quebra_depois_de_mudar)))
    assert _versao(motor) == 2 and "cor" in _colunas(motor) and "lixo" not in _colunas(motor)
    migrar(motor, caminho, AGORA.replace(hour=11), (P2, P3))  # corrigido o passo, segue de onde parou
    assert _versao(motor) == 3 and "nota" in _colunas(motor)


def test_banco_de_versao_maior_e_recusado_sem_mexer(tmp_path):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    with motor.begin() as c:
        c.execute(text("PRAGMA user_version = 9"))
    with pytest.raises(VersaoDoBancoMaior, match="mais nova"):
        migrar(motor, caminho, AGORA, (P2,))
    assert _versao(motor) == 9 and "cor" not in _colunas(motor) and list(tmp_path.glob("*.bak")) == []


def test_sem_copia_nada_e_alterado(tmp_path):
    caminho = _banco_antigo(tmp_path)
    (tmp_path / "banco.sqlite.antes-v1-20261218-093005.bak").write_text("ocupado")
    motor = criar_motor(caminho)
    with pytest.raises(CopiaDeSegurancaFalhou):
        migrar(motor, caminho, AGORA, (P2,))
    assert "cor" not in _colunas(motor) and _versao(motor) == 0


def test_erro_de_copia_por_arquivo_impossivel(tmp_path, monkeypatch):
    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)

    def nao_abre(*_a, **_k):
        raise sqlite3.OperationalError("sem permissão")

    real = sqlite3.connect
    monkeypatch.setattr(migracoes.sqlite3, "connect", lambda destino, *a, **k: nao_abre() if str(destino).endswith(".bak") else real(destino, *a, **k))
    with pytest.raises(CopiaDeSegurancaFalhou, match="nada foi alterado"):
        migrar(motor, caminho, AGORA, (P2,))
    assert "cor" not in _colunas(motor) and list(tmp_path.glob("*.bak")) == []


def test_erros_de_migracao_sao_erros_de_configuracao_para_os_scripts():
    from grammateus.nucleo.config import ConfiguracaoInvalida

    assert issubclass(MigracaoErro, ConfiguracaoInvalida)
    assert all(issubclass(e, MigracaoErro) for e in (VersaoDoBancoMaior, CopiaDeSegurancaFalhou, MigracaoFalhou))


# ---------- passos ----------


def test_passos_precisam_ser_numerados_em_sequencia():
    assert versao_alvo((P2, P3)) == 3
    for ruins in ((P3,), (P2, Passo(4, "x", _add_outra)), (Passo(1, "x", _add_outra),)):
        with pytest.raises(ValueError, match="sequência"):
            versao_alvo(ruins)


def test_passos_oficiais_estao_em_ordem():
    assert versao_alvo() == migracoes.VERSAO_BASE + len(migracoes.PASSOS)


def test_em_memoria_aplica_passos_sem_copia():
    motor = criar_motor()
    with motor.begin() as c:
        c.execute(text("CREATE TABLE lembretes (id INTEGER PRIMARY KEY, texto TEXT)"))
    assert migrar(motor, None, AGORA, (P2,)) == 2 and "cor" in _colunas(motor)


# ---------- nos scripts ----------


def test_scripts_deixam_o_banco_na_versao_atual(tmp_path):
    """O painel, mesmo com banco antigo (sem versão), marca a versão e preserva os dados."""
    from grammateus.nucleo.config import Configuracao
    from scripts import painel as cmd_painel

    caminho = _banco_antigo(tmp_path)
    config = Configuracao(_env_file=None, pasta_dados=tmp_path)
    assert config.caminho_banco == caminho
    cmd_painel.preparar([], config)
    motor = criar_motor(caminho)
    assert _versao(motor) == versao_alvo() and _textos(motor) == ["tirar o lixo"]


def test_painel_recusa_banco_de_versao_maior_com_mensagem(tmp_path, capsys):
    from grammateus.nucleo.config import Configuracao
    from scripts import painel as cmd_painel

    caminho = _banco_antigo(tmp_path)
    motor = criar_motor(caminho)
    with motor.begin() as c:
        c.execute(text("PRAGMA user_version = 99"))
    motor.dispose()
    config = Configuracao(_env_file=None, pasta_dados=tmp_path)
    assert cmd_painel.main([], config) == 1
    assert "mais nova" in capsys.readouterr().out
