"""Sinal de vida do bot: um arquivo pequeno com a hora (em segundos desde 1970), regravado a cada volta.

O vigia (no celular) pergunta à caixa quantos segundos faz que o bot bateu: arquivo velho = bot parado.
O arquivo traz também a hora da própria caixa, para o vigia perceber relógio dessincronizado (comparando
com o relógio dele). Só números: nada de dados do dono. A gravação é atômica (arquivo temporário + troca),
então ninguém lê um arquivo pela metade.
"""

import os
from pathlib import Path

NOME_DO_ARQUIVO = "batimento.txt"
INTERVALO_MINIMO_SEGUNDOS = 30  # o laço do bot roda a cada poucos segundos; não precisa gravar a cada volta
IDADE_MAXIMA_SEGUNDOS = 300  # mais velho que isto = bot parado


def caminho_do_batimento(pasta_dados: Path) -> Path:
    """Onde o arquivo fica (dentro de PASTA_DADOS, fora do repositório)."""
    return pasta_dados / NOME_DO_ARQUIVO


def gravar_batimento(caminho: Path, epoch: float) -> None:
    """Grava a hora atual (epoch inteiro) de forma atômica."""
    temporario = caminho.with_name(caminho.name + ".tmp")
    temporario.write_text(f"{int(epoch)}\n", encoding="ascii")
    os.replace(temporario, caminho)


def ler_batimento(caminho: Path) -> int | None:
    """O epoch gravado, ou None se o arquivo não existe ou está estragado."""
    try:
        return int(caminho.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None


class Batedor:
    """Grava o batimento no máximo uma vez a cada INTERVALO_MINIMO_SEGUNDOS."""

    def __init__(self, caminho: Path) -> None:
        self._caminho = caminho
        self._ultimo: float | None = None

    def bater(self, epoch: float) -> bool:
        """Grava se já passou o intervalo. Erro de disco nunca derruba o bot (devolve False)."""
        if self._ultimo is not None and epoch - self._ultimo < INTERVALO_MINIMO_SEGUNDOS:
            return False
        try:
            gravar_batimento(self._caminho, epoch)
        except OSError:
            return False
        self._ultimo = epoch
        return True
