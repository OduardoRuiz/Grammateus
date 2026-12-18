"""Apaga o acesso ao painel (senha, 2FA e todas as sessões). Só roda no seu computador.

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.redefinir_acesso

Pede que você digite REDEFINIR para confirmar. Depois, rode `python -m scripts.configurar_acesso`
para criar um acesso novo. Enquanto não houver acesso, o painel não abre para ninguém.
"""

import sys
from collections.abc import Callable

from grammateus.modulos.acesso import modelos as _modelos  # noqa: F401 - cria as tabelas
from grammateus.modulos.acesso.servicos import login
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao
from grammateus.nucleo.migracoes import migrar

PALAVRA = "REDEFINIR"


def main(
    argumentos: list[str],
    config: Configuracao | None = None,
    pedir_texto: Callable[[str], str] = input,
) -> int:
    """Devolve 0 se apagou, 1 se não apagou, 2 se o uso está errado."""
    if argumentos:
        print("Uso: python -m scripts.redefinir_acesso (sem argumentos)")
        return 2
    sessao = None
    try:
        config = config or carregar_configuracao()
        motor = criar_motor(config.caminho_banco)
        migrar(motor, config.caminho_banco, config.agora_local())
        sessao = criar_fabrica_sessao(motor)()
        if not login.configurado(sessao):
            print("Não há acesso configurado; nada a apagar.")
            return 0
        if pedir_texto(f"Isto apaga a senha, o 2FA e todas as sessões. Digite {PALAVRA} para confirmar: ").strip() != PALAVRA:
            print("Não apaguei nada.")
            return 1
        login.redefinir(sessao)
        sessao.commit()
        print("Acesso apagado. Crie outro com: python -m scripts.configurar_acesso")
        return 0
    except ConfiguracaoInvalida as erro:
        print(f"Não apaguei nada: {erro}")
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nNão apaguei nada: cancelado.")
        return 1
    except Exception as erro:  # noqa: BLE001 - sem detalhes na tela (privacidade)
        print(f"Não apaguei nada: erro inesperado ({type(erro).__name__}). Detalhes omitidos.")
        return 1
    finally:
        if sessao is not None:
            sessao.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
