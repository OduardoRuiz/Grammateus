"""Detecta gastos fixos recorrentes (luz, gás, seguro, fatura do cartão...).

Regra automática, sem decisão manual: um gasto é fixo quando o MESMO nome aparece nos
3 meses completos antes de 'hoje' e o total mensal é parecido (até 20% da mediana).
A fatura do cartão é exceção: o valor varia, então basta aparecer nos 3 meses.
O nome é o da outra parte (ex.: COMGAS) ou, se não houver, o da operação (ex.: IOF).
"""

from collections import defaultdict
from datetime import date
from statistics import median_low

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import GastoFixo, Periodo
from grammateus.modulos.financeiro.modelos import Transacao
from grammateus.modulos.financeiro.servicos.consultas import OPERACAO_FATURA, periodo_do_mes

MESES_ANALISADOS = 3
TOLERANCIA_PERCENTUAL = 20

_NOME = func.coalesce(Transacao.contraparte, Transacao.operacao)


def _meses_anteriores(hoje: date) -> list[Periodo]:
    """Os MESES_ANALISADOS meses completos antes do mês de 'hoje'."""
    ano, mes = hoje.year, hoje.month
    periodos = []
    for _ in range(MESES_ANALISADOS):
        mes -= 1
        if mes == 0:
            ano, mes = ano - 1, 12
        periodos.append(periodo_do_mes(ano, mes))
    return periodos


def _parecidos(totais: list[int]) -> bool:
    """Todos os totais dentro da tolerância em volta da mediana."""
    mediana = median_low(totais)
    return all(abs(t - mediana) * 100 <= mediana * TOLERANCIA_PERCENTUAL for t in totais)


def _historico(sessao: Session, meses: list[Periodo]) -> dict[str, dict[tuple[int, int], tuple[int, int]]]:
    """Por nome e mês: (total gasto, primeiro dia em que apareceu)."""
    consulta = (
        select(_NOME, Transacao.data, func.sum(-Transacao.valor_centavos))
        .where(
            Transacao.data >= min(m.inicio for m in meses),
            Transacao.data <= max(m.fim for m in meses),
            Transacao.valor_centavos < 0,
        )
        .group_by(_NOME, Transacao.data)
    )
    historico: dict[str, dict[tuple[int, int], tuple[int, int]]] = defaultdict(dict)
    for nome, dia, total in sessao.execute(consulta):
        mes = (dia.year, dia.month)
        antigo_total, antigo_dia = historico[nome].get(mes, (0, dia.day))
        historico[nome][mes] = (antigo_total + int(total), min(antigo_dia, dia.day))
    return historico


def _pago_no_mes(sessao: Session, hoje: date, nomes: list[str]) -> dict[str, int]:
    """Quanto já foi pago, no mês de 'hoje' até hoje, por nome."""
    consulta = (
        select(_NOME, func.sum(-Transacao.valor_centavos))
        .where(
            Transacao.data >= hoje.replace(day=1),
            Transacao.data <= hoje,
            Transacao.valor_centavos < 0,
            _NOME.in_(nomes),
        )
        .group_by(_NOME)
    )
    return {nome: int(total) for nome, total in sessao.execute(consulta)}


def detectar_fixos(sessao: Session, hoje: date) -> list[GastoFixo]:
    """Gastos fixos do mês de 'hoje', em ordem do dia típico, dizendo quais faltam pagar."""
    meses = _meses_anteriores(hoje)
    chaves = [(m.inicio.year, m.inicio.month) for m in meses]
    achados: dict[str, tuple[int, int]] = {}  # nome -> (valor esperado, dia típico)
    for nome, por_mes in _historico(sessao, meses).items():
        if not all(chave in por_mes for chave in chaves):
            continue
        totais = [por_mes[chave][0] for chave in chaves]
        if nome == OPERACAO_FATURA or _parecidos(totais):
            achados[nome] = (median_low(totais), median_low([por_mes[c][1] for c in chaves]))
    pagos = _pago_no_mes(sessao, hoje, list(achados))
    fixos = [
        GastoFixo(
            nome=nome,
            valor_esperado_centavos=valor,
            dia_tipico=dia,
            pago_no_mes_centavos=pagos.get(nome, 0),
            pendente=pagos.get(nome, 0) == 0,
        )
        for nome, (valor, dia) in achados.items()
    ]
    return sorted(fixos, key=lambda f: (f.dia_tipico, f.nome))
