"""Sobe o painel (só leitura) em http://127.0.0.1:PORTA.

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.painel --demo     # com os dados inventados
    .\\.venv\\Scripts\\python -m scripts.painel            # com o banco real
    .\\.venv\\Scripts\\python -m scripts.painel --porta 8010

O chat só aparece se MISTRAL_CHAVE_API estiver no .env (e, fora da demonstração, se houver
valores ANON__ para anonimizar as perguntas). As conversas de teste usam sempre dados falsos.

Escuta SÓ em 127.0.0.1: para abrir pelo celular use o `tailscale serve` (e ponha o nome
do aparelho em PAINEL_HOSTS no .env). Nunca túnel público nem porta aberta no roteador.
"""

import sys
from decimal import Decimal

import uvicorn
from fastapi import FastAPI

from grammateus.modulos.contratos.ferramentas import registrar_ferramentas as registrar_contratos
from grammateus.modulos.financeiro.ferramentas import registrar_ferramentas
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.migracoes import migrar
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao
from grammateus.nucleo.chat import Chat
from grammateus.nucleo.ferramentas import RegistroFerramentas
from grammateus.nucleo.embeddings import ClienteEmbeddings, EmbeddingsMistral
from grammateus.nucleo.llm import ClienteLLM, ClienteMistral, LLMNaoConfigurado
from grammateus.painel.app import criar_app

ENDERECO = "127.0.0.1"  # fixo de propósito: não existe opção para escutar na rede da casa
PORTA_PADRAO = 8000
LIMITE_DA_DEMO = Decimal("7000")  # só para o mentor aparecer na demonstração
ANON_DA_DEMO = {"CPF_DEMO": "111.444.777-35"}  # CPF inventado: a demonstração também anonimiza o que se digita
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


def _llm_da_configuracao(config: Configuracao, llm: ClienteLLM | None = None) -> ClienteLLM | None:
    """O cliente da IA (o dado, para os testes, ou o da Mistral), ou None se falta a chave."""
    if llm is not None:
        return llm
    try:
        return ClienteMistral.da_configuracao(config)
    except LLMNaoConfigurado:
        return None


def montar_chat(config: Configuracao, demo: bool, llm: ClienteLLM | None = None) -> tuple[Chat | None, str | None]:
    """Cria o chat, ou explica em uma frase por que ele não está disponível."""
    llm = _llm_da_configuracao(config, llm)
    if llm is None:
        return None, "Chat desligado: falta definir MISTRAL_CHAVE_API no .env."
    anonimizador = Anonimizador(config.anon) if config.anon else None
    if anonimizador is None and not demo:
        return None, "Chat desligado: defina os valores ANON__ no .env para anonimizar as perguntas."
    registro = RegistroFerramentas()
    registrar_ferramentas(registro)
    registrar_contratos(registro)
    return Chat(llm, registro, anonimizador), None


def _embeddings(config: Configuracao) -> ClienteEmbeddings | None:
    """Embeddings da Mistral (busca nos contratos), se houver chave."""
    if config.mistral_chave_api is None or not config.mistral_chave_api.get_secret_value().strip():
        return None
    return EmbeddingsMistral(config.mistral_chave_api, config.mistral_modelo_embeddings, config.mistral_url_base)


def preparar(
    argumentos: list[str],
    config: Configuracao | None = None,
    llm: ClienteLLM | None = None,
    embeddings: ClienteEmbeddings | None = None,
) -> tuple[FastAPI, int]:
    """Monta o painel sem subir o servidor. Devolve (aplicação, porta). 'llm' e 'embeddings' são para os testes."""
    demo, porta = _ler_argumentos(argumentos)
    config = config or carregar_configuracao()
    caminho = config.pasta_dados / "demo" / "banco_demo.sqlite" if demo else config.caminho_banco
    if not caminho.is_file():
        dica = " Crie com: python -m scripts.popular_demo" if demo else " Importe um extrato primeiro."
        raise BancoNaoEncontrado("Banco não encontrado." + dica)
    if demo and config.limite_mensal is None:
        config = config.model_copy(update={"limite_mensal": LIMITE_DA_DEMO})
    chat, aviso = montar_chat(config, demo, llm)
    if aviso:
        print(aviso)
    motor = criar_motor(caminho)
    migrar(motor, caminho, config.agora_local())  # versão do esquema; cria o que falta; cópia antes de mudar tabela
    app = criar_app(
        config,
        criar_fabrica_sessao(motor),
        chat=chat,
        embeddings=embeddings or _embeddings(config),
        hoje=config.hoje_local,
        anonimizador=Anonimizador(config.anon) if config.anon else (Anonimizador(ANON_DA_DEMO) if demo else None),
        llm=_llm_da_configuracao(config, llm),
        exigir_acesso=not demo,  # demonstração (dados falsos, só local) abre sem login; o banco real nunca
    )
    return app, porta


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
