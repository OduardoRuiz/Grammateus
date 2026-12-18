"""Importa um contrato (PDF, Markdown ou texto) que está em PASTA_DADOS/entrada.

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.importar_contrato ARQUIVO APELIDO TIPO
    ex.: python -m scripts.importar_contrato plano.pdf plano_saude "plano de saúde"

O texto é anonimizado ANTES de ir para a IA (ficha e embeddings) e para o banco. A ficha
nasce NÃO revisada: confira com `python -m scripts.revisar_contrato APELIDO`. O sistema
nunca apaga o original: depois de revisar, apague você (inclusive lixeira, Downloads e nuvem).
As mensagens mostram só contagens, nunca trechos do contrato.
"""

import sys
from datetime import date

from grammateus.modulos.contratos import modelos as _modelos  # noqa: F401 - cria as tabelas
from grammateus.modulos.contratos.servicos.ingestao import importar_contrato
from grammateus.nucleo.anonimizador import AnonimizacaoErro, Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao
from grammateus.nucleo.embeddings import ClienteEmbeddings, EmbeddingsMistral
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.nucleo.migracoes import migrar
from grammateus.nucleo.llm import ClienteLLM, ClienteMistral, LLMIndisponivel, LLMNaoConfigurado, LLMRespostaInvalida
from scripts.comum import ArquivoDeEntradaInvalido, resolver_arquivo

USO = 'Uso: python -m scripts.importar_contrato ARQUIVO APELIDO "TIPO"'


def main(
    argumentos: list[str],
    config: Configuracao | None = None,
    hoje: date | None = None,
    llm: ClienteLLM | None = None,
    embedder: ClienteEmbeddings | None = None,
) -> int:
    """Devolve 0 se deu certo, 1 se não deu, 2 se o uso está errado. 'llm' e 'embedder' são para os testes."""
    if len(argumentos) != 3:
        print(USO)
        return 2
    nome, apelido, tipo = argumentos
    sessao = None
    try:
        config = config or carregar_configuracao()
        if not config.anon:
            raise ConfiguracaoInvalida("defina os valores ANON__ no .env antes de importar contratos.")
        if llm is None:
            llm = ClienteMistral.da_configuracao(config)
            embedder = EmbeddingsMistral(
                config.mistral_chave_api, config.mistral_modelo_embeddings, config.mistral_url_base  # type: ignore[arg-type]
            )
        caminho = resolver_arquivo(config.pasta_entrada, nome)
        motor = criar_motor(config.caminho_banco)
        migrar(motor, config.caminho_banco, config.agora_local())
        sessao = criar_fabrica_sessao(motor)()
        resultado = importar_contrato(
            sessao, Anonimizador(config.anon), llm, embedder, caminho.read_bytes(), caminho.suffix, apelido, tipo, hoje or config.hoje_local()
        )
        sessao.commit()
    except (ErroDeNegocio, ArquivoDeEntradaInvalido, ConfiguracaoInvalida, LLMNaoConfigurado, LLMIndisponivel, LLMRespostaInvalida) as erro:
        print(f"Não importei nada: {erro}")
        return 1
    except AnonimizacaoErro:
        print("Não importei nada: a anonimização falhou (falha fechada). Nada foi gravado.")
        return 1
    except Exception as erro:  # noqa: BLE001 - qualquer outro erro: sem detalhes (privacidade)
        print(f"Não importei nada: erro inesperado ({type(erro).__name__}). Detalhes omitidos.")
        return 1
    finally:
        if sessao is not None:
            sessao.close()  # sem commit, fechar a sessão desfaz tudo
    print(f"Importado '{resultado.apelido}': {resultado.trechos} trechos, embeddings: {'sim' if resultado.com_embeddings else 'não'}.")
    print(f"A ficha NÃO está revisada. Confira: python -m scripts.revisar_contrato {resultado.apelido}")
    print("Depois de revisar, apague o original (o sistema não apaga).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
