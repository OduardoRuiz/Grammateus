"""Metas por categoria: quanto quero gastar, no máximo, por mês em cada categoria.

O código soma o gasto do mês por categoria (as mesmas contas dos gastos por categoria); a meta é só
um número que eu defino. 'Fatura do cartão' não aceita meta, porque fica fora dos gastos.
"""

from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.modelos import MetaCategoria
from grammateus.modulos.financeiro.servicos import categorias
from grammateus.modulos.financeiro.servicos.categorias import CategoriaInvalida
from grammateus.modulos.financeiro.servicos.consultas import periodo_do_mes
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.nucleo.erros import ErroDeNegocio

SEM_META = "fatura do cartão"  # fica de fora dos gastos, então meta nela não faria sentido


class MetaInvalida(ErroDeNegocio):
    """Valor ou categoria que não servem para meta."""


@dataclass(frozen=True)
class SituacaoMeta:
    """Meta de uma categoria e quanto já se gastou nela no mês."""

    categoria: str
    meta_centavos: int
    gasto_centavos: int

    @property
    def percentual(self) -> int:
        """Percentual da meta já usado (inteiro, arredondado para baixo)."""
        return self.gasto_centavos * 100 // self.meta_centavos


def carregar_metas(sessao: Session) -> dict[str, int]:
    """Categoria -> meta mensal em centavos."""
    return dict(sessao.execute(select(MetaCategoria.categoria, MetaCategoria.limite_centavos)).all())


def definir_meta(sessao: Session, categoria: str, limite_centavos: int | None) -> None:
    """Define a meta de uma categoria; None apaga. GRAVA; quem chama faz o commit."""
    if categoria not in categorias.CATEGORIAS:
        raise CategoriaInvalida("Categoria fora da lista permitida.")
    if categoria == SEM_META:
        raise MetaInvalida("A fatura do cartão não aceita meta: as compras já entram nas outras categorias.")
    atual = sessao.get(MetaCategoria, categoria)
    if limite_centavos is None:
        if atual is not None:
            sessao.delete(atual)
    else:
        if not 1 <= limite_centavos <= LIMITE_MAXIMO_CENTAVOS:
            raise MetaInvalida("A meta precisa ficar entre R$ 0,01 e R$ 1.000.000,00.")
        if atual is None:
            sessao.add(MetaCategoria(categoria=categoria, limite_centavos=limite_centavos))
        else:
            atual.limite_centavos = limite_centavos
    sessao.flush()


def situacao_das_metas(sessao: Session, hoje: date) -> list[SituacaoMeta]:
    """Para cada meta, quanto já foi gasto no mês de 'hoje'. Em ordem de categoria."""
    metas = carregar_metas(sessao)
    if not metas:
        return []
    totais = categorias.totais_por_categoria(sessao, periodo_do_mes(hoje.year, hoje.month))
    return [
        SituacaoMeta(cat, meta, totais.get(cat, (0, 0))[0]) for cat, meta in sorted(metas.items())
    ]
