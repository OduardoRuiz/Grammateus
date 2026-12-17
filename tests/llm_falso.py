"""LLM de mentira para os testes: devolve respostas prontas, na ordem. Nunca usa rede."""

import copy
from typing import Any

from grammateus.nucleo.llm import ChamadaFerramenta, RespostaLLM


def texto(t: str) -> RespostaLLM:
    return RespostaLLM(texto=t)


def chamada(nome: str, argumentos: str = "{}", id: str = "c1") -> RespostaLLM:
    return RespostaLLM(chamadas=[ChamadaFerramenta(id=id, nome=nome, argumentos=argumentos)])


class LLMFalso:
    """Guarda cada conversa recebida em 'recebidas' para o teste conferir o que seguiria para a API."""

    def __init__(self, respostas: list[RespostaLLM]) -> None:
        self._respostas = list(respostas)
        self.recebidas: list[list[dict[str, Any]]] = []

    def conversar(self, mensagens: list[dict[str, Any]], ferramentas: list[dict[str, Any]]) -> RespostaLLM:
        self.recebidas.append(copy.deepcopy(mensagens))
        if not self._respostas:
            raise AssertionError("O LLM falso ficou sem respostas prontas.")
        return self._respostas.pop(0)
