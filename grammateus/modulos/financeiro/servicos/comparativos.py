"""Compara um mês com a média dos 3 meses anteriores, no total e por categoria.

Meses anteriores sem NENHUM lançamento não entram (provavelmente não foram importados).
No mês corrente a comparação vai só até o mesmo dia dos anteriores, para ser justa.
Uma categoria fica 'acima do normal' quando é pelo menos 150% da média e passa dela por
pelo menos R$ 50. Sem histórico não há o que comparar, então nada é marcado.
"""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import CategoriaVariacao, ComparacaoMes, MesComparado, Periodo
from grammateus.modulos.financeiro.modelos import Transacao
from grammateus.modulos.financeiro.servicos.categorias import totais_por_categoria
from grammateus.modulos.financeiro.servicos.consultas import (
    meses_anteriores,
    no_periodo,
    periodo_do_mes,
    resumo_do_periodo,
)

MESES_COMPARADOS = 3
LIMIAR_ACIMA_PERCENTUAL = 150
PISO_ACIMA_CENTAVOS = 5000


def variacao_percentual(atual: int, base: int) -> int | None:
    """Quanto 'atual' difere de 'base', em % arredondado (None se a base for zero)."""
    if base == 0:
        return None
    return int((Decimal(atual - base) * 100 / Decimal(base)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _tem_dados(sessao: Session, periodo: Periodo) -> bool:
    """O mês tem pelo menos um lançamento?"""
    return sessao.scalar(select(func.count()).where(*no_periodo(periodo))) > 0


def _comparado(sessao: Session, janela: Periodo) -> MesComparado:
    resumo = resumo_do_periodo(sessao, janela)
    return MesComparado(
        janela=janela,
        gastos_centavos=resumo.gastos_centavos,
        fatura_centavos=resumo.fatura_paga_centavos,
        saiu_total_centavos=resumo.saiu_total_centavos,
    )


def _acima_do_normal(atual: int, media: int) -> bool:
    return media > 0 and atual * 100 >= media * LIMIAR_ACIMA_PERCENTUAL and atual - media >= PISO_ACIMA_CENTAVOS


def comparar_mes(sessao: Session, ano: int, mes: int, hoje: date) -> ComparacaoMes:
    """Compara o mês pedido com a média dos meses anteriores que têm dados."""
    periodo = periodo_do_mes(ano, mes)
    em_andamento = periodo.inicio <= hoje <= periodo.fim
    atual = _comparado(sessao, Periodo(inicio=periodo.inicio, fim=hoje) if em_andamento else periodo)
    janelas = []
    for anterior in meses_anteriores(periodo.inicio, MESES_COMPARADOS):
        if not _tem_dados(sessao, anterior):
            continue
        fim = anterior.inicio.replace(day=min(hoje.day, anterior.fim.day)) if em_andamento else anterior.fim
        janelas.append(Periodo(inicio=anterior.inicio, fim=fim))
    anteriores = [_comparado(sessao, j) for j in janelas]
    media = sum(a.saiu_total_centavos for a in anteriores) // len(anteriores) if anteriores else None
    return ComparacaoMes(
        mes=periodo,
        atual=atual,
        anteriores=anteriores,
        media_saiu_total_centavos=media,
        variacao_percentual=variacao_percentual(atual.saiu_total_centavos, media or 0),  # sem histórico: None
        categorias=_por_categoria(sessao, atual.janela, janelas),
    )


def _por_categoria(sessao: Session, janela_atual: Periodo, janelas: list[Periodo]) -> list[CategoriaVariacao]:
    """Cada categoria neste mês contra a média dos anteriores (ausente conta como zero)."""
    atuais = totais_por_categoria(sessao, janela_atual)
    historico = [totais_por_categoria(sessao, j) for j in janelas]
    resultado = []
    for categoria in sorted(set(atuais) | {c for h in historico for c in h}):
        valor = atuais.get(categoria, (0, 0))[0]
        media = sum(h.get(categoria, (0, 0))[0] for h in historico) // len(historico) if historico else 0
        resultado.append(
            CategoriaVariacao(
                categoria=categoria,
                atual_centavos=valor,
                media_anterior_centavos=media,
                variacao_percentual=variacao_percentual(valor, media),
                acima_do_normal=_acima_do_normal(valor, media),
            )
        )
    return sorted(resultado, key=lambda c: -c.atual_centavos)  # a ordenação é estável: empate fica em ordem alfabética
