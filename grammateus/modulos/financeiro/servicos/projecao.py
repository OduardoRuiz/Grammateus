"""Projeção dos próximos meses: gastos que cadastrei, fixos detectados, boletos e fatura do cartão.

Entram, mês a mês: (1) os gastos PONTUAIS cadastrados (numa data), (2) os MENSAIS cadastrados (todo mês, num dia;
em mês curto vale o último dia), (3) os FIXOS detectados (o dono tira o que a detecção errou; um fixo com o mesmo
nome de um mensal cadastrado não conta em dobro), (4) os BOLETOS a pagar (atrasado conta no mês de hoje) e (5) a
fatura do cartão. As parcelas do cartão NÃO somam (já estão na média das faturas): só mostram o peso. A fatura aberta é o que já foi comprado desde o último
fechamento; ela entra no mês em que FECHA. Nos meses seguintes entra uma ESTIMATIVA: a média das últimas faturas
fechadas que tiveram compras (se não houver, fica de fora). No mês de hoje só contam os gastos de hoje em diante
(o que já passou está no extrato). Só o código calcula; 'hoje' é parâmetro.
"""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.modelos import (
    TIPO_CARTAO,
    TIPO_CONTA,
    TIPO_MENSAL,
    TIPO_PONTUAL,
    Conta,
    GastoPlanejado,
    Transacao,
)
from grammateus.modulos.financeiro.servicos import boletos, parcelas
from grammateus.modulos.financeiro.servicos.consultas import (
    OPERACAO_FATURA,
    palavras_normalizadas,
    periodo_do_mes,
    resumo_do_periodo,
)
from grammateus.modulos.financeiro.esquemas import Periodo
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.modulos.financeiro.servicos.recorrentes import detectar_fixos
from grammateus.nucleo.erros import ErroDeNegocio

MESES_PROJETADOS = 6
FATURAS_NA_MEDIA = 3
MAX_DESCRICAO = 60
MAX_CADASTRADOS = 200


class GastoInvalido(ErroDeNegocio):
    """Gasto cadastrado com dado inválido (valor, data, dia ou texto)."""


class GastoNaoEncontrado(ErroDeNegocio):
    """Não existe gasto cadastrado com esse número."""

    status_http = 404


@dataclass(frozen=True)
class ItemProjetado:
    """Uma linha da projeção. `data` é None na estimativa da fatura."""

    origem: str  # pontual, mensal, fixo, boleto, fatura ou fatura_estimada
    descricao: str
    valor_centavos: int
    data: date | None


@dataclass(frozen=True)
class MesProjetado:
    ano: int
    mes: int
    itens: tuple[ItemProjetado, ...]
    parcelas_centavos: int = 0  # peso das parcelas do cartão (já dentro da fatura; não soma no total)
    previsto_centavos: int | None = None  # para comparar com o limite (só se há limite)
    sobra_centavos: int | None = None  # limite - previsto

    @property
    def total_centavos(self) -> int:
        return sum(i.valor_centavos for i in self.itens)


@dataclass(frozen=True)
class FaturaAberta:
    """O que já foi comprado no cartão desde o último fechamento."""

    ultimo_fechamento: date
    fecha_em: date
    gasto_ate_hoje_centavos: int


@dataclass(frozen=True)
class Projecao:
    fatura_aberta: FaturaAberta
    media_das_faturas_centavos: int | None
    meses: tuple[MesProjetado, ...]
    limite_centavos: int | None = None


def _somar_meses(ano: int, mes: int, n: int) -> tuple[int, int]:
    indice = ano * 12 + (mes - 1) + n
    return indice // 12, indice % 12 + 1


def _dia_no_mes(ano: int, mes: int, dia: int) -> date:
    """O dia pedido, ou o último do mês se ele for mais curto (31 em abril vira 30)."""
    return date(ano, mes, min(dia, calendar.monthrange(ano, mes)[1]))


def _fechamento_em(ano: int, mes: int, n: int, dia: int) -> date:
    a, m = _somar_meses(ano, mes, n)
    return date(a, m, dia)


def _compras_do_cartao(sessao: Session, inicio: date, fim: date) -> tuple[int, int]:
    """(total, quantidade) de compras do cartão entre as datas (estorno abate)."""
    linha = sessao.execute(
        select(func.coalesce(func.sum(-Transacao.valor_centavos), 0), func.count())
        .join(Conta, Conta.id == Transacao.conta_id)
        .where(Conta.tipo == TIPO_CARTAO, Transacao.data >= inicio, Transacao.data <= fim)
    ).one()
    return int(linha[0]), int(linha[1])


