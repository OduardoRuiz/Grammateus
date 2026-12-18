"""Assinaturas: cobranças pequenas que se repetem todo mês (streaming, app, plano, seguro...).

Regra automática: o MESMO nome tem cobrança em pelo menos 3 dos 4 meses completos antes de 'hoje', com 1 ou 2
cobranças por mês, valor mensal parecido (até 10% da mediana) e abaixo de R$ 300,00. A fatura do cartão nunca
conta. Quem o dono já disse que 'não é fixo' também fica de fora. Só o código calcula; pode errar.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from statistics import median_low

from sqlalchemy import func, not_, select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.modelos import Transacao
from grammateus.modulos.financeiro.servicos.consultas import OPERACAO_FATURA, fatura_escondida, meses_anteriores
from grammateus.modulos.financeiro.servicos.recorrentes import ACAO_EXCLUIR, carregar_ajustes

MESES_ANALISADOS = 4
MESES_MINIMOS = 3
TOLERANCIA_PERCENTUAL = 10
VALOR_MAXIMO_CENTAVOS = 30_000
COBRANCAS_MAXIMAS_NO_MES = 2

_NOME = func.coalesce(Transacao.contraparte, Transacao.operacao)


@dataclass(frozen=True)
class Assinatura:
    """Uma cobrança mensal recorrente pequena."""

    nome: str
    valor_mensal_centavos: int
    meses_vistos: int

    @property
    def por_ano_centavos(self) -> int:
        return self.valor_mensal_centavos * 12


def _por_nome_e_mes(sessao: Session, meses: list) -> dict[str, dict[tuple[int, int], tuple[int, int]]]:
    """Por nome e mês: (total gasto, quantidade de cobranças)."""
    consulta = (
        select(_NOME, Transacao.data, func.sum(-Transacao.valor_centavos), func.count())
        .where(
            Transacao.data >= min(m.inicio for m in meses),
            Transacao.data <= max(m.fim for m in meses),
            Transacao.valor_centavos < 0,
            not_(fatura_escondida()),
        )
        .group_by(_NOME, Transacao.data)
    )
    dados: dict[str, dict[tuple[int, int], tuple[int, int]]] = defaultdict(dict)
    for nome, dia, total, quantidade in sessao.execute(consulta):
        chave = (dia.year, dia.month)
        antigo_total, antiga_qtd = dados[nome].get(chave, (0, 0))
        dados[nome][chave] = (antigo_total + int(total), antiga_qtd + int(quantidade))
    return dados


def _parecidos(totais: list[int]) -> bool:
    mediana = median_low(totais)
    return all(abs(t - mediana) * 100 <= mediana * TOLERANCIA_PERCENTUAL for t in totais)


def detectar_assinaturas(sessao: Session, hoje: date) -> list[Assinatura]:
    """As assinaturas detectadas, da mais cara para a mais barata."""
    meses = meses_anteriores(hoje, MESES_ANALISADOS)
    chaves = [(m.inicio.year, m.inicio.month) for m in meses]
    excluidos = {n for n, a in carregar_ajustes(sessao).items() if a.acao == ACAO_EXCLUIR}
    achadas = []
    for nome, por_mes in _por_nome_e_mes(sessao, meses).items():
        if nome == OPERACAO_FATURA or nome in excluidos:
            continue
        vistos = [por_mes[c] for c in chaves if c in por_mes]
        if len(vistos) < MESES_MINIMOS or any(q > COBRANCAS_MAXIMAS_NO_MES for _, q in vistos):
            continue
        totais = [t for t, _ in vistos]
        valor = median_low(totais)
        if valor <= VALOR_MAXIMO_CENTAVOS and _parecidos(totais):
            achadas.append(Assinatura(nome, valor, len(vistos)))
    return sorted(achadas, key=lambda a: (-a.valor_mensal_centavos, a.nome))
