"""Backup criptografado do banco (e do .env). O pacote é criptografado ANTES de sair da caixa.

Formato do arquivo: MAGIA + sal (16) + nonce (12) + AES-256-GCM(tar do pacote).
A chave vem da senha (scrypt). Se alguém mexer no arquivo ou a senha estiver errada, a
abertura falha (GCM confere a integridade). Nada aqui escreve valores em log ou mensagem.
"""

import io
import os
import re
import sqlite3
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIA = b"GRAMBK01"
TAMANHO_SAL = 16
TAMANHO_NONCE = 12
SENHA_MINIMA = 12
GUARDAR_ULTIMOS = 5
NOME_BANCO = "banco.sqlite"
NOME_ENV = "env.restaurado"
PADRAO_ARQUIVO = re.compile(r"^grammateus-backup-\d{8}-\d{6}\.bin$")
# scrypt: ~32 MB de memória, cabe folgado na caixa (~970 MB de RAM)
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1


class BackupErro(Exception):
    """Base dos erros do backup."""


class SenhaFraca(BackupErro):
    """A senha do backup é curta demais."""


class BancoInexistente(BackupErro):
    """Não há banco para guardar."""


class BackupInvalido(BackupErro):
    """O arquivo não é um backup do Grammateus, está corrompido ou a senha está errada."""


class DestinoOcupado(BackupErro):
    """A restauração recusou sobrescrever um arquivo que já existe."""


def _chave(senha: str, sal: bytes) -> bytes:
    return Scrypt(salt=sal, length=32, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(senha.encode("utf-8"))


def _conferir_senha(senha: str) -> None:
    if len(senha) < SENHA_MINIMA:
        raise SenhaFraca(f"A senha do backup precisa ter pelo menos {SENHA_MINIMA} caracteres.")


def _copia_consistente_do_banco(origem: Path, destino: Path) -> None:
    """Copia o banco com a API de backup do SQLite (seguro mesmo com o banco em uso, em WAL)."""
    ligacao_origem = sqlite3.connect(f"file:{origem.as_posix()}?mode=ro", uri=True)
    ligacao_destino = sqlite3.connect(destino)
    try:
        ligacao_origem.backup(ligacao_destino)
    finally:
        ligacao_destino.close()
        ligacao_origem.close()


def _empacotar(banco: Path, arquivo_env: Path | None) -> bytes:
    """Monta o tar (na memória) com a cópia do banco e, se houver, o .env."""
    saida = io.BytesIO()
    with tempfile.TemporaryDirectory() as pasta, tarfile.open(fileobj=saida, mode="w") as tar:
        copia = Path(pasta) / NOME_BANCO
        _copia_consistente_do_banco(banco, copia)
        tar.add(copia, arcname=NOME_BANCO)
        if arquivo_env is not None and arquivo_env.is_file():
            tar.add(arquivo_env, arcname=NOME_ENV)
    return saida.getvalue()


def criptografar(dados: bytes, senha: str) -> bytes:
    """Criptografa com AES-256-GCM. Sal e nonce novos a cada vez."""
    _conferir_senha(senha)
    sal, nonce = os.urandom(TAMANHO_SAL), os.urandom(TAMANHO_NONCE)
    return MAGIA + sal + nonce + AESGCM(_chave(senha, sal)).encrypt(nonce, dados, MAGIA)


def descriptografar(conteudo: bytes, senha: str) -> bytes:
    """Abre o pacote. Senha errada ou arquivo adulterado levantam BackupInvalido."""
    inicio = len(MAGIA) + TAMANHO_SAL + TAMANHO_NONCE
    if len(conteudo) <= inicio or not conteudo.startswith(MAGIA):
        raise BackupInvalido("Este arquivo não é um backup do Grammateus.")
    sal = conteudo[len(MAGIA) : len(MAGIA) + TAMANHO_SAL]
    nonce = conteudo[len(MAGIA) + TAMANHO_SAL : inicio]
    try:
        return AESGCM(_chave(senha, sal)).decrypt(nonce, conteudo[inicio:], MAGIA)
    except InvalidTag:
        raise BackupInvalido("Senha errada ou arquivo corrompido.") from None


def fazer_backup(
    banco: Path, destino: Path, senha: str, agora: datetime, arquivo_env: Path | None = None
) -> Path:
    """Cria o backup criptografado em 'destino' e apaga os mais antigos (guarda os 5 últimos).

    'agora' vem de fora (nunca datetime.now() aqui dentro). Devolve o caminho criado.
    """
    _conferir_senha(senha)
    if not banco.is_file():
        raise BancoInexistente("O banco não existe: nada para guardar.")
    destino.mkdir(parents=True, exist_ok=True)
    arquivo = destino / f"grammateus-backup-{agora:%Y%m%d-%H%M%S}.bin"
    pacote = criptografar(_empacotar(banco, arquivo_env), senha)
    provisorio = arquivo.with_suffix(".tmp")
    provisorio.write_bytes(pacote)
    os.replace(provisorio, arquivo)  # nunca fica um backup pela metade com o nome final
    _rodar_rotacao(destino)
    return arquivo


def listar_backups(pasta: Path) -> list[Path]:
    """Os backups da pasta, do mais antigo ao mais novo (o nome carrega a data)."""
    if not pasta.is_dir():
        return []
    return sorted(p for p in pasta.iterdir() if p.is_file() and PADRAO_ARQUIVO.match(p.name))


def _rodar_rotacao(pasta: Path) -> None:
    """Apaga os backups mais antigos, mexendo só em arquivos com o nome de backup nosso."""
    for antigo in listar_backups(pasta)[:-GUARDAR_ULTIMOS]:
        antigo.unlink()


def restaurar(arquivo: Path, senha: str, pasta_destino: Path) -> list[Path]:
    """Abre o backup e grava o banco (e o .env como 'env.restaurado') na pasta de destino.

    Recusa sobrescrever: se o banco já existir ali, levanta DestinoOcupado e não grava nada.
    """
    pacote = descriptografar(arquivo.read_bytes(), senha)
    pasta_destino.mkdir(parents=True, exist_ok=True)
    gravados: list[Path] = []
    with tarfile.open(fileobj=io.BytesIO(pacote), mode="r") as tar:
        membros = {m.name: m for m in tar.getmembers() if m.name in {NOME_BANCO, NOME_ENV} and m.isfile()}
        if NOME_BANCO not in membros:
            raise BackupInvalido("O backup não tem o banco.")
        for nome, membro in membros.items():
            if (pasta_destino / nome).exists():
                raise DestinoOcupado(f"Já existe '{nome}' na pasta de destino; não sobrescrevi nada.")
        for nome, membro in membros.items():
            conteudo = tar.extractfile(membro)
            if conteudo is None:
                raise BackupInvalido("O backup está incompleto.")
            alvo = pasta_destino / nome
            alvo.write_bytes(conteudo.read())
            gravados.append(alvo)
    return gravados
