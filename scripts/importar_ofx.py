"""Importa um extrato OFX que está na pasta de entrada (PASTA_DADOS/entrada).

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.importar_ofx NomeDoArquivo.ofx

Só lê arquivos da pasta de entrada e nunca apaga o original: depois de conferir,
apague você mesmo. As mensagens mostram só contagens, nunca valores.
"""

import sys
from datetime import date
from pathlib import Path

from grammateus.modulos.financeiro.servicos.importacao import (
    ArquivoJaImportado,
    ConflitoNaImportacao,
    ContaNaoRegistrada,
    importar_ofx,
)
from grammateus.modulos.financeiro.servicos.leitor_ofx import OfxInvalido
from grammateus.nucleo.anonimizador import Anonimizador, AnonimizacaoErro
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao

ERROS_CONHECIDOS = (
    AnonimizacaoErro,
    OfxInvalido,
    ContaNaoRegistrada,
    ArquivoJaImportado,
    ConflitoNaImportacao,
)


class ArquivoDeEntradaInvalido(Exception):
    """O nome pedido não é um arquivo da pasta de entrada."""


def resolver_arquivo(pasta_entrada: Path, nome: str) -> Path:
    """Aceita só o NOME de um arquivo que está dentro da pasta de entrada."""
    if not nome or Path(nome).name != nome:
        raise ArquivoDeEntradaInvalido("Informe só o nome do arquivo, sem pasta.")
    caminho = pasta_entrada / nome
    if not caminho.is_file():
        raise ArquivoDeEntradaInvalido("Arquivo não encontrado na pasta de entrada.")
    return caminho


def main(argumentos: list[str], config: Configuracao | None = None, hoje: date | None = None) -> int:
    """Importa o arquivo e imprime um resumo. Devolve 0 se deu certo, 1 se não."""
    if len(argumentos) != 1:
        print("Uso: python -m scripts.importar_ofx NomeDoArquivo.ofx  (o arquivo fica em PASTA_DADOS/entrada)")
        return 2
    sessao = None
    try:
        config = config or Configuracao()
        caminho = resolver_arquivo(config.pasta_entrada, argumentos[0])
        anonimizador = Anonimizador(config.anon)
        motor = criar_motor(config.caminho_banco)
        criar_tabelas(motor)
        sessao = criar_fabrica_sessao(motor)()
        resultado = importar_ofx(sessao, anonimizador, caminho.read_bytes(), hoje or date.today())
        sessao.commit()
    except (*ERROS_CONHECIDOS, ArquivoDeEntradaInvalido) as erro:
        print(f"Não importei nada: {erro}")
        return 1
    except Exception as erro:  # noqa: BLE001 - qualquer outro erro: sem detalhes (privacidade)
        print(f"Não importei nada: erro inesperado ({type(erro).__name__}). Detalhes omitidos.")
        return 1
    finally:
        if sessao is not None:
            sessao.close()  # sem commit, fechar a sessão desfaz tudo
    print(
        f"Importado na {resultado.conta}: {resultado.lidas} lidas, "
        f"{resultado.novas} novas, {resultado.duplicadas} já existiam."
    )
    print("Confira e, se estiver tudo certo, apague o original (o sistema não apaga).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