def fatura_aberta(sessao: Session, hoje: date, dia_fechamento: int) -> FaturaAberta:
    """A fatura em aberto: compras desde o último fechamento (depois dele) até hoje."""
    if hoje.day <= dia_fechamento:
        fecha_em = date(hoje.year, hoje.month, dia_fechamento)
        ultimo = _fechamento_em(hoje.year, hoje.month, -1, dia_fechamento)
    else:
        ultimo = date(hoje.year, hoje.month, dia_fechamento)
        fecha_em = _fechamento_em(hoje.year, hoje.month, 1, dia_fechamento)
    total, _ = _compras_do_cartao(sessao, ultimo + timedelta(days=1), hoje)
    return FaturaAberta(ultimo, fecha_em, total)


def fatura_fechada_a_pagar(sessao: Session, hoje: date, dia_fechamento: int) -> int:
    """A fatura que já fechou e ainda não foi paga (centavos; 0 se não há ou se a 'FATURA PAGA' já apareceu).

    A fatura fechada vence uns dias depois do fechamento; se existe uma 'FATURA PAGA' na conta depois do último
    fechamento, consideramos que ela foi paga.
    """
    aberta = fatura_aberta(sessao, hoje, dia_fechamento)
    anterior = _fechamento_em(aberta.ultimo_fechamento.year, aberta.ultimo_fechamento.month, -1, dia_fechamento)
    total, _ = _compras_do_cartao(sessao, anterior + timedelta(days=1), aberta.ultimo_fechamento)
    if total <= 0:
        return 0
    paga = sessao.scalar(
        select(func.count())
        .select_from(Transacao)
        .join(Conta, Conta.id == Transacao.conta_id)
        .where(
            Conta.tipo == TIPO_CONTA,
            Transacao.operacao == OPERACAO_FATURA,
            Transacao.data > aberta.ultimo_fechamento,
        )
    )
    return 0 if paga else total


def media_das_faturas(sessao: Session, aberta: FaturaAberta, dia_fechamento: int) -> int | None:
    """Média das últimas faturas já fechadas que tiveram compras (None se nenhuma)."""
    totais = []
    fim = aberta.ultimo_fechamento
    for _ in range(FATURAS_NA_MEDIA):
        inicio = _fechamento_em(fim.year, fim.month, -1, dia_fechamento) + timedelta(days=1)
        total, quantidade = _compras_do_cartao(sessao, inicio, fim)
        if quantidade:
            totais.append(total)
        fim = inicio - timedelta(days=1)
    return sum(totais) // len(totais) if totais else None


def cadastrados(sessao: Session) -> list[GastoPlanejado]:
    """Todos os gastos cadastrados: mensais primeiro, depois pontuais por data."""
    todos = list(sessao.scalars(select(GastoPlanejado)))
    return sorted(todos, key=lambda g: (g.tipo != TIPO_MENSAL, g.data or date.min, g.dia_do_mes or 0, g.id))


def cadastrar(
    sessao: Session,
    descricao: str,
    valor_centavos: int,
    tipo: str,
    hoje: date,
    data: date | None = None,
    dia_do_mes: int | None = None,
) -> GastoPlanejado:
    """Cadastra um gasto. A descrição deve vir já anonimizada. GRAVA; quem chama faz o commit."""
    descricao = " ".join(descricao.split())
    if not 1 <= len(descricao) <= MAX_DESCRICAO:
        raise GastoInvalido(f"A descrição precisa ter de 1 a {MAX_DESCRICAO} caracteres.")
    if not 1 <= valor_centavos <= LIMITE_MAXIMO_CENTAVOS:
        raise GastoInvalido("O valor precisa ficar entre R$ 0,01 e R$ 1.000.000,00.")
    if tipo == TIPO_PONTUAL:
        if data is None or dia_do_mes is not None:
            raise GastoInvalido("Gasto pontual: informe só a data.")
        if data < hoje:
            raise GastoInvalido("A data já passou. Informe de hoje em diante.")
    elif tipo == TIPO_MENSAL:
        if dia_do_mes is None or data is not None:
            raise GastoInvalido("Gasto mensal: informe só o dia do mês.")
        if not 1 <= dia_do_mes <= 31:
            raise GastoInvalido("O dia do mês precisa ser de 1 a 31.")
    else:
        raise GastoInvalido("Tipo desconhecido.")
    if sessao.scalar(select(func.count()).select_from(GastoPlanejado)) >= MAX_CADASTRADOS:
        raise GastoInvalido(f"Limite de {MAX_CADASTRADOS} gastos cadastrados. Apague algum.")
    gasto = GastoPlanejado(descricao=descricao, valor_centavos=valor_centavos, tipo=tipo, data=data, dia_do_mes=dia_do_mes)
    sessao.add(gasto)
    sessao.flush()
    return gasto


def apagar(sessao: Session, gasto_id: int) -> None:
    """Apaga um gasto cadastrado. GRAVA; quem chama faz o commit."""
    gasto = sessao.get(GastoPlanejado, gasto_id)
    if gasto is None:
        raise GastoNaoEncontrado("Gasto não encontrado.")
    sessao.delete(gasto)
    sessao.flush()


