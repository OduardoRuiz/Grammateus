"""Consultas de gastos. Só lê o banco: quem calcula é o SQL, nunca a IA.

Valores de saída são centavos POSITIVOS. O pagamento de fatura do cartão aparece em
linha separada. Nos meses em que as compras do cartão foram importadas, a fatura paga
fica de fora do total, para não contar duas vezes.
"""

import calendar
import re
import unicodedata
from datetime import date

from sqlalchemy import ColumnElement, and_, func, not_, select
from sqlalchemy.orm import Session, aliased

from grammateus.modulos.financeiro.esquemas import (
    DiaTotal,
    GastoLinha,
    GastosCom,
    NomeTotal,
    Periodo,
    ResumoPeriodo,
)
from grammateus.modulos.financeiro.modelos import TIPO_CARTAO, Conta, Transacao
from grammateus.modulos.financeiro.servicos.memo import OPERACAO_ESTORNO_CARTAO
from grammateus.nucleo.erros import ErroDeNegocio

OPERACAO_FATURA = "FATURA PAGA"
LIMITE_MAXIMO = 50
NOMES_NA_RESPOSTA = 10


class PeriodoInvalido(ErroDeNegocio):
    """Ano ou mês fora do que existe."""


class LimiteInvalido(ErroDeNegocio):
    """O limite de itens pedido está fora de 1 a LIMITE_MAXIMO."""


class ConsultaVazia(ErroDeNegocio):
    """O nome procurado não tem nenhuma letra ou número."""


def meses_anteriores(referencia: date, quantidade: int) -> list[Periodo]:
    """Os 'quantidade' meses completos antes do mês de 'referencia', do mais recente ao mais antigo."""
    ano, mes = referencia.year, referencia.month
    periodos = []
    for _ in range(quantidade):
        mes -= 1
        if mes == 0:
            ano, mes = ano - 1, 12
        periodos.append(periodo_do_mes(ano, mes))
    return periodos


def periodo_do_mes(ano: int, mes: int) -> Periodo:
    """Do dia 1 ao último dia do mês."""
    try:
        ultimo_dia = calendar.monthrange(ano, mes)[1]
        return Periodo(inicio=date(ano, mes, 1), fim=date(ano, mes, ultimo_dia))
    except ValueError:
        raise PeriodoInvalido("Mês ou ano inválido.") from None


def no_periodo(periodo: Periodo) -> tuple[ColumnElement[bool], ...]:
    """Condições SQL: data dentro do período, com início e fim incluídos."""
    return (Transacao.data >= periodo.inicio, Transacao.data <= periodo.fim)


def gasto_comum() -> tuple[ColumnElement[bool], ...]:
    """Saída de dinheiro que não é pagamento de fatura."""
    return (Transacao.valor_centavos < 0, Transacao.operacao != OPERACAO_FATURA)


def fatura_escondida() -> ColumnElement[bool]:
    """Linha de FATURA PAGA de um mês que já tem compras do cartão importadas.

    Nesses meses o detalhe do cartão substitui a fatura; nos outros ela continua contando.
    """
    cartao = aliased(Transacao)
    mesmo_mes = func.strftime("%Y-%m", cartao.data) == func.strftime("%Y-%m", Transacao.data)
    detalhe = (
        select(cartao.id)
        .join(Conta, Conta.id == cartao.conta_id)
        .where(Conta.tipo == TIPO_CARTAO, mesmo_mes)
        .exists()
    )
    return and_(Transacao.operacao == OPERACAO_FATURA, detalhe)


def meses_com_dados(sessao: Session) -> list[str]:
    """Os meses (AAAA-MM) que têm algum lançamento, do mais antigo ao mais novo."""
    mes = func.strftime("%Y-%m", Transacao.data)
    return list(sessao.scalars(select(mes).distinct().order_by(mes)))


def mes_tem_cartao(sessao: Session, ano: int, mes: int) -> bool:
    """O mês tem compras do cartão importadas?"""
    consulta = (
        select(Transacao.id)
        .join(Conta, Conta.id == Transacao.conta_id)
        .where(Conta.tipo == TIPO_CARTAO, *no_periodo(periodo_do_mes(ano, mes)))
        .limit(1)
    )
    return sessao.scalar(consulta) is not None


def _conferir_limite(limite: int) -> None:
    if not 1 <= limite <= LIMITE_MAXIMO:
        raise LimiteInvalido(f"O limite deve estar entre 1 e {LIMITE_MAXIMO}.")


def _soma(sessao: Session, periodo: Periodo, *condicoes: ColumnElement[bool]) -> int:
    """Soma dos valores (com sinal) das transações do período que cumprem as condições."""
    consulta = select(func.coalesce(func.sum(Transacao.valor_centavos), 0)).where(
        *no_periodo(periodo), *condicoes
    )
    return int(sessao.scalar(consulta))


