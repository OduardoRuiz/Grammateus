"""Sobe o atalho do Telegram (respostas só agregadas, só para o seu user id).

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.telegram

Também avisa os seus lembretes (/lembrar, /rotina...) no horário.
Precisa no .env: TELEGRAM_TOKEN, TELEGRAM_USUARIO (seu id numérico), MISTRAL_CHAVE_API e os
valores ANON__. O Telegram não tem criptografia ponta a ponta: por isso só saem totais e
comparações, nunca listas. Qualquer outra pessoa que escrever para o bot é ignorada.
"""

import sys

from grammateus.canais.telegram import BotTelegram, ClienteTelegram
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.modulos.lembretes import modelos as _modelos_lembretes  # noqa: F401 - registra a tabela
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.migracoes import migrar
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao
from grammateus.nucleo.llm import ClienteLLM, ClienteMistral, LLMNaoConfigurado


def preparar(config: Configuracao | None = None, llm: ClienteLLM | None = None) -> BotTelegram:
    """Monta o bot ou explica o que falta no .env."""
    config = config or carregar_configuracao()
    if config.telegram_token is None or config.telegram_usuario is None:
        raise ConfiguracaoInvalida("falta definir TELEGRAM_TOKEN e TELEGRAM_USUARIO no .env.")
    if not config.anon:
        raise ConfiguracaoInvalida("defina os valores ANON__ no .env para anonimizar as perguntas.")
    if not config.caminho_banco.is_file():
        raise ConfiguracaoInvalida("o banco não existe; importe um extrato primeiro.")
    llm = llm or ClienteMistral.da_configuracao(config)
    motor = criar_motor(config.caminho_banco)
    migrar(motor, config.caminho_banco, config.agora_local())  # cria o que falta e evolui o esquema com cópia de segurança
    return BotTelegram(
        ClienteTelegram(config.telegram_token),
        llm,
        Anonimizador(config.anon),
        config.telegram_usuario,
        criar_fabrica_sessao(motor),
        config,
    )


def main(argumentos: list[str]) -> int:
    """Devolve 0 ao encerrar, 1 se não deu, 2 se o uso está errado."""
    if argumentos:
        print("Uso: python -m scripts.telegram")
        return 2
    try:
        bot = preparar()
    except (ConfiguracaoInvalida, LLMNaoConfigurado) as erro:
        print(f"Não subi o bot: {erro}")
        return 1
    except Exception as erro:  # noqa: BLE001 - sem detalhes na tela (privacidade)
        print(f"Não subi o bot: erro inesperado ({type(erro).__name__}). Detalhes omitidos.")
        return 1
    print("Bot do Telegram no ar (Ctrl+C para parar).")
    try:
        bot.rodar()
    except KeyboardInterrupt:
        print("Bot encerrado.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
