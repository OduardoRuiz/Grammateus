"""Guarda, lê e revisa a ficha do contrato. Só o DONO marca a ficha como revisada."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from grammateus.modulos.contratos.esquemas import Ficha
from grammateus.modulos.contratos.modelos import Contrato
from grammateus.nucleo.erros import ErroDeNegocio


class ContratoNaoEncontrado(ErroDeNegocio):
    """Não há contrato com esse apelido."""

    status_http = 404


class FichaNaoRevisada(ErroDeNegocio):
    """A ficha ainda não foi revisada pelo dono: nenhum cálculo é feito com ela."""


def obter_contrato(sessao: Session, apelido: str) -> Contrato:
    """O contrato pelo apelido (sem diferenciar maiúsculas)."""
    contrato = sessao.scalar(select(Contrato).where(Contrato.apelido == apelido.strip().lower()))
    if contrato is None:
        existentes = ", ".join(sessao.scalars(select(Contrato.apelido).order_by(Contrato.apelido)).all()) or "nenhum"
        raise ContratoNaoEncontrado(f"Não há contrato com esse apelido. Existem: {existentes}.")
    return contrato


def ficha_revisada(sessao: Session, apelido: str) -> tuple[Contrato, Ficha]:
    """Devolve o contrato e a ficha, mas só se o dono já revisou. Senão recusa."""
    contrato = obter_contrato(sessao, apelido)
    if not contrato.ficha_revisada:
        raise FichaNaoRevisada(
            "A ficha deste contrato ainda não foi revisada pelo dono (python -m scripts.revisar_contrato). "
            "Por segurança não calculo nada com ela."
        )
    return contrato, Ficha.model_validate_json(contrato.ficha_json)


def ficha_do_contrato(sessao: Session, apelido: str) -> Ficha:
    """A ficha como está gravada (revisada ou não), para o dono conferir."""
    return Ficha.model_validate_json(obter_contrato(sessao, apelido).ficha_json)


def aprovar_ficha(sessao: Session, apelido: str) -> None:
    """O dono conferiu a ficha: marca como revisada. Quem chama faz o commit."""
    obter_contrato(sessao, apelido).ficha_revisada = True


def substituir_ficha(sessao: Session, apelido: str, ficha: Ficha) -> None:
    """O dono corrigiu a ficha à mão: grava a nova e volta a exigir revisão."""
    contrato = obter_contrato(sessao, apelido)
    contrato.ficha_json = ficha.model_dump_json()
    contrato.ficha_revisada = False
