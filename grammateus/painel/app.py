"""Painel: entrega os números do módulo financeiro em JSON, serve a página e o chat.

Os números vêm das mesmas ferramentas da IA (assim o painel e o chat mostram sempre o
mesmo), num registro SÓ DE LEITURA. Só há duas rotas que gravam, ambas por ação explícita
do dono: trocar a categoria de um nome (exige `confirmado: true`) e confirmar um pedido do
chat (token de uso único). Escuta só em 127.0.0.1 (quem abre para o celular é o
`tailscale serve`) e só aceita os nomes de host permitidos.
"""

from collections.abc import Callable, Iterator
import time
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import sessionmaker
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from grammateus.modulos.financeiro.ferramentas import FERRAMENTAS
from grammateus.modulos.financeiro.servicos import categorias
from grammateus.modulos.financeiro.servicos.consultas import meses_com_dados, periodo_do_mes
from grammateus.modulos.financeiro.servicos.orcamento import LimiteNaoDefinido, limite_em_uso
from grammateus.nucleo.anonimizador import AnonimizacaoErro, Anonimizador
from grammateus.painel.acesso import instalar_acesso
from grammateus.modulos.avisos.servicos.avisos import ultima_importacao
from grammateus.painel.ajustes import instalar_ajustes
from grammateus.painel.categorias import instalar_categorias
from grammateus.painel.contas import instalar_contas
from grammateus.painel.metas import instalar_metas
from grammateus.painel.mentor import instalar_mentor
from grammateus.painel.projecao import instalar_projecao
from grammateus.painel.contratos import instalar_contratos
from grammateus.painel.tarefas import instalar_tarefas
from grammateus.painel.upload import instalar_upload
from grammateus.nucleo.chat import MAX_TEXTO, Chat, RespostaChat, Turno
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.nucleo.ferramentas import RegistroFerramentas
from grammateus.nucleo.llm import ClienteLLM, LLMIndisponivel, LLMRespostaInvalida

PASTA_ESTATICOS = Path(__file__).parent / "estaticos"
HOSTS_LOCAIS = ("localhost", "127.0.0.1")
ITENS_NAS_LISTAS = 8
CABECALHOS_DE_SEGURANCA = {
    # nada de fora da própria página: sem CDN, sem fonte externa, sem script embutido
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",  # dado financeiro não fica guardado no navegador
}
MesConsulta = Annotated[
    str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Mês no formato AAAA-MM")
]


class TurnoEntrada(BaseModel):
    """Uma mensagem anterior da conversa, como o navegador a guarda."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    papel: Literal["usuario", "assistente"]
    texto: str = Field(max_length=MAX_TEXTO)


class PerguntaEntrada(BaseModel):
    """O que o chat recebe: a pergunta e as últimas mensagens (só texto)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pergunta: str = Field(min_length=1, max_length=MAX_TEXTO)
    historico: list[TurnoEntrada] = Field(default_factory=list, max_length=20)


class TokenEntrada(BaseModel):
    """Identifica o pedido de confirmação que o chat criou."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    token: str = Field(min_length=10, max_length=64)


class ReclassificarEntrada(BaseModel):
    """Troca de categoria feita pelo dono no botão. Sem `confirmado: true` não grava."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    nome: str = Field(min_length=1, max_length=120)
    categoria: str = Field(min_length=1, max_length=60)
    confirmado: Literal[True]


def _registro_so_leitura() -> RegistroFerramentas:
    """Um registro com as ferramentas que apenas leem (a que grava nem existe aqui)."""
    registro = RegistroFerramentas()
    for ferramenta in FERRAMENTAS:
        if not ferramenta.grava:
            registro.registrar(ferramenta)
    return registro


class ChatIndisponivel(Exception):
    """O painel foi montado sem chat."""


def _mes_de(dia: date) -> str:
    return f"{dia.year:04d}-{dia.month:02d}"


def _faixa_do_mes(mes: str) -> dict[str, str]:
    periodo = periodo_do_mes(int(mes[:4]), int(mes[5:]))
    return {"inicio": periodo.inicio.isoformat(), "fim": periodo.fim.isoformat()}


def _mentor(registro: RegistroFerramentas, contexto: Contexto) -> dict[str, Any]:
    """O 'quanto posso gastar', ou o motivo de não estar disponível."""
    try:
        return {"disponivel": True, **registro.executar("quanto_posso_gastar", {}, contexto)}
    except LimiteNaoDefinido:
        return {"disponivel": False, "motivo": "Defina o limite do mês em Ajustes para ver o mentor."}