def resumo_do_periodo(sessao: Session, periodo: Periodo) -> ResumoPeriodo:
    """Gastos, fatura paga e entradas do período."""
    gastos = -_soma(sessao, periodo, *gasto_comum())
    fatura_paga = (Transacao.valor_centavos < 0, Transacao.operacao == OPERACAO_FATURA)
    fatura = -_soma(sessao, periodo, *fatura_paga, not_(fatura_escondida()))
    ja_detalhada = -_soma(sessao, periodo, *fatura_paga, fatura_escondida())
    # estorno do cartão abate o gasto de quem comprou; não é dinheiro que entrou na conta
    entradas = _soma(
        sessao, periodo, Transacao.valor_centavos > 0, Transacao.operacao != OPERACAO_ESTORNO_CARTAO
    )
    return ResumoPeriodo(
        periodo=periodo,
        gastos_centavos=gastos,
        fatura_paga_centavos=fatura,
        saiu_total_centavos=gastos + fatura,
        entradas_centavos=entradas,
        fatura_ja_detalhada_centavos=ja_detalhada,
    )


def maiores_gastos(sessao: Session, periodo: Periodo, limite: int = 5) -> list[GastoLinha]:
    """Os maiores gastos individuais do período (fatura do cartão fora)."""
    _conferir_limite(limite)
    consulta = (
        select(Transacao)
        .where(*no_periodo(periodo), *gasto_comum())
        .order_by(Transacao.valor_centavos, Transacao.data, Transacao.id)
        .limit(limite)
    )
    return [
        GastoLinha(
            data=t.data,
            valor_centavos=-t.valor_centavos,
            operacao=t.operacao,
            contraparte=t.contraparte,
            descricao=t.descricao,
        )
        for t in sessao.scalars(consulta)
    ]


def gastos_por_dia(sessao: Session, periodo: Periodo) -> list[DiaTotal]:
    """Quanto saiu em cada dia do período, do mais antigo ao mais novo.

    Mesma regra do 'saiu no mês': gastos mais a fatura que ainda conta (a escondida fica fora).
    """
    total = func.sum(-Transacao.valor_centavos)
    consulta = (
        select(Transacao.data, total)
        .where(*no_periodo(periodo), Transacao.valor_centavos < 0, not_(fatura_escondida()))
        .group_by(Transacao.data)
        .order_by(Transacao.data)
    )
    return [DiaTotal(data=dia, total_centavos=int(soma)) for dia, soma in sessao.execute(consulta)]


def _gastos_por_nome(sessao: Session, periodo: Periodo) -> list[NomeTotal]:
    """Total gasto por nome de pessoa ou loja (só lançamentos que têm nome)."""
    total = func.sum(-Transacao.valor_centavos)
    consulta = (
        select(Transacao.contraparte, total, func.count())
        .where(*no_periodo(periodo), *gasto_comum(), Transacao.contraparte.is_not(None))
        .group_by(Transacao.contraparte)
    )
    return [
        NomeTotal(nome=nome, total_centavos=int(soma), quantidade=quantidade)
        for nome, soma, quantidade in sessao.execute(consulta)
    ]


def _ordenar(nomes: list[NomeTotal]) -> list[NomeTotal]:
    """Maior total primeiro; em empate, ordem alfabética."""
    return sorted(nomes, key=lambda n: (-n.total_centavos, n.nome))


def maiores_contrapartes(sessao: Session, periodo: Periodo, limite: int = 5) -> list[NomeTotal]:
    """Com quem mais se gastou no período."""
    _conferir_limite(limite)
    return _ordenar(_gastos_por_nome(sessao, periodo))[:limite]


def palavras_normalizadas(texto: str) -> set[str]:
    """Palavras em minúsculas e sem acento: 'Açaí do Zé' -> {'acai', 'do', 'ze'}."""
    sem_acento = "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))
    return set(re.findall(r"[a-z0-9]+", sem_acento.casefold()))


def gastos_com(sessao: Session, quem: str, periodo: Periodo) -> GastosCom:
    """Quanto se gastou com quem tem TODAS as palavras de 'quem' no nome.

    'flavio' acha 'FLAVIO'; 'mercado' acha 'MERCADO BOM'; 'ana' NÃO acha 'ANALU'.
    A resposta lista os nomes que casaram, para o caso de mais de um.
    """
    procuradas = palavras_normalizadas(quem)
    if not procuradas:
        raise ConsultaVazia("Informe o nome a procurar.")
    achados = _ordenar([n for n in _gastos_por_nome(sessao, periodo) if procuradas <= palavras_normalizadas(n.nome)])
    return GastosCom(
        total_centavos=sum(n.total_centavos for n in achados),
        quantidade=sum(n.quantidade for n in achados),
        nomes=achados[:NOMES_NA_RESPOSTA],
    )
