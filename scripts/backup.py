"""Backup diário criptografado do banco, e restauração.

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.backup
    .\\.venv\\Scripts\\python -m scripts.backup --restaurar ARQUIVO PASTA_DESTINO

O backup precisa de BACKUP_SENHA e BACKUP_DESTINO no .env. Guarda só os 5 últimos. O
arquivo sai criptografado: o que levar para o celular (por pasta sincronizada, por exemplo)
nunca está em texto aberto. A restauração pede a senha na tela e nunca sobrescreve nada.
As mensagens mostram só nomes de arquivo e contagens, nunca valores.
"""

import sys
from collections.abc import Callable
from datetime import datetime
from getpass import getpass
from pathlib import Path

from grammateus.nucleo.backup import BackupErro, fazer_backup, listar_backups, restaurar
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao

USO = "Uso: python -m scripts.backup  |  python -m scripts.backup --restaurar ARQUIVO PASTA_DESTINO"


class ArgumentosInvalidos(Exception):
    """Os argumentos do comando não fazem sentido."""


def _fazer(config: Configuracao, agora: datetime) -> int:
    if config.backup_senha is None or config.backup_destino is None:
        raise ConfiguracaoInvalida("falta definir BACKUP_SENHA e BACKUP_DESTINO no .env.")
    env = Path(__file__).resolve().parents[1] / ".env"
    arquivo = fazer_backup(
        config.caminho_banco, config.backup_destino, config.backup_senha.get_secret_value(), agora, env
    )
    print(f"Backup criado: {arquivo.name} ({arquivo.stat().st_size} bytes).")
    print(f"Backups guardados: {len(listar_backups(config.backup_destino))}.")
    return 0


def _restaurar(argumentos: list[str], pedir_senha: Callable[[], str]) -> int:
    if len(argumentos) != 2:
        raise ArgumentosInvalidos(USO)
    arquivo, destino = Path(argumentos[0]), Path(argumentos[1])
    if not arquivo.is_file():
        raise ArgumentosInvalidos("O arquivo de backup não foi encontrado.")
    gravados = restaurar(arquivo, pedir_senha(), destino)
    print(f"Restaurado: {', '.join(g.name for g in gravados)} em {destino}.")
    return 0


def main(
    argumentos: list[str],
    config: Configuracao | None = None,
    agora: datetime | None = None,
    pedir_senha: Callable[[], str] = lambda: getpass("Senha do backup: "),
) -> int:
    """Devolve 0 se deu certo, 1 se não deu, 2 se o uso está errado."""
    try:
        if argumentos[:1] == ["--restaurar"]:
            return _restaurar(argumentos[1:], pedir_senha)
        if argumentos:
            raise ArgumentosInvalidos(USO)
        config = config or carregar_configuracao()
        return _fazer(config, agora or config.agora_local())
    except ArgumentosInvalidos as erro:
        print(erro)
        return 2
    except (BackupErro, ConfiguracaoInvalida) as erro:
        print(f"Não fiz nada: {erro}")
        return 1
    except Exception as erro:  # noqa: BLE001 - sem detalhes na tela (privacidade)
        print(f"Não fiz nada: erro inesperado ({type(erro).__name__}). Detalhes omitidos.")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
