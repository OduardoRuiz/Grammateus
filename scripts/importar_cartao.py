"""Importa a fatura do cartão (xlsx) que está na pasta de entrada (PASTA_DADOS/entrada).

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.importar_cartao NomeDoArquivo.xlsx

Precisa de ANON__CARTAO_...=final do cartão no .env. Só lê arquivos da pasta de entrada
e nunca apaga o original: depois de conferir, apague você mesmo.
As mensagens mostram só contagens, nunca valores.
"""

import sys
from datetime import date

from grammateus.modulos.financeiro.servicos.importacao import (
    ArquivoJaImportado,
    ConflitoNaImportacao,
    RotuloDeOutroTipo,
)
from grammateus.modulos.financeiro.servicos.importacao_cartao import (
    CartaoNaoRegistrado,
    SubtotalNaoBate,
    importar_fatura,
)
from grammateus.modulos.financeiro.servicos.leitor_xlsx import XlsxInvalido
from grammateus.nucleo.anonimizador import AnonimizacaoErro
from grammateus.nucleo.config import Configuracao
from scripts.comum import executar

USO = "Uso: python -m scripts.importar_cartao NomeDoArquivo.xlsx  (o arquivo fica em PASTA_DADOS/entrada)"
ERROS_CONHECIDOS = (
    AnonimizacaoErro,
    XlsxInvalido,
    CartaoNaoRegistrado,
    SubtotalNaoBate,
    ArquivoJaImportado,
    ConflitoNaImportacao,
    RotuloDeOutroTipo,
)


def main(argumentos: list[str], config: Configuracao | None = None, hoje: date | None = None) -> int:
    """Importa a fatura do cartão. Devolve 0 se deu certo, 1 se não."""
    return executar(argumentos, config, hoje, importar_fatura, USO, ERROS_CONHECIDOS)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
