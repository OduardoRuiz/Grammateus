"""Cria o acesso ao painel (senha + app autenticador). Só roda no seu computador, nunca por tela.

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.configurar_acesso

O que acontece: você escolhe uma senha (12+ caracteres), o script mostra um SEGREDO de texto para
cadastrar no app autenticador (Google Authenticator, Aegis...: "inserir chave de configuração",
tipo "baseado em tempo"), e você digita o código de 6 números que o app mostrar. Só então o acesso
é criado. A senha não aparece na tela nem fica gravada (só o hash). Para trocar, use
`python -m scripts.redefinir_acesso`.
"""

import getpass
import sys
import time
from collections.abc import Callable

from grammateus.modulos.acesso import modelos as _modelos  # noqa: F401 - cria as tabelas
from grammateus.modulos.acesso.servicos import login, qr_terminal, senha_e_totp
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.nucleo.migracoes import migrar


def main(
    argumentos: list[str],
    config: Configuracao | None = None,
    pedir_senha: Callable[[str], str] = getpass.getpass,
    pedir_texto: Callable[[str], str] = input,
    epoch: Callable[[], float] = time.time,
) -> int:
    """Devolve 0 se criou o acesso, 1 se não deu, 2 se o uso está errado."""
    if argumentos:
        print("Uso: python -m scripts.configurar_acesso (sem argumentos)")
        return 2
    sessao = None
    try:
        config = config or carregar_configuracao()
        motor = criar_motor(config.caminho_banco)
        migrar(motor, config.caminho_banco, config.agora_local())
        sessao = criar_fabrica_sessao(motor)()
        if login.configurado(sessao):
            raise login.AcessoJaConfigurado("O acesso já está configurado. Para trocar, use scripts.redefinir_acesso.")
        senha = pedir_senha(f"Escolha uma senha ({senha_e_totp.MIN_SENHA}+ caracteres): ")
        senha_e_totp.conferir_senha_nova(senha)
        if pedir_senha("Repita a senha: ") != senha:
            print("Não criei nada: as duas senhas são diferentes.")
            return 1
        segredo = senha_e_totp.gerar_segredo_totp()
        uri = senha_e_totp.uri_otpauth(segredo)
        print("\nNo app autenticador, escaneie o QR code abaixo (ele só aparece nesta tela):\n")
        if not qr_terminal.imprimir_qr(uri):
            print("(Não consegui desenhar o QR code; use a chave abaixo.)")
        print("Se o app não ler o QR, adicione uma conta com esta chave (tipo: baseado em tempo):")
        print(f"    {segredo}")
        print("(ou cole este endereço, se o app aceitar:)")
        print(f"    {uri}\n")
        codigo = pedir_texto("Digite o código de 6 números que o app mostrar: ").strip()
        login.configurar(sessao, senha, segredo, codigo, config.agora_local(), epoch())
        sessao.commit()
        print("Acesso criado. Agora o painel pede senha e código para entrar.")
        return 0
    except (ErroDeNegocio, senha_e_totp.SenhaFraca, ConfiguracaoInvalida) as erro:
        print(f"Não criei nada: {erro}")
        return 1
    except (EOFError, KeyboardInterrupt):
        print("\nNão criei nada: cancelado.")
        return 1
    except Exception as erro:  # noqa: BLE001 - sem detalhes na tela (privacidade)
        print(f"Não criei nada: erro inesperado ({type(erro).__name__}). Detalhes omitidos.")
        return 1
    finally:
        if sessao is not None:
            sessao.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
