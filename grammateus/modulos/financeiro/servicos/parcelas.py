"""Compras parceladas no cartão: quantas parcelas faltam e quanto pesam nos próximos meses.

A fatura traz 'PARC 03/10' no fim da descrição (o leitor da fatura acrescenta). Para cada compra
parcelada vale a MAIOR parcela já vista. Suposição: ela é a da fatura mais recente importada, então a
próxima cai na fatura aberta e as demais nas seguintes. Se faltou importar uma fatura, a conta fica
atrasada: por isso é sempre um aviso, nunca um valor garantido.
"""

import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.modelos import TIPO_CARTAO, Conta, Transacao

PADRAO = re.compile(r"^(.*?)\s+PARC (\d{2})/(\d{2})$")


@dataclass(frozen=True)
class Parcelamento:
    """Uma compra parcelada ainda em andamento."""

    loja: str
    valor_centavos: int  # de cada parcela
    ultima_vista: int
    total: int

    @property
    def restantes(self) -> int:
        return self.total - self.ultima_vista


def em_andamento(sessao: Session) -> list[Parcelamento]:
    """As compras parceladas com parcelas por vir, as de maior valor restante primeiro."""
    consulta = (
        select(Transacao.descricao, Transacao.valor_centavos)
        .join(Conta, Conta.id == Transacao.conta_id)
        .where(Conta.tipo == TIPO_CARTAO, Transacao.valor_centavos < 0, Transacao.descricao.like("% PARC __/__"))
    )
    maiores: dict[tuple[str, int, int], int] = {}
    for descricao, valor in sessao.execute(consulta):
        achado = PADRAO.match(descricao)
        if achado is None:
            continue
        chave = (achado.group(1), -valor, int(achado.group(3)))
        maiores[chave] = max(maiores.get(chave, 0), int(achado.group(2)))
    lista = [Parcelamento(loja, valor, atual, total) for (loja, valor, total), atual in maiores.items() if atual < total]
    return sorted(lista, key=lambda p: (-p.valor_centavos * p.restantes, p.loja))


def peso_por_mes(parcelamentos: list[Parcelamento], meses: int) -> list[int]:
    """Quanto as parcelas restantes pesam em cada uma das `meses` próximas faturas (a 1ª é a fatura aberta)."""
    pesos = [0] * meses
    for p in parcelamentos:
        for k in range(min(p.restantes, meses)):
            pesos[k] += p.valor_centavos
    return pesos
