"""Cálculos da ficha: carência e custo de cancelamento. Feitos aqui, NUNCA pela IA.

'Hoje' é sempre parâmetro. Todo valor é em centavos inteiros.
"""

import calendar
import unicodedata
from datetime import date, timedelta

from grammateus.modulos.contratos.esquemas import (
    MULTA_FIXA,
    MULTA_PERCENTUAL,
    Ficha,
    ResultadoCancelamento,
    ResultadoCarencia,
)
from grammateus.nucleo.erros import ErroDeNegocio

DIAS_DO_AVISO_POR_MENSALIDADE = 30


class ProcedimentoNaoEncontrado(ErroDeNegocio):
    """Nenhuma carência da ficha casa com o procedimento pedido."""


class ProcedimentoAmbiguo(ErroDeNegocio):
    """Mais de uma carência casa com o procedimento pedido."""


def _palavras(texto: str) -> set[str]:
    """Palavras sem acento, maiúsculas nem 's' do plural ('Consultas' -> {'consulta'})."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    palavras = "".join(c if c.isalnum() else " " for c in sem_acento.lower()).split()
    return {p[:-1] if len(p) > 3 and p.endswith("s") else p for p in palavras if len(p) > 1}  # plural simples


def somar_meses(dia: date, meses: int) -> date:
    """Soma meses mantendo o dia (ou o último dia do mês, se o mês for mais curto)."""
    indice = dia.year * 12 + dia.month - 1 + meses
    ano, mes = divmod(indice, 12)
    mes += 1
    return date(ano, mes, min(dia.day, calendar.monthrange(ano, mes)[1]))


def meses_completos(inicio: date, hoje: date) -> int:
    """Quantos meses inteiros se passaram desde o início (0 se ainda não começou)."""
    meses = (hoje.year - inicio.year) * 12 + hoje.month - inicio.month - (1 if hoje.day < inicio.day else 0)
    return max(0, meses)


def achar_carencia(ficha: Ficha, procedimento: str) -> tuple[str, int]:
    """Acha a carência do procedimento: nome igual primeiro; senão, todas as palavras pedidas dentro do nome."""
    pedidas = _palavras(procedimento)
    if not pedidas:
        raise ProcedimentoNaoEncontrado("Informe o procedimento.")
    exatas = [c for c in ficha.carencias if _palavras(c.procedimento) == pedidas]
    parecidas = exatas or [c for c in ficha.carencias if pedidas <= _palavras(c.procedimento)]
    if not parecidas:
        conhecidos = ", ".join(c.procedimento for c in ficha.carencias) or "nenhum"
        raise ProcedimentoNaoEncontrado(f"Não achei esse procedimento na ficha. Constam: {conhecidos}.")
    if len(parecidas) > 1:
        raise ProcedimentoAmbiguo("Mais de um procedimento combina: " + ", ".join(c.procedimento for c in parecidas) + ".")
    return parecidas[0].procedimento, parecidas[0].dias


def carencia_cumprida(ficha: Ficha, procedimento: str, hoje: date) -> ResultadoCarencia:
    """A carência vale a partir de 'inicio + dias'. Cumprida quando hoje chegou nessa data."""
    nome, dias = achar_carencia(ficha, procedimento)
    liberada = ficha.inicio + timedelta(days=dias)
    return ResultadoCarencia(
        procedimento=nome,
        prazo_dias=dias,
        cumprida=hoje >= liberada,
        liberada_em=liberada,
        dias_que_faltam=max(0, (liberada - hoje).days),
    )


def custo_cancelamento(ficha: Ficha, hoje: date) -> ResultadoCancelamento:
    """Multa + mensalidades do aviso prévio, se cancelar hoje. Explica cada passo."""
    passos: list[str] = []
    meses_restantes: int | None = None
    fora = False
    if ficha.vigencia_meses is not None:
        meses_restantes = max(0, ficha.vigencia_meses - meses_completos(ficha.inicio, hoje))
        fora = hoje >= somar_meses(ficha.inicio, ficha.vigencia_meses)
        passos.append(f"Faltam {meses_restantes} mês(es) de vigência.")
    multa = 0
    if fora:
        passos.append("A vigência já terminou: sem multa.")
    elif ficha.multa_tipo == MULTA_FIXA:
        multa = ficha.multa_valor_centavos or 0
        passos.append("Multa de valor fixo.")
    elif ficha.multa_tipo == MULTA_PERCENTUAL:
        restante = (ficha.mensalidade_centavos or 0) * (meses_restantes or 0)
        multa = restante * (ficha.multa_percentual or 0) // 100
        passos.append(f"{ficha.multa_percentual}% das mensalidades que faltam.")
    else:
        passos.append("O contrato não prevê multa.")
    aviso = 0
    if ficha.aviso_previo_dias:
        if ficha.mensalidade_centavos is None:
            passos.append("Há aviso prévio, mas a mensalidade não consta na ficha: não calculei esse valor.")
        else:
            aviso = ficha.mensalidade_centavos * ficha.aviso_previo_dias // DIAS_DO_AVISO_POR_MENSALIDADE
            passos.append(f"Aviso prévio de {ficha.aviso_previo_dias} dia(s), cobrado proporcional à mensalidade.")
    return ResultadoCancelamento(
        multa_centavos=multa,
        aviso_previo_centavos=aviso,
        total_centavos=multa + aviso,
        meses_restantes=meses_restantes,
        fora_da_vigencia=fora,
        passos=passos,
    )
