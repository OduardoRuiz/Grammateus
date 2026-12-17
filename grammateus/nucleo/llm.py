"""Interface única do LLM. Hoje a Mistral fica atrás dela; amanhã pode ser o Ollama.

O resto do sistema só conhece `ClienteLLM`, `RespostaLLM` e `ChamadaFerramenta`.
Nenhuma mensagem de erro aqui repete o que foi enviado ou recebido (privacidade).
"""

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError

from grammateus.nucleo.config import Configuracao

TEMPO_LIMITE_SEGUNDOS = 60.0
TEMPERATURA = 0.1  # baixa: queremos respostas estáveis, não criativas


class LLMIndisponivel(Exception):
    """Não foi possível falar com o LLM (rede, chave, limite, erro do servidor)."""


class LLMRespostaInvalida(Exception):
    """O LLM respondeu num formato que não dá para usar."""


class LLMNaoConfigurado(Exception):
    """Falta a chave da API no .env."""


@dataclass(frozen=True)
class ChamadaFerramenta:
    """Um pedido do LLM para rodar uma ferramenta. 'argumentos' é texto JSON ainda não validado."""

    id: str
    nome: str
    argumentos: str


@dataclass(frozen=True)
class RespostaLLM:
    """O que o LLM devolveu: texto, pedidos de ferramenta, ou os dois."""

    texto: str | None = None
    chamadas: list[ChamadaFerramenta] = field(default_factory=list)


class ClienteLLM(Protocol):
    """Qualquer LLM que converse no formato de mensagens e ferramentas estilo OpenAI."""

    def conversar(self, mensagens: list[dict[str, Any]], ferramentas: list[dict[str, Any]]) -> RespostaLLM:
        """Manda a conversa e as ferramentas disponíveis e devolve a resposta."""
        ...


class _FuncaoDaChamada(BaseModel):
    # O que vem de fora é lido de forma tolerante (campos extras ignorados); o que a IA
    # pede de verdade (nome e argumentos) é validado depois, com extra="forbid".
    model_config = ConfigDict(extra="ignore")
    name: str
    arguments: str | dict[str, Any] = "{}"


class _ChamadaBruta(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = ""
    function: _FuncaoDaChamada


class _MensagemBruta(BaseModel):
    model_config = ConfigDict(extra="ignore")
    content: str | list[dict[str, Any]] | None = None
    tool_calls: list[_ChamadaBruta] | None = None


class _EscolhaBruta(BaseModel):
    model_config = ConfigDict(extra="ignore")
    message: _MensagemBruta


class _CorpoBruto(BaseModel):
    model_config = ConfigDict(extra="ignore")
    choices: list[_EscolhaBruta]


def _texto_do_conteudo(conteudo: str | list[dict[str, Any]] | None) -> str | None:
    """O conteúdo pode vir como texto ou como lista de pedaços; junta só os pedaços de texto."""
    if conteudo is None:
        return None
    if isinstance(conteudo, str):
        return conteudo.strip() or None
    partes = [p["text"] for p in conteudo if p.get("type") == "text" and isinstance(p.get("text"), str)]
    return "".join(partes).strip() or None


def interpretar_resposta(corpo: Any) -> RespostaLLM:
    """Transforma o JSON da API em RespostaLLM, ou levanta LLMRespostaInvalida."""
    try:
        bruto = _CorpoBruto.model_validate(corpo)
    except ValidationError:
        raise LLMRespostaInvalida("A resposta do LLM não tem o formato esperado.") from None
    if not bruto.choices:
        raise LLMRespostaInvalida("A resposta do LLM veio vazia.")
    mensagem = bruto.choices[0].message
    chamadas = []
    for posicao, chamada in enumerate(mensagem.tool_calls or []):
        argumentos = chamada.function.arguments
        if not isinstance(argumentos, str):
            argumentos = json.dumps(argumentos, ensure_ascii=False)
        chamadas.append(
            ChamadaFerramenta(
                id=chamada.id or f"chamada_{posicao}",
                nome=chamada.function.name,
                argumentos=argumentos,
            )
        )
    return RespostaLLM(texto=_texto_do_conteudo(mensagem.content), chamadas=chamadas)


class ClienteMistral:
    """Fala com a API de chat da Mistral (formato OpenAI). Usar só modelos normais."""

    def __init__(
        self,
        chave: SecretStr,
        modelo: str,
        url_base: str,
        cliente_http: httpx.Client | None = None,
    ) -> None:
        self._chave = chave
        self._modelo = modelo
        self._url = url_base.rstrip("/") + "/chat/completions"
        self._http = cliente_http or httpx.Client(timeout=TEMPO_LIMITE_SEGUNDOS)

    @classmethod
    def da_configuracao(cls, config: Configuracao, cliente_http: httpx.Client | None = None) -> "ClienteMistral":
        """Cria o cliente com os dados do .env. Sem chave, recusa."""
        if config.mistral_chave_api is None or not config.mistral_chave_api.get_secret_value().strip():
            raise LLMNaoConfigurado("Falta definir MISTRAL_CHAVE_API no .env.")
        return cls(config.mistral_chave_api, config.mistral_modelo, config.mistral_url_base, cliente_http)

    def conversar(self, mensagens: list[dict[str, Any]], ferramentas: list[dict[str, Any]]) -> RespostaLLM:
        """Uma rodada de conversa. Erros nunca trazem o conteúdo enviado nem recebido."""
        pedido: dict[str, Any] = {"model": self._modelo, "messages": mensagens, "temperature": TEMPERATURA}
        if ferramentas:
            pedido["tools"] = ferramentas
            pedido["tool_choice"] = "auto"
        try:
            resposta = self._http.post(
                self._url,
                json=pedido,
                headers={"Authorization": f"Bearer {self._chave.get_secret_value()}"},
            )
        except httpx.HTTPError as erro:
            raise LLMIndisponivel(f"Não consegui falar com o LLM ({type(erro).__name__}).") from None
        if resposta.status_code != 200:
            raise LLMIndisponivel(f"O LLM respondeu com erro (código {resposta.status_code}).")
        try:
            corpo = resposta.json()
        except ValueError:
            raise LLMRespostaInvalida("A resposta do LLM não é JSON.") from None
        return interpretar_resposta(corpo)
