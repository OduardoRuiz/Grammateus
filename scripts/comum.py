"""Parte comum dos comandos de importação (OFX e fatura do cartão).

Só lê arquivos da pasta de entrada e nunca apaga o original. As mensagens mostram
só contagens, nunca valores.
"""

from collections.abc import Callable
from datetime import date
from pathlib import Path

from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.servicos.importacao import ResultadoImportacao
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.migracoes import migrar
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao

Importador = Callable[[Session, Anonimizador, bytes, date], ResultadoImportacao]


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


def executar(
    argumentos: list[str],
    config: Configuracao | None,
    hoje: date | None,
    importar: Importador,
    uso: str,
    erros_conhecidos: tuple[type[Exception], ...],
) -> int:
    """Importa o arquivo e imprime um resumo. Devolve 0 se deu certo, 1 se não, 2 se uso errado."""
    if len(argumentos) != 1:
        print(uso)
        return 2
    sessao = None
    try:
        config = config or carregar_configuracao()
        caminho = resolver_arquivo(config.pasta_entrada, argumentos[0])
        anonimizador = Anonimizador(config.anon)
        motor = criar_motor(config.caminho_banco)
        migrar(motor, config.caminho_banco, config.agora_local())
        sessao = criar_fabrica_sessao(motor)()
        resultado = importar(sessao, anonimizador, caminho.read_bytes(), hoje or config.hoje_local())
        sessao.commit()
    except (*erros_conhecidos, ArquivoDeEntradaInvalido, ConfiguracaoInvalida) as erro:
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
