"""Telegram como atalho para perguntas de BAIXO RISCO.

O Telegram não tem criptografia ponta a ponta, então aqui só saem respostas AGREGADAS
(totais e comparações, nunca listas de lançamentos nem nomes). Isso é garantido pelo
registro de ferramentas (só as agregadas existem para este canal), não só pelo prompt.
Só responde ao seu user id, em conversa privada; qualquer outra pessoa é ignorada em silêncio.
Nada de conteúdo vai para log, e o token nunca aparece em mensagens de erro.
"""

import logging
import time
import unicodedata
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from sqlalchemy.orm import sessionmaker

from grammateus.canais.batimento import Batedor, caminho_do_batimento
from grammateus.modulos.avisos import modelos as _modelos_avisos  # noqa: F401 - registra a tabela
from grammateus.modulos.avisos.servicos import avisos
from grammateus.modulos.contratos.ferramentas import FERRAMENTAS as FERRAMENTAS_CONTRATOS
from grammateus.modulos.financeiro.ferramentas import FERRAMENTAS
from grammateus.modulos.financeiro.servicos.orcamento import limite_em_uso
from grammateus.modulos.lembretes.ferramentas import registrar_ferramentas as registrar_lembretes
from grammateus.modulos.lembretes.servicos import agenda, comandos
from grammateus.modulos.tarefas.servicos import tarefas
from grammateus.nucleo.anonimizador import AnonimizacaoErro, Anonimizador
from grammateus.nucleo.chat import AcaoPendente, Chat, Turno
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import RegistroFerramentas
from grammateus.nucleo.llm import ClienteLLM, LLMIndisponivel, LLMRespostaInvalida

registro_de_log = logging.getLogger(__name__)

FERRAMENTAS_AGREGADAS = frozenset(
    {"total_do_mes", "quanto_posso_gastar", "gastos_por_categoria", "comparar_com_meses_anteriores", "projecao_de_gastos", "padrao_de_gastos",
     "boletos_a_vencer"}
)
FERRAMENTAS_DE_CONTRATO = frozenset({"listar_contratos", "carencia_cumprida", "custo_cancelamento"})  # só datas e valores
AVISO_DO_CANAL = (
    "Você está falando pelo Telegram, que NÃO é criptografado de ponta a ponta. Responda curto, só com "
    "totais e comparações. Se pedirem lista de gastos, nomes ou detalhes, diga que isso só está no painel. "
    "Sobre contratos, só há carência e custo de cancelamento (nada do texto das cláusulas: isso só no painel). "
    "Para lembretes use as ferramentas de lembrete: nunca invente o horário (se faltar, pergunte), use "
    "'em_minutos' para 'daqui a X horas' e diga que o dono precisa responder 'sim' para confirmar."
)
PEDIDO_DE_SIM = " Responda 'sim' para confirmar ou 'não'."
SIM = frozenset({"sim", "s", "confirmo", "confirmar", "pode", "ok", "isso"})
NAO = frozenset({"nao", "n", "cancela", "cancelar", "desisti"})
MAX_RESPOSTA = 800
TEMPO_DE_ESPERA = 25  # segundos de long polling
PAUSA_APOS_ERRO = 5.0
MAX_HISTORICO = 6
AJUDA = (
    "Oi! Pergunte coisas como: 'quanto gastei em dezembro?', 'quanto ainda posso gastar?' ou "
    "'gastei mais que o normal?'. Detalhes de lançamentos só no painel.\n\n" + comandos.USO
)


