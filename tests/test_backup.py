"""Testes do backup criptografado. Banco e senha FALSOS, tudo em pasta temporária."""

import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from grammateus.nucleo import backup
from grammateus.nucleo.backup import (
    GUARDAR_ULTIMOS,
    MAGIA,
    BackupInvalido,
    BancoInexistente,
    DestinoOcupado,
    SenhaFraca,
    criptografar,
    descriptografar,
    fazer_backup,
    listar_backups,
    restaurar,
)

SENHA = "senha-falsa-de-teste-123"
AGORA = datetime(2026, 12, 15, 3, 0, 0)


@pytest.fixture
def banco(tmp_path) -> Path:
    caminho = tmp_path / "origem" / "banco.sqlite"
    caminho.parent.mkdir()
    ligacao = sqlite3.connect(caminho)
    ligacao.execute("PRAGMA journal_mode=WAL")
    ligacao.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, texto TEXT)")
    ligacao.executemany("INSERT INTO t (texto) VALUES (?)", [("alfa",), ("beta",)])
    ligacao.commit()
    ligacao.close()
    return caminho


def _ler(caminho: Path) -> list[str]:
    ligacao = sqlite3.connect(caminho)
    try:
        return [linha[0] for linha in ligacao.execute("SELECT texto FROM t ORDER BY id")]
    finally:
        ligacao.close()


# ---------- criptografia ----------


def test_ida_e_volta():
    assert descriptografar(criptografar(b"dados falsos", SENHA), SENHA) == b"dados falsos"


def test_nao_deixa_texto_aberto_e_cada_vez_e_diferente():
    a, b = criptografar(b"segredo-falso-no-pacote", SENHA), criptografar(b"segredo-falso-no-pacote", SENHA)
    assert a != b and b"segredo-falso" not in a and a.startswith(MAGIA)


def test_senha_errada_falha():
    with pytest.raises(BackupInvalido):
        descriptografar(criptografar(b"x", SENHA), "outra-senha-qualquer-1")


@pytest.mark.parametrize("posicao", [0, 10, 30, -1])
def test_arquivo_adulterado_falha(posicao):
    pacote = bytearray(criptografar(b"conteudo", SENHA))
    pacote[posicao] ^= 1
    with pytest.raises(BackupInvalido):
        descriptografar(bytes(pacote), SENHA)


@pytest.mark.parametrize("lixo", [b"", b"curto", MAGIA, b"OUTRAMAG" + b"x" * 60])
def test_lixo_nao_e_backup(lixo):
    with pytest.raises(BackupInvalido):
        descriptografar(lixo, SENHA)


def test_senha_curta_e_recusada():
    with pytest.raises(SenhaFraca):
        criptografar(b"x", "curta")
    assert criptografar(b"x", "a" * 12)  # 12 passa


# ---------- fazer e restaurar ----------


def test_backup_e_restauracao_devolvem_o_mesmo_banco(banco, tmp_path):
    arquivo = fazer_backup(banco, tmp_path / "destino", SENHA, AGORA)
    assert arquivo.name == "grammateus-backup-20261215-030000.bin"
    assert b"alfa" not in arquivo.read_bytes()  # nada em texto aberto
    gravados = restaurar(arquivo, SENHA, tmp_path / "novo")
    assert [g.name for g in gravados] == ["banco.sqlite"]
    assert _ler(tmp_path / "novo" / "banco.sqlite") == ["alfa", "beta"]


def test_inclui_o_env_quando_informado(banco, tmp_path):
    env = tmp_path / ".env"
    env.write_text("PASTA_DADOS=falsa\n", encoding="utf-8")
    arquivo = fazer_backup(banco, tmp_path / "d", SENHA, AGORA, arquivo_env=env)
    assert b"PASTA_DADOS" not in arquivo.read_bytes()
    gravados = restaurar(arquivo, SENHA, tmp_path / "novo")
    assert sorted(g.name for g in gravados) == ["banco.sqlite", "env.restaurado"]
    assert (tmp_path / "novo" / "env.restaurado").read_text(encoding="utf-8") == "PASTA_DADOS=falsa\n"


def test_env_inexistente_e_ignorado(banco, tmp_path):
    arquivo = fazer_backup(banco, tmp_path / "d", SENHA, AGORA, arquivo_env=tmp_path / "nao_existe")
    assert [g.name for g in restaurar(arquivo, SENHA, tmp_path / "n")] == ["banco.sqlite"]


def test_backup_com_o_banco_aberto_em_wal(banco, tmp_path):
    aberta = sqlite3.connect(banco)
    aberta.execute("INSERT INTO t (texto) VALUES ('gama')")  # ainda sem commit no arquivo principal
    aberta.commit()
    arquivo = fazer_backup(banco, tmp_path / "d", SENHA, AGORA)
    aberta.close()
    restaurar(arquivo, SENHA, tmp_path / "n")
    assert _ler(tmp_path / "n" / "banco.sqlite") == ["alfa", "beta", "gama"]


def test_nao_cria_banco_vazio_se_ele_nao_existe(tmp_path):
    with pytest.raises(BancoInexistente):
        fazer_backup(tmp_path / "nada.sqlite", tmp_path / "d", SENHA, AGORA)
    assert not (tmp_path / "d").exists() or listar_backups(tmp_path / "d") == []


