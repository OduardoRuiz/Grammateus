"""Registro das ferramentas que a IA pode chamar. Cada módulo registra as suas.

A IA manda só o NOME da ferramenta e os argumentos (texto JSON). Aqui eles são
validados com Pydantic antes de qualquer código rodar. Os erros dizem quais campos
estão errados, mas nunca repetem os valores recebidos.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from grammateus.nucleo.erros import ErroDeNegocio


class FerramentaDuplicada(Exception):
    """Já existe uma ferramenta registrada com este nome."""


class FerramentaDesconhecida(ErroDeNegocio):
    """A IA pediu uma ferramenta que não existe."""


class ArgumentosInvalidos(ErroDeNegocio):
    """Os argumentos que a IA mandou não passaram na validação."""


class ConfirmacaoNecessaria(Exception):
    """A ferramenta GRAVA dados e só roda depois da confirmação explícita do dono.

    O chat mostra a ação ao dono (use 'nome' e 'argumentos') e, se ele confirmar,
    chama 'executar' de novo com confirmado=True.
    """

    def __init__(self, nome: str, argumentos: BaseModel, resumo: str | None = None) -> None:
        super().__init__("Esta ação grava dados e precisa da confirmação explícita do usuário.")
        self.nome = nome
        self.argumentos = argumentos
        self.resumo = resumo  # frase legível para o dono (se a ferramenta souber descrever a ação)


@dataclass(frozen=True)
class Ferramenta:
    """Uma ferramenta: nome, descrição para a IA, formato dos argumentos e a função."""

    nome: str
    descricao: str
    argumentos: type[BaseModel]
    funcao: Callable[[Any, Any], dict[str, Any]]  # (contexto, argumentos validados)
    grava: bool = False  # True: altera dados, então exige confirmação antes de rodar
    descrever: Callable[[Any, Any], str] | None = None  # (contexto, argumentos) -> frase para o pedido de confirmação


class RegistroFerramentas:
    """Guarda as ferramentas e executa a que a IA pedir."""

    def __init__(self) -> None:
        self._ferramentas: dict[str, Ferramenta] = {}

    def registrar(self, ferramenta: Ferramenta) -> None:
        """Adiciona uma ferramenta. Nomes repetidos são recusados."""
        if ferramenta.nome in self._ferramentas:
            raise FerramentaDuplicada(f"A ferramenta '{ferramenta.nome}' já está registrada.")
        self._ferramentas[ferramenta.nome] = ferramenta

    def descricoes(self) -> list[dict[str, Any]]:
        """Lista no formato de tool calling (estilo OpenAI) para mandar ao LLM."""
        return [
            {
                "type": "function",
                "function": {
                    "name": f.nome,
                    "description": f.descricao,
                    "parameters": f.argumentos.model_json_schema(),
                },
            }
            for f in self._ferramentas.values()
        ]

    def executar(
        self, nome: str, argumentos: str | dict[str, Any], contexto: Any, confirmado: bool = False
    ) -> dict[str, Any]:
        """Valida os argumentos e roda a ferramenta. 'contexto' é o Contexto do chat.

        Ferramentas que gravam só rodam com confirmado=True (decidido pelo dono, nunca pela IA).
        """
        ferramenta = self._ferramentas.get(nome)
        if ferramenta is None:
            raise FerramentaDesconhecida("Essa ferramenta não existe.")
        dados = _como_objeto(argumentos)
        try:
            validados = ferramenta.argumentos.model_validate(dados)
        except ValidationError as erro:
            problemas = sorted(
                {f"{_campo(e['loc'])}: {e['msg']}" for e in erro.errors()}
            )  # 'msg' não traz o valor recebido
            raise ArgumentosInvalidos("Argumentos inválidos. " + "; ".join(problemas)) from None
        if ferramenta.grava and not confirmado:
            raise ConfirmacaoNecessaria(nome, validados, _descrever(ferramenta, contexto, validados))
        return ferramenta.funcao(contexto, validados)


def _descrever(ferramenta: Ferramenta, contexto: Any, validados: BaseModel) -> str | None:
    """Frase legível do pedido. Erro de negócio sobe (não vale pedir um 'sim' para algo que vai falhar)."""
    if ferramenta.descrever is None:
        return None
    try:
        return ferramenta.descrever(contexto, validados)
    except ErroDeNegocio:
        raise
    except Exception:  # noqa: BLE001 - descrição é só enfeite: cai no resumo genérico
        return None


def _campo(local: tuple[int | str, ...]) -> str:
    """Nome do campo com problema ('(objeto)' quando o erro é do conjunto)."""
    return ".".join(str(parte) for parte in local) or "(objeto)"


def _como_objeto(argumentos: str | dict[str, Any]) -> dict[str, Any]:
    """Aceita texto JSON ou dicionário e garante que o resultado é um objeto."""
    if isinstance(argumentos, str):
        try:
            argumentos = json.loads(argumentos)
        except json.JSONDecodeError:
            raise ArgumentosInvalidos("Os argumentos não são um JSON válido.") from None
    if not isinstance(argumentos, dict):
        raise ArgumentosInvalidos("Os argumentos devem ser um objeto JSON.")
    return argumentos
