"""Boletos e contas com vencimento, digitados pelo dono (descrição já anonimizada).

Um boleto fica 'a pagar' até ser marcado como pago. Passou do vencimento sem pagar = atrasado.
'Hoje' é sempre parâmetro. Quem chama faz o commit.
"""

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.modelos import Boleto
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.nucleo.erros import ErroDeNegocio

MAX_DESCRICAO = 60
MAX_ABERTOS = 200
DIAS_DE_PASSADO = 90  # vencimento mais velho que isso provavelmente é erro de digitação
DIAS_DE_FUTURO = 366
DIAS_DO_HISTORICO = 60  # pagos aparecem na lista por este tempo


class BoletoInvalido(ErroDeNegocio):
    """Boleto com dado inválido (texto, valor ou vencimento)."""


class BoletoNaoEncontrado(ErroDeNegocio):
    """Não existe boleto com esse número."""

    status_http = 404


@dataclass(frozen=True)
class ResumoDosBoletos:
    """Totais dos boletos a pagar (centavos)."""

    atrasados: int
    atrasados_centavos: int
    proximos: int  # vencem de hoje até daqui a `dias`
    proximos_centavos: int
    dias: int


def cadastrar(sessao: Session, descricao: str, valor_centavos: int, vencimento: date, hoje: date) -> Boleto:
    """Cadastra um boleto a pagar. A descrição deve vir já anonimizada. GRAVA."""
    descricao = " ".join(descricao.split())
    if not 1 <= len(descricao) <= MAX_DESCRICAO:
        raise BoletoInvalido(f"A descrição precisa ter de 1 a {MAX_DESCRICAO} caracteres.")
    if not 1 <= valor_centavos <= LIMITE_MAXIMO_CENTAVOS:
        raise BoletoInvalido("O valor precisa ficar entre R$ 0,01 e R$ 1.000.000,00.")
    if not hoje - timedelta(days=DIAS_DE_PASSADO) <= vencimento <= hoje + timedelta(days=DIAS_DE_FUTURO):
        raise BoletoInvalido("O vencimento precisa estar entre 90 dias atrás e 1 ano à frente.")
    abertos = sessao.scalar(select(func.count()).select_from(Boleto).where(Boleto.pago_em.is_(None)))
    if abertos >= MAX_ABERTOS:
        raise BoletoInvalido(f"Limite de {MAX_ABERTOS} boletos a pagar. Marque ou apague alguns.")
    boleto = Boleto(descricao=descricao, valor_centavos=valor_centavos, vencimento=vencimento)
    sessao.add(boleto)
    sessao.flush()
    return boleto


def _obter(sessao: Session, boleto_id: int) -> Boleto:
    boleto = sessao.get(Boleto, boleto_id)
    if boleto is None:
        raise BoletoNaoEncontrado("Boleto não encontrado.")
    return boleto


def marcar_pago(sessao: Session, boleto_id: int, hoje: date) -> None:
    """Marca como pago hoje (de novo sobre um já pago não muda a data). GRAVA."""
    boleto = _obter(sessao, boleto_id)
    if boleto.pago_em is None:
        boleto.pago_em = hoje
        sessao.flush()


def desmarcar_pago(sessao: Session, boleto_id: int) -> None:
    """Volta o boleto para 'a pagar' (para corrigir um clique errado). GRAVA."""
    boleto = _obter(sessao, boleto_id)
    boleto.pago_em = None
    sessao.flush()


def apagar(sessao: Session, boleto_id: int) -> None:
    """Apaga o boleto. GRAVA."""
    sessao.delete(_obter(sessao, boleto_id))
    sessao.flush()


def a_pagar(sessao: Session) -> list[Boleto]:
    """Os boletos ainda não pagos, do vencimento mais antigo ao mais novo."""
    consulta = select(Boleto).where(Boleto.pago_em.is_(None)).order_by(Boleto.vencimento, Boleto.id)
    return list(sessao.scalars(consulta))


def pagos_recentes(sessao: Session, hoje: date) -> list[Boleto]:
    """Pagos nos últimos 60 dias, do mais recente ao mais antigo."""
    desde = hoje - timedelta(days=DIAS_DO_HISTORICO)
    consulta = select(Boleto).where(Boleto.pago_em.is_not(None), Boleto.pago_em >= desde).order_by(
        Boleto.pago_em.desc(), Boleto.id.desc()
    )
    return list(sessao.scalars(consulta))


def resumo(sessao: Session, hoje: date, dias: int = 7) -> ResumoDosBoletos:
    """Quantos e quanto: atrasados, e os que vencem de hoje até daqui a `dias` dias."""
    abertos = a_pagar(sessao)
    atrasados = [b for b in abertos if b.vencimento < hoje]
    proximos = [b for b in abertos if hoje <= b.vencimento <= hoje + timedelta(days=dias)]
    return ResumoDosBoletos(
        atrasados=len(atrasados),
        atrasados_centavos=sum(b.valor_centavos for b in atrasados),
        proximos=len(proximos),
        proximos_centavos=sum(b.valor_centavos for b in proximos),
        dias=dias,
    )