def _situacao_do_extrato(contexto: Contexto) -> dict[str, Any]:
    """Quando foi a última importação e se já passou do prazo (o 'quanto posso gastar' fica errado sem ela)."""
    ultima = ultima_importacao(contexto.sessao)
    dias = (contexto.hoje - ultima).days if ultima is not None else None
    return {
        "ultima_importacao": ultima.isoformat() if ultima is not None else None,
        "dias": dias,
        "desatualizado": dias is not None and dias > contexto.config.aviso_extrato_dias,
        "limite_dias": contexto.config.aviso_extrato_dias,
    }


def _visao_do_mes(registro: RegistroFerramentas, contexto: Contexto, mes: str) -> dict[str, Any]:
    """Tudo o que a tela mostra de um mês. O mentor e os fixos só existem para o mês de hoje."""
    faixa = _faixa_do_mes(mes)
    mes_atual = mes == _mes_de(contexto.hoje)
    executar = registro.executar
    return {
        "hoje": contexto.hoje.isoformat(),
        "mes": mes,
        "e_mes_atual": mes_atual,
        "resumo": executar("total_do_mes", {"mes": mes}, contexto),
        "categorias": executar("gastos_por_categoria", faixa, contexto),
        "comparacao": executar("comparar_com_meses_anteriores", {"mes": mes}, contexto),
        "maiores_gastos": executar("maiores_gastos", {**faixa, "limite": ITENS_NAS_LISTAS}, contexto),
        "com_quem": executar("com_quem_mais_gastei", {**faixa, "limite": ITENS_NAS_LISTAS}, contexto),
        "por_dia": executar("gastos_por_dia", faixa, contexto),
        "limite_centavos": limite_em_uso(contexto.sessao, contexto.config.limite_mensal_centavos),
        "extrato": _situacao_do_extrato(contexto),
        "mentor": _mentor(registro, contexto) if mes_atual else None,
        "fixos": executar("gastos_fixos", {}, contexto) if mes_atual else None,
    }


