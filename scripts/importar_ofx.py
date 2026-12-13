"""Importa um extrato OFX que está na pasta de entrada (PASTA_DADOS/entrada).

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.importar_ofx NomeDoArquivo.ofx

Só lê arquivos da pasta de entrada e nunca apaga o original: depois de conferir,
apague você mesmo. As mensagens mostram só contagens, nunca valores.
"""

import sys
from datetime import date

from grammateus.modulos.financeiro.servicos.importacao import (
    ArquivoJaImportado,
    ConflitoNaImportacao,
    ContaNaoRegistrada,
    RotuloDeOutroTipo,
    importar_ofx,
)
from grammateus.modulos.financeiro.servicos.leitor_ofx import OfxInvalido
from grammateus.nucleo.anonimizador import AnonimizacaoErro
from grammateus.nucleo.config import Configuracao
from scripts.comum import ArquivoDeEntradaInvalido, executar, resolver_arquivo

__all__ = ["ArquivoDeEntradaInvalido", "main", "resolver_arquivo"]

USO = "Uso: python -m scripts.importar_ofx NomeDoArquivo.ofx  (o arquivo fica em PASTA_DADOS/entrada)"
ERROS_CONHECIDOS = (
    AnonimizacaoErro,
    OfxInvalido,
    ContaNaoRegistrada,
    ArquivoJaImportado,
    ConflitoNaImportacao,
    RotuloDeOutroTipo,
)


def main(argumentos: list[str], config: Configuracao | None = None, hoje: date | None = None) -> int:
    """Importa o extrato OFX. Devolve 0 se deu certo, 1 se não."""
    return executar(argumentos, config, hoje, importar_ofx, USO, ERROS_CONHECIDOS)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
