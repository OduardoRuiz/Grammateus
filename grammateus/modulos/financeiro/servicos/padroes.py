"""Quando o dinheiro sai: por dia da semana e por parte do mês.

Os extratos só trazem a DATA (o banco não informa a hora), então não há como saber a hora do gasto.
Usa a mesma regra do 'saiu no mês' (`consultas.gastos_por_dia`): gastos mais a fatura que ainda conta.
"""

from datetime import date, timedelta

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import Periodo
from grammateus.modulos.financeiro.servicos import consultas

NOMES_DA_SEMANA = (
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
)
# (nome, primeiro dia, último dia) das partes do mês.
PARTES_DO_MES = (("dias 1 a 10", 1, 10), ("dias 11 a 20", 11, 20), ("dias 21 ao fim do mês", 21, 31))


class GastoDoDiaDaSemana(BaseModel):
    """Total de um dia da semana no período (0 = segunda)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dia: str
    total_centavos: int
    vezes_no_periodo: int  # quantas segundas (etc.) existem no período
    media_centavos: int  # total dividido por essas ocorrências


class GastoDaParteDoMes(BaseModel):
    """Total de uma parte do mês (dias 1 a 10 etc.) somando o período inteiro."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    parte: str
    total_centavos: int


def _ocorrencias_da_semana(periodo: Periodo) -> list[int]:
    """Quantas vezes cada dia da semana aparece no período, inclusive."""
    contagem = [0] * 7
    dia = periodo.inicio
    while dia <= periodo.fim:
        contagem[dia.weekday()] += 1
        dia += timedelta(days=1)
    return contagem


def gastos_por_dia_da_semana(sessao: Session, periodo: Periodo) -> list[GastoDoDiaDaSemana]:
    """Soma o que saiu em cada dia da semana (segunda a domingo), com a média por ocorrência."""
    totais = [0] * 7
    for dia in consultas.gastos_por_dia(sessao, periodo):
        totais[dia.data.weekday()] += dia.total_centavos
    vezes = _ocorrencias_da_semana(periodo)
    return [
        GastoDoDiaDaSemana(
            dia=NOMES_DA_SEMANA[i],
            total_centavos=totais[i],
            vezes_no_periodo=vezes[i],
            media_centavos=totais[i] // vezes[i] if vezes[i] else 0,
        )
        for i in range(7)
    ]


def _parte_do_dia(dia: date) -> str:
    """Em qual parte do mês o dia cai."""
    for nome, primeiro, ultimo in PARTES_DO_MES:
        if primeiro <= dia.day <= ultimo:
            return nome
    raise ValueError("dia do mês fora de 1 a 31")  # inalcançável com datas válidas


def gastos_por_parte_do_mes(sessao: Session, periodo: Periodo) -> list[GastoDaParteDoMes]:
    """Soma o que saiu nos dias 1 a 10, 11 a 20 e 21 em diante (de todos os meses do período)."""
    totais = {nome: 0 for nome, _, _ in PARTES_DO_MES}
    for dia in consultas.gastos_por_dia(sessao, periodo):
        totais[_parte_do_dia(dia.data)] += dia.total_centavos
    return [GastoDaParteDoMes(parte=nome, total_centavos=total) for nome, total in totais.items()]