def test_senha_fraca_nao_cria_arquivo(banco, tmp_path):
    with pytest.raises(SenhaFraca):
        fazer_backup(banco, tmp_path / "d", "curta", AGORA)
    assert listar_backups(tmp_path / "d") == []


def test_banco_de_origem_nao_e_alterado(banco, tmp_path):
    antes = banco.read_bytes()
    fazer_backup(banco, tmp_path / "d", SENHA, AGORA)
    assert _ler(banco) == ["alfa", "beta"] and banco.stat().st_size == len(antes)


# ---------- rotação ----------


def test_guarda_so_os_5_ultimos_e_mexe_so_nos_proprios(banco, tmp_path):
    destino = tmp_path / "d"
    destino.mkdir()
    (destino / "outra-coisa.txt").write_text("nao mexer")
    (destino / "grammateus-backup-invalido.bin").write_text("nome fora do padrao")
    for dias in range(8):
        fazer_backup(banco, destino, SENHA, AGORA + timedelta(days=dias))
    nomes = [p.name for p in listar_backups(destino)]
    assert len(nomes) == GUARDAR_ULTIMOS == 5
    assert nomes[0] == "grammateus-backup-20261218-030000.bin" and nomes[-1] == "grammateus-backup-20261222-030000.bin"
    assert (destino / "outra-coisa.txt").exists() and (destino / "grammateus-backup-invalido.bin").exists()


def test_nao_sobra_arquivo_provisorio(banco, tmp_path):
    fazer_backup(banco, tmp_path / "d", SENHA, AGORA)
    assert [p.name for p in (tmp_path / "d").iterdir()] == ["grammateus-backup-20261215-030000.bin"]


def test_listar_pasta_inexistente():
    assert listar_backups(Path("C:/pasta/que/nao/existe")) == []


# ---------- restauração ----------


def test_restaurar_nao_sobrescreve(banco, tmp_path):
    arquivo = fazer_backup(banco, tmp_path / "d", SENHA, AGORA)
    novo = tmp_path / "novo"
    restaurar(arquivo, SENHA, novo)
    antes = (novo / "banco.sqlite").read_bytes()
    with pytest.raises(DestinoOcupado):
        restaurar(arquivo, SENHA, novo)
    assert (novo / "banco.sqlite").read_bytes() == antes


def test_restaurar_com_senha_errada_nao_grava(banco, tmp_path):
    arquivo = fazer_backup(banco, tmp_path / "d", SENHA, AGORA)
    with pytest.raises(BackupInvalido):
        restaurar(arquivo, "senha-errada-qualquer", tmp_path / "novo")
    assert not (tmp_path / "novo").exists()


def test_restaurar_pacote_sem_banco(tmp_path):
    import io
    import tarfile

    saida = io.BytesIO()
    with tarfile.open(fileobj=saida, mode="w") as tar:
        info = tarfile.TarInfo("qualquer.txt")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    arquivo = tmp_path / "b.bin"
    arquivo.write_bytes(criptografar(saida.getvalue(), SENHA))
    with pytest.raises(BackupInvalido):
        restaurar(arquivo, SENHA, tmp_path / "novo")


def test_restaurar_ignora_nomes_perigosos_no_pacote(tmp_path):
    import io
    import tarfile

    saida = io.BytesIO()
    with tarfile.open(fileobj=saida, mode="w") as tar:
        for nome in ("banco.sqlite", "../fugiu.txt"):
            info = tarfile.TarInfo(nome)
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
    arquivo = tmp_path / "b.bin"
    arquivo.write_bytes(criptografar(saida.getvalue(), SENHA))
    restaurar(arquivo, SENHA, tmp_path / "novo")
    assert not (tmp_path / "fugiu.txt").exists() and [p.name for p in (tmp_path / "novo").iterdir()] == ["banco.sqlite"]


# ---------- compatibilidade do formato (um backup de hoje tem que abrir amanhã) ----------


def test_chave_derivada_e_sempre_a_mesma_para_mesma_senha_e_sal():
    """Fixa o scrypt (N=2**15, r=8, p=1): mudar qualquer parâmetro tornaria os backups antigos ilegíveis."""
    assert backup._chave("senha-de-teste-123", bytes(range(16))).hex() == (
        "aa15ed75a0d90dbd2233d911f1df00c3232b9ef1a32d9f70be36818d1646ca9d"
    )


def test_formato_do_arquivo_tem_magia_sal_16_nonce_12_e_etiqueta_16():
    assert len(criptografar(b"", SENHA)) == 8 + 16 + 12 + 16
    assert len(criptografar(b"abc", SENHA)) == 8 + 16 + 12 + 3 + 16


def test_cria_pasta_de_destino_aninhada_e_aceita_pasta_ja_existente(banco, tmp_path):
    destino = tmp_path / "a" / "b" / "c"
    fazer_backup(banco, destino, SENHA, AGORA)
    fazer_backup(banco, destino, SENHA, AGORA + timedelta(days=1))  # a pasta já existe
    assert len(listar_backups(destino)) == 2


def test_restaura_em_pasta_aninhada_e_em_pasta_vazia_existente(banco, tmp_path):
    arquivo = fazer_backup(banco, tmp_path / "d", SENHA, AGORA)
    restaurar(arquivo, SENHA, tmp_path / "x" / "y" / "z")
    (tmp_path / "vazia").mkdir()
    restaurar(arquivo, SENHA, tmp_path / "vazia")
    assert (tmp_path / "vazia" / "banco.sqlite").is_file()
