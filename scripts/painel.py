"""Sobe o painel (só leitura) em http://127.0.0.1:PORTA.

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.painel --demo     # com os dados inventados
    .\\.venv\\Scripts\\python -m scripts.painel            # com o banco real
    .\\.venv\\Scripts\\python -m scripts.painel --porta 8010

Escuta SÓ em 127.0.0.1: para abrir pelo celular use o `tailscale serve` (e ponha o nome
do aparelho em PAINEL_HOSTS no .env). Nunca túnel público nem porta aberta no roteador.
"""

import sys
from decimal import Decimal

import uvicorn
from fastapi import FastAPI

from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao
from grammateus.painel.app import criar_app

ENDERECO = "127.0.0.1"  # fixo de propósito: não existe opção para escutar na rede da casa
PORTA_PADRAO = 8000
LIMITE_DA_DEMO = Decimal("7000")  # só para o mentor aparecer na demonstração
USO = "Uso: python -m scripts.painel [--demo] [--porta NUMERO]"


class ArgumentosInvalidos(Exception):
    """Os argumentos do comando não fazem sentido."""


class BancoNaoEncontrado(Exception):
    """O arquivo do banco não existe (o painel nunca cria banco)."""


def _ler_argumentos(argumentos: list[str]) -> tuple[bool, int]:
    """Devolve (demo, porta)."""
    demo, porta = False, PORTA_PADRAO
    restantes = list(argumentos)
    while restantes:
        atual = restantes.pop(0)
        if atual == "--demo":
            demo = True
        elif atual == "--porta" and restantes and restantes[0].isdigit() and 1024 <= int(restantes[0]) <= 65535:
            porta = int(restantes.pop(0))
        else:
            raise ArgumentosInvalidos(USO)
    return demo, porta


def preparar(argumentos: list[str], config: Configuracao | None = None) -> tuple[FastAPI, int]:
    """Monta o painel sem subir o servidor. Devolve (aplicação, porta)."""
    demo, porta = _ler_argumentos(argumentos)
    config = config or carregar_configuracao()
    caminho = config.pasta_dados / "demo" / "banco_demo.sqlite" if demo else config.caminho_banco
    if not caminho.is_file():
        dica = " Crie com: python -m scripts.popular_demo" if demo else " Importe um extrato primeiro."
        raise BancoNaoEncontrado("Banco não encontrado." + dica)
    if demo and config.limite_mensal is None:
        config = config.model_copy(update={"limite_mensal": LIMITE_DA_DEMO})
    return criar_app(config, criar_fabrica_sessao(criar_motor(caminho))), porta


def main(argumentos: list[str], config: Configuracao | None = None) -> int:
    """Sobe o painel. Devolve 0 ao encerrar, 1 se não deu, 2 se o uso está errado."""
    try:
        app, porta = preparar(argumentos, config)
    except ArgumentosInvalidos as erro:
        print(erro)
        return 2
    except (BancoNaoEncontrado, ConfiguracaoInvalida) as erro:
        print(f"Não subi o painel: {erro}")
        return 1
    except Exception as erro:  # noqa: BLE001 - sem detalhes na tela (privacidade)
        print(f"Não subi o painel: erro inesperado ({type(erro).__name__}). Detalhes omitidos.")
        return 1
    print(f"Painel em http://{ENDERECO}:{porta}  (Ctrl+C para parar)")
    uvicorn.run(app, host=ENDERECO, port=porta, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
