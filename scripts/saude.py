"""Diz se o bot está vivo (para o vigia do celular chamar pela caixa). Não mostra nenhum dado seu.

Uso (na caixa, pelo comando restrito do vigia):
    python -m scripts.saude
Imprime uma linha, por exemplo:  OK idade=42 agora=1797600000
  idade  = segundos desde o último batimento do bot
  agora  = a hora da própria caixa (o vigia compara com o relógio dele para achar dessincronia)
Código de saída: 0 = vivo (batimento com menos de 5 minutos), 1 = parado ou sem batimento, 2 = uso errado.
"""

import sys
import time
from collections.abc import Callable

from grammateus.canais.batimento import IDADE_MAXIMA_SEGUNDOS, caminho_do_batimento, ler_batimento
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao


def main(
    argumentos: list[str],
    config: Configuracao | None = None,
    epoch: Callable[[], float] = time.time,
) -> int:
    """Devolve 0 se o bot bateu há pouco, 1 se não, 2 se o uso está errado."""
    if argumentos:
        print("Uso: python -m scripts.saude")
        return 2
    try:
        config = config or carregar_configuracao()
    except ConfiguracaoInvalida as erro:
        print(f"ERRO configuracao: {erro}")
        return 1
    agora = int(epoch())
    batida = ler_batimento(caminho_do_batimento(config.pasta_dados))
    if batida is None:
        print(f"PARADO sem_batimento agora={agora}")
        return 1
    idade = agora - batida
    if idade > IDADE_MAXIMA_SEGUNDOS:
        print(f"PARADO idade={idade} agora={agora}")
        return 1
    print(f"OK idade={max(idade, 0)} agora={agora}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
