"""Próximo salário e 'quanto posso gastar até lá', a partir do SALDO real das contas.

A conta: saldo de hoje, menos o que já está comprometido ANTES do salário (boletos, fixos que ainda faltam
e faturas do cartão já compradas), dividido pelos dias até o salário. O salário chega na data cadastrada,
então os dias contam de hoje até o dia anterior. Só o código calcula; 'hoje' é parâmetro.
Quem chama faz o commit. O valor esperado do salário é só informativo (não entra na conta).
"""

import calendar
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.modelos import Ajuste
from grammateus.modulos.financeiro.servicos import boletos, projecao, recorrentes, saldos
from grammateus.modulos.financeiro.servicos.consultas import OPERACAO_FATURA
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.nucleo.erros import ErroDeNegocio

CHAVE_DATA = "salario_data"
CHAVE_VALOR = "salario_valor"
MAX_DIAS_ATE_O_SALARIO = 120


class SalarioInvalido(ErroDeNegocio):
    """Data ou valor do salário inválido."""


class SalarioNaoDefinido(ErroDeNegocio):
    """Falta cadastrar a data do próximo salário (aba Contas), ou ela já passou."""


class SaldoNaoDefinido(ErroDeNegocio):
    """Nenhuma conta tem saldo de abertura (aba Contas)."""


@dataclass(frozen=True)
class Compromisso:
    """Algo que sai antes do salário."""

    tipo: str  # boleto, fixo, fatura_fechada, fatura_aberta
    nome: str
    valor_centavos: int


@dataclass(frozen=True)
class AteOSalario:
    hoje: date
    salario_em: date
    salario_esperado_centavos: int | None
    dias: int
    saldo_centavos: int
    compromissos: tuple[Compromisso, ...]
    compromissos_centavos: int
    disponivel_centavos: int
    por_dia_centavos: int


def proximo_salario(sessao: Session) -> tuple[date | None, int | None]:
    """(data, valor esperado em centavos) cadastrados; cada um pode ser None."""
    d = sessao.get(Ajuste, CHAVE_DATA)
    v = sessao.get(Ajuste, CHAVE_VALOR)
    return (date.fromisoformat(d.valor) if d else None), (int(v.valor) if v else None)


def definir_salario(sessao: Session, data: date | None, valor_centavos: int | None, hoje: date) -> None:
    """Grava a data (e o valor esperado, opcional) do próximo salário; data None apaga os dois. GRAVA."""
    for chave in (CHAVE_DATA, CHAVE_VALOR):
        existente = sessao.get(Ajuste, chave)
        if existente is not None:
            sessao.delete(existente)
    sessao.flush()
    if data is None:
        return
    if not hoje < data <= date.fromordinal(hoje.toordinal() + MAX_DIAS_ATE_O_SALARIO):
        raise SalarioInvalido(f"A data do salário precisa ser depois de hoje e em até {MAX_DIAS_ATE_O_SALARIO} dias.")
    if valor_centavos is not None and not 1 <= valor_centavos <= LIMITE_MAXIMO_CENTAVOS:
        raise SalarioInvalido("O valor do salário precisa ficar entre R$ 0,01 e R$ 1.000.000,00.")
    sessao.add(Ajuste(chave=CHAVE_DATA, valor=data.isoformat()))
    if valor_centavos is not None:
        sessao.add(Ajuste(chave=CHAVE_VALOR, valor=str(valor_centavos)))
    sessao.flush()


def _dia(ano: int, mes: int, dia: int) -> date:
    return date(ano, mes, min(dia, calendar.monthrange(ano, mes)[1]))


def _fixos_antes(sessao: Session, hoje: date, salario: date) -> list[Compromisso]:
    """Fixos detectados que caem antes do salário (no mês de hoje, só os pendentes). A fatura do cartão fica de fora."""
    fixos = [f for f in recorrentes.detectar_fixos(sessao, hoje) if f.nome != OPERACAO_FATURA]
    itens: list[Compromisso] = []
    ano, mes = hoje.year, hoje.month
    while (ano, mes) <= (salario.year, salario.month):
        for f in fixos:
            if (ano, mes) == (hoje.year, hoje.month):
                if not f.pendente:
                    continue
            elif _dia(ano, mes, f.dia_tipico) >= salario:
                continue
            itens.append(Compromisso("fixo", f.nome, f.valor_esperado_centavos))
        ano, mes = (ano + 1, 1) if mes == 12 else (ano, mes + 1)
    return itens


def quanto_ate_o_salario(sessao: Session, hoje: date, dia_fechamento: int) -> AteOSalario:
    """Quanto dá para gastar por dia até o próximo salário, a partir do saldo das contas."""
    salario, esperado = proximo_salario(sessao)
    if salario is None or salario <= hoje:
        raise SalarioNaoDefinido("Cadastre a data do próximo salário na aba Contas (ela precisa ser depois de hoje).")
    saldo = saldos.saldo_total_em(sessao, hoje)
    if saldo is None:
        raise SaldoNaoDefinido("Informe o saldo de abertura de uma conta na aba Contas.")
    compromissos: list[Compromisso] = [
        Compromisso("boleto", b.descricao, b.valor_centavos) for b in boletos.a_pagar(sessao) if b.vencimento < salario
    ]
    compromissos += _fixos_antes(sessao, hoje, salario)
    fechada = projecao.fatura_fechada_a_pagar(sessao, hoje, dia_fechamento)
    if fechada > 0:
        compromissos.append(Compromisso("fatura_fechada", "Fatura do cartão já fechada (ainda não paga)", fechada))
    aberta = projecao.fatura_aberta(sessao, hoje, dia_fechamento).gasto_ate_hoje_centavos
    if aberta > 0:
        compromissos.append(Compromisso("fatura_aberta", "Compras do cartão desta fatura (até hoje)", aberta))
    total = sum(c.valor_centavos for c in compromissos)
    disponivel = saldo - total
    dias = (salario - hoje).days
    return AteOSalario(
        hoje=hoje,
        salario_em=salario,
        salario_esperado_centavos=esperado,
        dias=dias,
        saldo_centavos=saldo,
        compromissos=tuple(compromissos),
        compromissos_centavos=total,
        disponivel_centavos=disponivel,
        por_dia_centavos=max(disponivel, 0) // dias,
    )