def criar_app(
    config: Configuracao,
    fabrica: sessionmaker,
    hoje: Callable[[], date] = date.today,
    hosts_extras: list[str] | None = None,
    chat: Chat | None = None,
    embeddings: Any = None,
    exigir_acesso: bool = False,
    agora: Callable[[], datetime] | None = None,
    epoch: Callable[[], float] = time.time,
    anonimizador: Anonimizador | None = None,
    llm: ClienteLLM | None = None,
    relogio_do_upload: Callable[[], float] = time.monotonic,
) -> FastAPI:
    """Monta o painel. 'hoje' é injetado (os testes fixam a data). Sem 'chat', a aba fica indisponível.

    'exigir_acesso' liga o login (senha + 2FA); o script do painel liga sempre, menos na demonstração.
    """
    app = FastAPI(title="Grammateus", docs_url=None, redoc_url=None, openapi_url=None)
    registro = _registro_so_leitura()
    permitidos = [*HOSTS_LOCAIS, *config.hosts_do_painel, *(hosts_extras or [])]
    instalar_acesso(
        app, fabrica, permitidos, PASTA_ESTATICOS, agora or config.agora_local, epoch, exigir_acesso,
        passkey_origem=config.passkey_origem,
    )  # fmt: skip
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=permitidos)

    @app.middleware("http")
    async def cabecalhos(requisicao: Request, proximo: Callable) -> Any:
        resposta = await proximo(requisicao)
        resposta.headers.update(CABECALHOS_DE_SEGURANCA)
        return resposta

    @app.exception_handler(RequestValidationError)
    async def parametro_invalido(_: Request, erro: RequestValidationError) -> JSONResponse:
        """Diz QUAL parâmetro está errado, sem repetir o valor recebido."""
        campos = sorted({str(e["loc"][-1]) for e in erro.errors()})
        return JSONResponse({"erro": "parâmetro inválido", "campos": campos}, status_code=422)

    def contexto_da_requisicao() -> Iterator[Contexto]:
        with fabrica() as sessao:
            yield Contexto(sessao=sessao, hoje=hoje(), config=config, embeddings=embeddings)

    Ctx = Annotated[Contexto, Depends(contexto_da_requisicao)]

    @app.get("/api/mes")
    def api_mes(contexto: Ctx, mes: MesConsulta = None) -> dict[str, Any]:
        """A visão completa de um mês (o de hoje, se 'mes' não vier)."""
        return _visao_do_mes(registro, contexto, mes or _mes_de(contexto.hoje))

    @app.get("/api/historico")
    def api_historico(contexto: Ctx) -> dict[str, Any]:
        """Quanto saiu e entrou em cada mês que tem dados (mais o mês de hoje)."""
        meses = sorted({*meses_com_dados(contexto.sessao), _mes_de(contexto.hoje)})
        itens = []
        for mes in meses:
            resumo = registro.executar("total_do_mes", {"mes": mes}, contexto)
            itens.append({"mes": mes, "saiu_total": resumo["saiu_total"], "entradas": resumo["entradas"]})
        return {"hoje": contexto.hoje.isoformat(), "meses": itens}

    @app.get("/api/categorias")
    def api_categorias() -> dict[str, Any]:
        """A lista fechada de categorias (para o botão de trocar)."""
        return {"categorias": list(categorias.CATEGORIAS)}

    @app.post("/api/reclassificar")
    def api_reclassificar(entrada: ReclassificarEntrada, contexto: Ctx) -> Any:
        """O dono trocou a categoria de um nome. Chama o serviço direto e dá o commit."""
        try:
            alterados = categorias.reclassificar(contexto.sessao, entrada.nome, entrada.categoria)
            contexto.sessao.commit()
        except ErroDeNegocio as erro:
            contexto.sessao.rollback()
            return JSONResponse({"erro": str(erro)}, status_code=404 if "Nenhum" in str(erro) else 422)
        sugestao = categorias.sugerir_regra(contexto.sessao, alterados, entrada.categoria)
        return {
            "nomes_alterados": alterados,
            "categoria": entrada.categoria,
            "sugestao_de_regra": None
            if sugestao is None
            else {
                "palavra": sugestao.palavra,
                "categoria": sugestao.categoria,
                "nomes_afetados": list(sugestao.nomes_afetados),
                "total_afetados": sugestao.total_afetados,
            },
        }

    def _resposta_do_chat(resposta: RespostaChat) -> dict[str, Any]:
        pendente = resposta.pendente
        return {
            "texto": resposta.texto,
            "pendente": {"token": pendente.token, "resumo": pendente.resumo} if pendente else None,
        }

    def _chat_ou_erro() -> Chat:
        if chat is None:
            raise ChatIndisponivel
        return chat

    @app.exception_handler(ChatIndisponivel)
    async def sem_chat(_: Request, __: ChatIndisponivel) -> JSONResponse:
        return JSONResponse({"erro": "O chat não está configurado (falta a chave da API no .env)."}, status_code=503)

    @app.exception_handler(LLMIndisponivel)
    @app.exception_handler(LLMRespostaInvalida)
    async def llm_com_problema(_: Request, erro: Exception) -> JSONResponse:
        return JSONResponse({"erro": str(erro)}, status_code=502)  # mensagens já sem conteúdo

    @app.exception_handler(AnonimizacaoErro)
    async def bloqueada(_: Request, __: AnonimizacaoErro) -> JSONResponse:
        return JSONResponse({"erro": "A mensagem foi bloqueada pela anonimização e não foi enviada."}, status_code=422)

    @app.get("/api/chat/status")
    def api_chat_status() -> dict[str, bool]:
        return {"disponivel": chat is not None}

    @app.post("/api/chat")
    def api_chat(entrada: PerguntaEntrada, contexto: Ctx) -> dict[str, Any]:
        """Uma pergunta ao agente. O histórico traz só texto e é cortado no chat."""
        historico = [Turno(t.papel, t.texto) for t in entrada.historico]
        return _resposta_do_chat(_chat_ou_erro().responder(entrada.pergunta, historico, contexto))

    @app.post("/api/chat/confirmar")
    def api_chat_confirmar(entrada: TokenEntrada, contexto: Ctx) -> dict[str, Any]:
        """O dono clicou em confirmar num pedido do chat."""
        return _resposta_do_chat(_chat_ou_erro().confirmar(entrada.token, contexto))

    @app.post("/api/chat/cancelar")
    def api_chat_cancelar(entrada: TokenEntrada) -> dict[str, Any]:
        """O dono desistiu do pedido."""
        return _resposta_do_chat(_chat_ou_erro().cancelar(entrada.token))

    instalar_tarefas(app, fabrica, agora or config.agora_local, anonimizador)
    instalar_contratos(app, fabrica)
    instalar_ajustes(app, fabrica, config)
    instalar_categorias(app, fabrica, hoje)
    instalar_metas(app, fabrica, hoje)
    instalar_projecao(app, fabrica, hoje, anonimizador, config)
    instalar_mentor(app, fabrica, hoje, anonimizador)
    instalar_contas(app, fabrica, hoje, anonimizador, config)
    instalar_upload(app, fabrica, hoje, anonimizador, llm, embeddings, relogio_do_upload)

    @app.get("/", include_in_schema=False)
    def pagina() -> FileResponse:
        return FileResponse(PASTA_ESTATICOS / "index.html")

    app.mount("/estaticos", StaticFiles(directory=PASTA_ESTATICOS), name="estaticos")
    return app