class _Remetente(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int


class _Conversa(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: int
    type: str = ""


class _Mensagem(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    chat: _Conversa
    from_: _Remetente | None = Field(default=None, alias="from")  # 'from' é palavra reservada do Python
    text: str | None = None


class Atualizacao(BaseModel):
    """Uma novidade vinda do Telegram (só o que usamos)."""

    model_config = ConfigDict(extra="ignore")
    update_id: int
    message: _Mensagem | None = None


class ErroTelegram(Exception):
    """Falha ao falar com o Telegram (mensagem sem token nem conteúdo)."""


class ClienteTelegram:
    """Fala com a API de bots do Telegram por HTTPS."""

    def __init__(self, token: SecretStr, cliente_http: httpx.Client | None = None) -> None:
        self._token = token
        self._http = cliente_http or httpx.Client(timeout=TEMPO_DE_ESPERA + 10)

    def _chamar(self, metodo: str, corpo: dict[str, Any]) -> Any:
        url = f"https://api.telegram.org/bot{self._token.get_secret_value()}/{metodo}"
        try:
            resposta = self._http.post(url, json=corpo)
            dados = resposta.json()
        except (httpx.HTTPError, ValueError) as erro:
            raise ErroTelegram(f"Falha ao falar com o Telegram ({type(erro).__name__}).") from None
        if resposta.status_code != 200 or not isinstance(dados, dict) or dados.get("ok") is not True:
            raise ErroTelegram(f"O Telegram recusou o pedido (código {resposta.status_code}).")
        return dados.get("result")

    def novidades(self, deslocamento: int) -> list[Atualizacao]:
        """Mensagens novas a partir de 'deslocamento' (long polling)."""
        bruto = self._chamar(
            "getUpdates", {"offset": deslocamento, "timeout": TEMPO_DE_ESPERA, "allowed_updates": ["message"]}
        )
        if not isinstance(bruto, list):
            raise ErroTelegram("Resposta inesperada do Telegram.")
        itens: list[Atualizacao] = []
        for item in bruto:
            try:
                itens.append(Atualizacao.model_validate(item))
            except ValidationError:
                continue  # formato que não usamos: ignora
        return itens

    def enviar(self, conversa: int, texto: str) -> None:
        """Manda uma mensagem de texto."""
        self._chamar("sendMessage", {"chat_id": conversa, "text": texto})


def registro_agregado() -> RegistroFerramentas:
    """Registro SÓ com as ferramentas agregadas (nenhuma que liste lançamentos, nomes ou grave)."""
    registro = RegistroFerramentas()
    for ferramenta in FERRAMENTAS:
        if ferramenta.nome in FERRAMENTAS_AGREGADAS and not ferramenta.grava:
            registro.registrar(ferramenta)
    return registro


def registro_do_telegram() -> RegistroFerramentas:
    """Agregadas, carência e cancelamento de contratos (só números) e lembretes (gravar exige o 'sim' do dono)."""
    registro = registro_agregado()
    for ferramenta in FERRAMENTAS_CONTRATOS:
        if ferramenta.nome in FERRAMENTAS_DE_CONTRATO and not ferramenta.grava:
            registro.registrar(ferramenta)
    registrar_lembretes(registro)
    return registro


def _normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()
    return sem_acento.strip(" .!?,")


class BotTelegram:
    """Recebe perguntas do dono e responde com o Chat (ferramentas agregadas)."""

    def __init__(
        self,
        telegram: ClienteTelegram,
        llm: ClienteLLM,
        anonimizador: Anonimizador,
        usuario_permitido: int,
        fabrica: sessionmaker,
        config: Configuracao,
        hoje: Callable[[], date] | None = None,
        agora: Callable[[], datetime] | None = None,
    ) -> None:
        self._telegram = telegram
        self._usuario = usuario_permitido
        self._fabrica = fabrica
        self._config = config
        self._agora = agora or config.agora_local  # relógio da máquina, no fuso configurado
        self._hoje = hoje or (lambda: self._agora().date())
        self._anonimizador = anonimizador
        self._chat = Chat(llm, registro_do_telegram(), anonimizador, aviso_do_canal=AVISO_DO_CANAL)
        self._historico: list[Turno] = []
        self._pendente: AcaoPendente | None = None  # ação da IA esperando o 'sim' do dono
        self._batedor = Batedor(caminho_do_batimento(config.pasta_dados))  # sinal de vida para o vigia

    def _autorizada(self, mensagem: _Mensagem) -> bool:
        """Só o dono, em conversa privada (o id da conversa é o do próprio dono)."""
        return (
            mensagem.from_ is not None
            and mensagem.from_.id == self._usuario
            and mensagem.chat.id == self._usuario
            and mensagem.chat.type == "private"
        )

    def processar(self, atualizacao: Atualizacao) -> bool:
        """Trata uma mensagem. Devolve True se respondeu (False se ignorou)."""
        mensagem = atualizacao.message
        if mensagem is None or not self._autorizada(mensagem):
            return False  # silêncio: não revela que o bot existe para outras pessoas
        pergunta = (mensagem.text or "").strip()
        if not pergunta:
            self._telegram.enviar(self._usuario, "Só entendo texto.")
        else:
            resposta = self._resolver_pendente(pergunta)
            if resposta is None:
                resposta = self._lembretes(pergunta)
            if resposta is None:
                resposta = AJUDA if pergunta.startswith("/") else self._responder(pergunta)
            self._telegram.enviar(self._usuario, resposta)
        return True

    def _contexto(self, sessao: Any) -> Contexto:
        return Contexto(sessao=sessao, hoje=self._hoje(), config=self._config, agora=self._agora())

    def _resolver_pendente(self, texto: str) -> str | None:
        """Se há ação da IA esperando: 'sim' executa, 'não' cancela; qualquer outra coisa descarta o pedido."""
        pendente, self._pendente = self._pendente, None
        if pendente is None:
            return None
        resposta = _normalizar(texto)
        if resposta in SIM:
            with self._fabrica() as sessao:
                return self._chat.confirmar(pendente.token, self._contexto(sessao)).texto
        self._chat.cancelar(pendente.token)  # 'não' ou outro assunto: o pedido não vale mais
        return "Tudo bem, não executei nada." if resposta in NAO else None

    def _lembretes(self, texto: str) -> str | None:
        """Comandos de lembrete (sem IA). None se o texto não é desse assunto."""
        try:
            with self._fabrica() as sessao:
                return comandos.tratar(sessao, self._anonimizador, texto, self._agora())
        except AnonimizacaoErro:
            return "Essa mensagem foi bloqueada pela anonimização e não foi gravada."

    def avisar_devidos(self) -> int:
        """Manda os lembretes cujo horário chegou. Se o envio falhar, tenta de novo na próxima volta."""
        with self._fabrica() as sessao:
            return agenda.disparar_devidos(sessao, self._agora(), lambda msg: self._telegram.enviar(self._usuario, msg))

    def cobrar_tarefas(self) -> int:
        """Cobra as tarefas atrasadas (uma mensagem por dia, de dia, com no máximo 3 cobranças por tarefa)."""
        with self._fabrica() as sessao:
            return tarefas.cobrar_atrasadas(sessao, self._agora(), lambda msg: self._telegram.enviar(self._usuario, msg))

    def avisar_proativos(self) -> int:
        """Avisos por conta própria (limite do mês, resumo da semana, contratos, extrato velho). Fora do silêncio."""
        with self._fabrica() as sessao:
            limite = limite_em_uso(sessao, self._config.limite_mensal_centavos)
            return avisos.enviar_avisos(
                sessao, self._config.avisos, limite, self._agora(), lambda msg: self._telegram.enviar(self._usuario, msg)
            )

    def _responder(self, pergunta: str) -> str:
        try:
            with self._fabrica() as sessao:
                resposta = self._chat.responder(pergunta, self._historico, self._contexto(sessao))
        except (LLMIndisponivel, LLMRespostaInvalida):
            return "Não consegui responder agora. Tente de novo em instantes."
        except AnonimizacaoErro:
            return "Essa mensagem foi bloqueada pela anonimização e não foi enviada."
        texto = resposta.texto.replace("**", "")[:MAX_RESPOSTA]  # o Telegram (texto simples) não renderiza negrito
        if resposta.pendente is not None:
            self._pendente = resposta.pendente
            texto = f"{texto[: MAX_RESPOSTA - len(PEDIDO_DE_SIM)]}{PEDIDO_DE_SIM}"  # o pedido de 'sim' nunca é cortado
        self._historico = [*self._historico, Turno("usuario", pergunta), Turno("assistente", texto)][-MAX_HISTORICO:]
        return texto

    def rodar(
        self, continuar: Callable[[], bool] = lambda: True, dormir: Callable[[float], None] = time.sleep
    ) -> None:
        """Laço principal: busca novidades e responde. Em erro de rede, espera e tenta de novo."""
        deslocamento = 0
        while continuar():
            self._batedor.bater(time.time())
            try:
                for item in self._telegram.novidades(deslocamento):
                    deslocamento = max(deslocamento, item.update_id + 1)
                    self.processar(item)
            except ErroTelegram as erro:
                registro_de_log.warning("telegram: %s", erro)
                dormir(PAUSA_APOS_ERRO)
            except Exception as erro:  # noqa: BLE001 - uma mensagem ruim não derruba o bot; sem conteúdo no log
                registro_de_log.warning("telegram: erro ao tratar mensagem (%s)", type(erro).__name__)
            for avisar in (self.avisar_devidos, self.cobrar_tarefas, self.avisar_proativos):
                try:
                    avisar()
                except ErroTelegram as erro:
                    registro_de_log.warning("telegram: aviso adiado (%s)", erro)
                except Exception as erro:  # noqa: BLE001 - sem conteúdo no log
                    registro_de_log.warning("telegram: erro nos avisos (%s)", type(erro).__name__)
