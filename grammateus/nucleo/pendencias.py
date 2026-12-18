"""Sala de espera em memória para o que o dono ainda precisa confirmar (ex.: prévia de um upload).

Cada item recebe um token de USO ÚNICO, vale por pouco tempo e há um limite de itens. Nada vai para o
disco. O relógio é parâmetro (os testes fixam). As mensagens nunca trazem o conteúdo do item.
"""

import secrets
from collections.abc import Callable
from typing import Generic, TypeVar

from grammateus.nucleo.erros import ErroDeNegocio

T = TypeVar("T")
VALIDADE_SEGUNDOS = 600
MAX_PENDENTES = 3


class PendenciaInvalida(ErroDeNegocio):
    """O token não existe, já foi usado ou venceu."""

    status_http = 404


class PendenciasDemais(ErroDeNegocio):
    """Há itens esperando confirmação demais."""

    status_http = 429


class Pendencias(Generic[T]):
    """Guarda itens até o dono confirmar ou desistir."""

    def __init__(
        self,
        relogio: Callable[[], float],
        validade: float = VALIDADE_SEGUNDOS,
        maximo: int = MAX_PENDENTES,
    ) -> None:
        self._relogio = relogio
        self._validade = validade
        self._maximo = maximo
        self._itens: dict[str, tuple[float, T]] = {}

    def _limpar(self) -> None:
        agora = self._relogio()
        for token in [t for t, (criado, _) in self._itens.items() if agora - criado >= self._validade]:
            del self._itens[token]

    def guardar(self, item: T) -> str:
        """Guarda o item e devolve o token. Recusa se já há itens demais esperando."""
        self._limpar()
        if len(self._itens) >= self._maximo:
            raise PendenciasDemais("Há envios esperando confirmação demais. Confirme ou cancele algum antes.")
        token = secrets.token_urlsafe(24)
        self._itens[token] = (self._relogio(), item)
        return token

    def retirar(self, token: str) -> T:
        """Entrega o item e o apaga (uso único). Levanta PendenciaInvalida se não existe ou venceu."""
        self._limpar()
        achado = self._itens.pop(token, None)
        if achado is None:
            raise PendenciaInvalida("Esse envio não existe mais (usado, cancelado ou vencido). Envie o arquivo de novo.")
        return achado[1]

    def descartar(self, token: str) -> None:
        """Desiste do item (não levanta se já não existir)."""
        self._itens.pop(token, None)

    def quantos(self) -> int:
        """Quantos itens esperam agora."""
        self._limpar()
        return len(self._itens)
