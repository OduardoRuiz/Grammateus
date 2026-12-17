"""Interface dos embeddings (busca por sentido). Hoje a Mistral; o texto enviado já vai anonimizado.

Os erros não repetem o que foi enviado ou recebido (privacidade).
"""

from typing import Any, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError

from grammateus.nucleo.llm import TEMPO_LIMITE_SEGUNDOS, LLMIndisponivel, LLMRespostaInvalida

LOTE_MAXIMO = 16  # textos por chamada


class ClienteEmbeddings(Protocol):
    """Qualquer serviço que transforme textos em vetores."""

    def vetores(self, textos: list[str]) -> list[list[float]]:
        """Um vetor por texto, na mesma ordem."""
        ...


class _Item(BaseModel):
    model_config = ConfigDict(extra="ignore")
    embedding: list[float]
    index: int = 0


class _Corpo(BaseModel):
    model_config = ConfigDict(extra="ignore")
    data: list[_Item]


class EmbeddingsMistral:
    """Chama /embeddings da Mistral."""

    def __init__(self, chave: SecretStr, modelo: str, url_base: str, cliente_http: httpx.Client | None = None) -> None:
        self._chave, self._modelo = chave, modelo
        self._url = url_base.rstrip("/") + "/embeddings"
        self._http = cliente_http or httpx.Client(timeout=TEMPO_LIMITE_SEGUNDOS)

    def vetores(self, textos: list[str]) -> list[list[float]]:
        """Envia em lotes. Devolve um vetor por texto, na ordem."""
        saida: list[list[float]] = []
        for inicio in range(0, len(textos), LOTE_MAXIMO):
            saida.extend(self._lote(textos[inicio : inicio + LOTE_MAXIMO]))
        return saida

    def _lote(self, textos: list[str]) -> list[list[float]]:
        pedido: dict[str, Any] = {"model": self._modelo, "input": textos}
        try:
            resposta = self._http.post(
                self._url, json=pedido, headers={"Authorization": f"Bearer {self._chave.get_secret_value()}"}
            )
        except httpx.HTTPError as erro:
            raise LLMIndisponivel(f"Não consegui falar com o serviço de embeddings ({type(erro).__name__}).") from None
        if resposta.status_code != 200:
            raise LLMIndisponivel(f"O serviço de embeddings respondeu com erro (código {resposta.status_code}).")
        try:
            corpo = _Corpo.model_validate(resposta.json())
        except (ValueError, ValidationError):
            raise LLMRespostaInvalida("A resposta dos embeddings não tem o formato esperado.") from None
        itens = sorted(corpo.data, key=lambda i: i.index)
        if len(itens) != len(textos):
            raise LLMRespostaInvalida("A resposta dos embeddings veio com quantidade diferente de vetores.")
        return [i.embedding for i in itens]
