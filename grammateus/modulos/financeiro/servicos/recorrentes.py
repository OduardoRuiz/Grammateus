"""Detecta gastos fixos recorrentes (luz, gás, seguro, fatura do cartão...).

Regra automática, sem decisão manual: um gasto é fixo quando o MESMO nome aparece nos
3 meses completos antes de 'hoje' e o total mensal é parecido (até 20% da mediana).
A fatura do cartão é exceção: o valor varia, então basta aparecer nos 3 meses. Ela não
conta (nem no histórico, nem no mês de hoje) nos meses em que as compras do cartão foram
importadas, porque nesses meses as compras já estão nos gastos.
O nome é o da outra parte (ex.: COMGAS) ou, se não houver, o da operação (ex.: IOF).
"""

from collections import defaultdict
from datetime import date
from statistics import median_low

from sqlalchemy import func, not_, select
from sqlalchemy.orm import Session

from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.modulos.financeiro.esquemas import GastoFixo, Periodo
from grammateus.modulos.financeiro.modelos import FixoAjustado, Transacao
from grammateus.modulos.financeiro.servicos.consultas import (
    OPERACAO_FATURA,
    palavras_normalizadas,
    fatura_escondida,
    mes_tem_cartao,
    meses_anteriores,
)

ACAO_EXCLUIR = "excluir"
ACAO_INCLUIR = "incluir"
VALOR_MAXIMO_CENTAVOS = 100_000_000
MESES_ANALISADOS = 3
TOLERANCIA_PERCENTUAL = 20

_NOME = func.coalesce(Transacao.contraparte, Transacao.operacao)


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
            not_(fatura_escondida()),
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


class FixoInvalido(ErroDeNegocio):
    """Pedido de ajuste da lista de fixos inválido (nome, valor ou dia)."""


class FixoNaoEncontrado(ErroDeNegocio):
    """Nenhum lançamento tem esse nome."""


def carregar_ajustes(sessao: Session) -> dict[str, FixoAjustado]:
    """As correções do dono na lista de fixos, por nome."""
    return {a.nome: a for a in sessao.scalars(select(FixoAjustado))}


def _nome_real(sessao: Session, nome: str) -> str:
    """O nome como está no banco (casa por palavras inteiras, sem acento nem maiúsculas)."""
    procuradas = palavras_normalizadas(nome)
    if not procuradas:
        raise FixoInvalido("Informe o nome.")
    existentes = sessao.scalars(select(_NOME).distinct()).all()
    achados = sorted(n for n in existentes if palavras_normalizadas(n) == procuradas)
    if not achados:
        raise FixoNaoEncontrado("Nenhum lançamento tem esse nome.")
    return achados[0]


def ajustar_fixo(
    sessao: Session, nome: str, acao: str, valor_centavos: int | None = None, dia: int | None = None
) -> str:
    """Diz que um nome NÃO é fixo ('excluir') ou É fixo ('incluir', com valor e dia). GRAVA.

    Quem chama faz o commit. Devolve o nome como está no banco.
    """
    if acao not in (ACAO_EXCLUIR, ACAO_INCLUIR):
        raise FixoInvalido("Ação desconhecida.")
    if acao == ACAO_INCLUIR:
        if valor_centavos is None or not 1 <= valor_centavos <= VALOR_MAXIMO_CENTAVOS:
            raise FixoInvalido("Informe o valor esperado (entre R$ 0,01 e R$ 1.000.000,00).")
        if dia is None or not 1 <= dia <= 31:
            raise FixoInvalido("Informe o dia do mês (de 1 a 31).")
    elif valor_centavos is not None or dia is not None:
        raise FixoInvalido("Para excluir não se informa valor nem dia.")
    real = _nome_real(sessao, nome)
    atual = sessao.get(FixoAjustado, real)
    if atual is None:
        atual = FixoAjustado(nome=real)
        sessao.add(atual)
    atual.acao, atual.valor_centavos, atual.dia = acao, valor_centavos, dia
    sessao.flush()
    return real


def desfazer_ajuste_fixo(sessao: Session, nome: str) -> None:
    """Tira a correção do dono: o nome volta a seguir a regra automática. GRAVA."""
    atual = sessao.get(FixoAjustado, nome)
    if atual is not None:
        sessao.delete(atual)
        sessao.flush()


def detectar_fixos(sessao: Session, hoje: date) -> list[GastoFixo]:
    """Gastos fixos do mês de 'hoje', em ordem do dia típico, dizendo quais faltam pagar.

    A regra automática vale, depois as correções do dono: 'excluir' tira da lista e 'incluir'
    põe (com o valor e o dia que ele deu), mesmo sem o nome aparecer nos 3 meses.
    """
    meses = meses_anteriores(hoje, MESES_ANALISADOS)
    chaves = [(m.inicio.year, m.inicio.month) for m in meses]
    achados: dict[str, tuple[int, int]] = {}  # nome -> (valor esperado, dia típico)
    fatura_ja_detalhada = mes_tem_cartao(sessao, hoje.year, hoje.month)  # as compras já contam
    for nome, por_mes in _historico(sessao, meses).items():
        if not all(chave in por_mes for chave in chaves):
            continue
        if nome == OPERACAO_FATURA and fatura_ja_detalhada:
            continue
        totais = [por_mes[chave][0] for chave in chaves]
        if nome == OPERACAO_FATURA or _parecidos(totais):
            achados[nome] = (median_low(totais), median_low([por_mes[c][1] for c in chaves]))
    for nome, ajuste in carregar_ajustes(sessao).items():
        if ajuste.acao == ACAO_EXCLUIR:
            achados.pop(nome, None)
        elif ajuste.acao == ACAO_INCLUIR and ajuste.valor_centavos and ajuste.dia:
            achados[nome] = (ajuste.valor_centavos, ajuste.dia)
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