def _fixos_do_mes(fixos, mensais: set[frozenset[str]], ano: int, mes: int, hoje: date) -> list[ItemProjetado]:
    """Fixos detectados que cabem no mês: no mês de hoje só os que ainda faltam pagar."""
    itens = []
    for f in fixos:
        if f.nome == OPERACAO_FATURA or frozenset(palavras_normalizadas(f.nome)) in mensais:
            continue
        quando = _dia_no_mes(ano, mes, f.dia_tipico)
        if (ano, mes) == (hoje.year, hoje.month):
            if not f.pendente:
                continue
            quando = max(quando, hoje)
        itens.append(ItemProjetado("fixo", f.nome, f.valor_esperado_centavos, quando))
    return itens


def _boletos_do_mes(abertos, ano: int, mes: int, hoje: date) -> list[ItemProjetado]:
    """Boletos a pagar no mês; os atrasados contam no mês de hoje."""
    itens = []
    for b in abertos:
        atrasado = b.vencimento < hoje
        if (ano, mes) == ((hoje.year, hoje.month) if atrasado else (b.vencimento.year, b.vencimento.month)):
            itens.append(ItemProjetado("boleto", ("ATRASADO: " if atrasado else "") + b.descricao, b.valor_centavos, b.vencimento))
    return itens


def _previsto_para_o_limite(sessao: Session, hoje: date, mes: MesProjetado, media: int | None) -> int:
    """Quanto o mês deve pesar para o limite: fora o cartão, mais o já gasto (mês de hoje) ou a média das faturas."""
    sem_cartao = sum(i.valor_centavos for i in mes.itens if i.origem not in ("fatura", "fatura_estimada"))
    if (mes.ano, mes.mes) == (hoje.year, hoje.month):
        ate_hoje = periodo_do_mes(hoje.year, hoje.month)
        return sem_cartao + resumo_do_periodo(sessao, Periodo(inicio=ate_hoje.inicio, fim=hoje)).saiu_total_centavos
    return sem_cartao + (media or 0)


def projetar(
    sessao: Session, hoje: date, dia_fechamento: int, meses: int = MESES_PROJETADOS, limite_centavos: int | None = None
) -> Projecao:
    """Projeta o mês de hoje e os seguintes (`meses` no total). Com limite, diz quanto sobra em cada mês."""
    aberta = fatura_aberta(sessao, hoje, dia_fechamento)
    media = media_das_faturas(sessao, aberta, dia_fechamento)
    gastos = cadastrados(sessao)
    mensais = {frozenset(palavras_normalizadas(g.descricao)) for g in gastos if g.tipo == TIPO_MENSAL}
    fixos = detectar_fixos(sessao, hoje)
    abertos = boletos.a_pagar(sessao)
    pesos = parcelas.peso_por_mes(parcelas.em_andamento(sessao), meses + 1)
    resultado = []
    for n in range(meses):
        ano, mes = _somar_meses(hoje.year, hoje.month, n)
        itens: list[ItemProjetado] = []
        for g in gastos:
            if g.tipo == TIPO_PONTUAL and g.data and (g.data.year, g.data.month) == (ano, mes) and g.data >= hoje:
                itens.append(ItemProjetado(TIPO_PONTUAL, g.descricao, g.valor_centavos, g.data))
            elif g.tipo == TIPO_MENSAL and g.dia_do_mes:
                quando = _dia_no_mes(ano, mes, g.dia_do_mes)
                if quando >= hoje:
                    itens.append(ItemProjetado(TIPO_MENSAL, g.descricao, g.valor_centavos, quando))
        itens += _fixos_do_mes(fixos, mensais, ano, mes, hoje)
        itens += _boletos_do_mes(abertos, ano, mes, hoje)
        fecha = (aberta.fecha_em.year, aberta.fecha_em.month)
        if (ano, mes) == fecha:
            itens.append(ItemProjetado("fatura", "Fatura do cartão (aberta)", aberta.gasto_ate_hoje_centavos, aberta.fecha_em))
        elif (ano, mes) > fecha and media is not None:
            itens.append(ItemProjetado("fatura_estimada", "Fatura do cartão (estimativa)", media, None))
        itens.sort(key=lambda i: (i.data or date.max, i.descricao))
        indice = (ano * 12 + mes) - (fecha[0] * 12 + fecha[1])  # 0 = mês em que a fatura aberta fecha
        peso = pesos[indice] if 0 <= indice < len(pesos) else 0
        mes_projetado = MesProjetado(ano, mes, tuple(itens), parcelas_centavos=peso)
        if limite_centavos is not None:
            previsto = _previsto_para_o_limite(sessao, hoje, mes_projetado, media)
            mes_projetado = MesProjetado(
                ano, mes, tuple(itens), peso, previsto_centavos=previsto, sobra_centavos=limite_centavos - previsto
            )
        resultado.append(mes_projetado)
    return Projecao(aberta, media, tuple(resultado), limite_centavos)
