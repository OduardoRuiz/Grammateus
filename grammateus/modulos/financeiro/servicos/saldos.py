"""Saldo das contas e conciliação com o banco, como num sistema financeiro.

Ideia: o dono informa o saldo de ABERTURA de uma conta (o saldo no fim de um dia). O saldo de qualquer data
depois disso é: abertura + lançamentos do extrato + lançamentos manuais. De tempos em tempos o dono CONCILIA:
informa o saldo que o banco mostra num dia e o app compara com o que calculou. A diferença vira um lançamento
de AJUSTE (nunca se reescreve o passado) e a conciliação fica no histórico. Só a mais recente pode ser desfeita.

Só contas correntes têm saldo. O cartão não tem: o dinheiro sai da conta quando a fatura é paga (a linha
"FATURA PAGA" do extrato), então ela entra aqui como saída, sem contar como gasto nas estatísticas.
Lançamentos manuais e ajustes mexem no saldo, mas NÃO entram nas estatísticas de gasto.
"Hoje" é sempre parâmetro. Quem chama faz o commit. Os textos já chegam anonimizados.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.modelos import (
    TIPO_CONTA,
    Conciliacao,
    Conta,
    LancamentoManual,
    SaldoAbertura,
    SaldoDoBanco,
    Transacao,
)
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.nucleo.erros import ErroDeNegocio

MAX_MOTIVO = 60
MAX_LINHAS_DO_EXTRATO = 500
MAX_DIAS_DO_EXTRATO = 366
DIAS_PARA_AVISAR = 14  # sem conciliar há mais que isso, a tela avisa
MOTIVO_DO_AJUSTE = "Ajuste de conciliação"
ORIGEM_MANUAL = "manual"
ORIGEM_AJUSTE = "ajuste"

Tipo = Literal["entrada", "retirada"]


class ContaNaoEncontrada(ErroDeNegocio):
    """Não existe conta corrente com esse apelido."""

    status_http = 404


class SaldoInvalido(ErroDeNegocio):
    """Valor, data ou texto inválido num saldo ou lançamento."""


class AberturaNaoDefinida(ErroDeNegocio):
    """A conta ainda não tem saldo de abertura."""


class PeriodoConciliado(ErroDeNegocio):
    """O dia já foi fechado por uma conciliação: desfaça a última para mexer nele."""


class ConciliacaoMudou(ErroDeNegocio):
    """O saldo calculado mudou entre a prévia e a confirmação: refazer a prévia."""

    status_http = 409


class SemConciliacao(ErroDeNegocio):
    """Não há conciliação para desfazer."""


class LancamentoNaoEncontrado(ErroDeNegocio):
    """Não existe lançamento manual com esse número."""

    status_http = 404


@dataclass(frozen=True)
class Previa:
    """O que a tela mostra antes de gravar a conciliação."""

    conta: str
    data: date
    saldo_banco_centavos: int
    saldo_calculado_centavos: int
    diferenca_centavos: int  # banco - calculado
    desde: date  # início do trecho conferido (abertura ou última conciliação)
    lancamentos_no_trecho: int
    entradas_no_trecho_centavos: int
    saidas_no_trecho_centavos: int


@dataclass(frozen=True)
class SituacaoDaConta:
    """O resumo de uma conta para a tela."""

    conta: str
    abertura_data: date | None
    abertura_centavos: int | None
    saldo_centavos: int | None  # até hoje
    ultima_data: date | None
    ultima_banco_centavos: int | None
    ultima_diferenca_centavos: int | None
    dias_sem_conciliar: int | None
    divergencia_centavos: int  # 0 = o passado conciliado continua batendo
    ajustes_repetidos: bool
    sugestao_data: date | None
    sugestao_centavos: int | None


@dataclass(frozen=True)
class LinhaDoExtrato:
    data: date
    descricao: str
    valor_centavos: int
    origem: str  # extrato, manual ou ajuste
    id_manual: int | None
    saldo_apos_centavos: int


@dataclass(frozen=True)
class ExtratoDaConta:
    conta: str
    inicio: date
    fim: date
    saldo_inicial_centavos: int
    entradas_centavos: int
    saidas_centavos: int
    ajustes_centavos: int  # ajustes de conciliação (fora de entradas e saídas)
    saldo_final_centavos: int
    linhas: tuple[LinhaDoExtrato, ...]
    cortado: bool


def _validar_saldo(centavos: int) -> None:
    if not -LIMITE_MAXIMO_CENTAVOS <= centavos <= LIMITE_MAXIMO_CENTAVOS:
        raise SaldoInvalido("O saldo precisa ficar entre -R$ 1.000.000,00 e R$ 1.000.000,00.")


def contas_correntes(sessao: Session) -> list[Conta]:
    """As contas correntes (sem cartão), em ordem de apelido."""
    return list(sessao.scalars(select(Conta).where(Conta.tipo == TIPO_CONTA).order_by(Conta.rotulo)))


def _conta(sessao: Session, rotulo: str) -> Conta:
    conta = sessao.scalar(select(Conta).where(Conta.rotulo == rotulo, Conta.tipo == TIPO_CONTA))
    if conta is None:
        raise ContaNaoEncontrada("Conta não encontrada.")
    return conta


def _abertura(sessao: Session, conta_id: int) -> SaldoAbertura | None:
    return sessao.scalar(select(SaldoAbertura).where(SaldoAbertura.conta_id == conta_id))


def _abertura_obrigatoria(sessao: Session, conta: Conta) -> SaldoAbertura:
    abertura = _abertura(sessao, conta.id)
    if abertura is None:
        raise AberturaNaoDefinida("Informe primeiro o saldo de abertura desta conta.")
    return abertura


def ultima_conciliacao(sessao: Session, conta_id: int) -> Conciliacao | None:
    """A conciliação ativa mais recente da conta (as desfeitas não contam)."""
    return sessao.scalar(
        select(Conciliacao)
        .where(Conciliacao.conta_id == conta_id, Conciliacao.desfeita_em.is_(None))
        .order_by(Conciliacao.id.desc())
        .limit(1)
    )


def _soma(sessao: Session, conta_id: int, depois_de: date, ate: date) -> int:
    """Extrato + lançamentos manuais com data depois de `depois_de` e até `ate` (inclusive)."""
    do_extrato = sessao.scalar(
        select(func.coalesce(func.sum(Transacao.valor_centavos), 0)).where(
            Transacao.conta_id == conta_id, Transacao.data > depois_de, Transacao.data <= ate
        )
    )
    manuais = sessao.scalar(
        select(func.coalesce(func.sum(LancamentoManual.valor_centavos), 0)).where(
            LancamentoManual.conta_id == conta_id, LancamentoManual.data > depois_de, LancamentoManual.data <= ate
        )
    )
    return int(do_extrato) + int(manuais)


def _saldo_em(sessao: Session, conta_id: int, abertura: SaldoAbertura, ate: date) -> int:
    return abertura.saldo_centavos + _soma(sessao, conta_id, abertura.data, ate)


def saldo_em(sessao: Session, rotulo: str, ate: date) -> int | None:
    """O saldo da conta no fim do dia `ate`. None se não há abertura ou a data é anterior a ela."""
    conta = _conta(sessao, rotulo)
    abertura = _abertura(sessao, conta.id)
    if abertura is None or ate < abertura.data:
        return None
    return _saldo_em(sessao, conta.id, abertura, ate)


def saldo_total_em(sessao: Session, ate: date) -> int | None:
    """A soma dos saldos de todas as contas que têm abertura (None se nenhuma tem)."""
    total = None
    for conta in contas_correntes(sessao):
        abertura = _abertura(sessao, conta.id)
        if abertura is not None and ate >= abertura.data:
            total = (total or 0) + _saldo_em(sessao, conta.id, abertura, ate)
    return total


def definir_abertura(sessao: Session, rotulo: str, data: date, saldo_centavos: int, hoje: date) -> SaldoAbertura:
    """Define (ou troca) o saldo de abertura. Só enquanto não há conciliação ativa. GRAVA."""
    conta = _conta(sessao, rotulo)
    _validar_saldo(saldo_centavos)
    if data > hoje:
        raise SaldoInvalido("A data do saldo não pode ser no futuro.")
    if ultima_conciliacao(sessao, conta.id) is not None:
        raise PeriodoConciliado("Desfaça as conciliações antes de trocar o saldo de abertura.")
    abertura = _abertura(sessao, conta.id)
    if abertura is None:
        abertura = SaldoAbertura(conta_id=conta.id, data=data, saldo_centavos=saldo_centavos)
        sessao.add(abertura)
    else:
        abertura.data = data
        abertura.saldo_centavos = saldo_centavos
    sessao.flush()
    return abertura


def _piso(sessao: Session, conta: Conta, abertura: SaldoAbertura) -> date:
    """O último dia já fechado: a conciliação mais recente ou, se não há, a abertura."""
    ultima = ultima_conciliacao(sessao, conta.id)
    return ultima.data if ultima is not None else abertura.data


def previa_conciliacao(
    sessao: Session, rotulo: str, data: date, saldo_banco_centavos: int, hoje: date
) -> Previa:
    """Compara o saldo do banco com o calculado. Só LÊ."""
    conta = _conta(sessao, rotulo)
    abertura = _abertura_obrigatoria(sessao, conta)
    _validar_saldo(saldo_banco_centavos)
    if data > hoje:
        raise SaldoInvalido("A data da conciliação não pode ser no futuro.")
    desde = _piso(sessao, conta, abertura)
    if data <= abertura.data:
        raise SaldoInvalido("A data precisa ser depois do saldo de abertura.")
    if data < desde:
        raise PeriodoConciliado("Esta data é anterior à última conciliação. Desfaça a última para conferir antes dela.")
    calculado = _saldo_em(sessao, conta.id, abertura, data)
    entradas, saidas, quantidade = _movimento(sessao, conta.id, desde, data)
    return Previa(
        conta=rotulo,
        data=data,
        saldo_banco_centavos=saldo_banco_centavos,
        saldo_calculado_centavos=calculado,
        diferenca_centavos=saldo_banco_centavos - calculado,
        desde=desde,
        lancamentos_no_trecho=quantidade,
        entradas_no_trecho_centavos=entradas,
        saidas_no_trecho_centavos=saidas,
    )


def _movimento(sessao: Session, conta_id: int, depois_de: date, ate: date) -> tuple[int, int, int]:
    """(entradas, saídas, quantidade) entre as datas (exclui `depois_de`, inclui `ate`)."""
    entradas = saidas = quantidade = 0
    for modelo in (Transacao, LancamentoManual):
        for valor in sessao.scalars(
            select(modelo.valor_centavos).where(modelo.conta_id == conta_id, modelo.data > depois_de, modelo.data <= ate)
        ):
            quantidade += 1
            if valor >= 0:
                entradas += valor
            else:
                saidas += -valor
    return entradas, saidas, quantidade


def conciliar(
    sessao: Session, rotulo: str, data: date, saldo_banco_centavos: int, saldo_calculado_visto_centavos: int, hoje: date
) -> Conciliacao:
    """Grava a conciliação. Se há diferença, cria o lançamento de AJUSTE. GRAVA.

    `saldo_calculado_visto_centavos` é o que a prévia mostrou: se mudou, recusa (409) para o dono ver de novo.
    """
    previa = previa_conciliacao(sessao, rotulo, data, saldo_banco_centavos, hoje)
    if previa.saldo_calculado_centavos != saldo_calculado_visto_centavos:
        raise ConciliacaoMudou("O saldo calculado mudou desde a prévia. Confira de novo.")
    conta = _conta(sessao, rotulo)
    conciliacao = Conciliacao(
        conta_id=conta.id,
        data=data,
        saldo_banco_centavos=saldo_banco_centavos,
        saldo_calculado_centavos=previa.saldo_calculado_centavos,
        diferenca_centavos=previa.diferenca_centavos,
        criada_em=hoje,
    )
    sessao.add(conciliacao)
    sessao.flush()
    if previa.diferenca_centavos != 0:
        sessao.add(
            LancamentoManual(
                conta_id=conta.id,
                data=data,
                valor_centavos=previa.diferenca_centavos,
                motivo=MOTIVO_DO_AJUSTE,
                origem=ORIGEM_AJUSTE,
                conciliacao_id=conciliacao.id,
            )
        )
        sessao.flush()
    return conciliacao


def desfazer_ultima(sessao: Session, rotulo: str, hoje: date) -> Conciliacao:
    """Desfaz SÓ a conciliação mais recente: remove o ajuste dela e marca como desfeita (fica no histórico). GRAVA."""
    conta = _conta(sessao, rotulo)
    ultima = ultima_conciliacao(sessao, conta.id)
    if ultima is None:
        raise SemConciliacao("Não há conciliação para desfazer.")
    for ajuste in sessao.scalars(select(LancamentoManual).where(LancamentoManual.conciliacao_id == ultima.id)):
        sessao.delete(ajuste)
    ultima.desfeita_em = hoje
    sessao.flush()
    return ultima


def lancar_manual(
    sessao: Session, rotulo: str, data: date, tipo: Tipo, valor_centavos: int, motivo: str, hoje: date
) -> LancamentoManual:
    """Entrada ou retirada lançada à mão (ex.: dinheiro vivo). Só depois do último dia conciliado. GRAVA."""
    conta = _conta(sessao, rotulo)
    abertura = _abertura_obrigatoria(sessao, conta)
    motivo = " ".join(motivo.split())
    if not 1 <= len(motivo) <= MAX_MOTIVO:
        raise SaldoInvalido(f"O motivo precisa ter de 1 a {MAX_MOTIVO} caracteres.")
    if tipo not in ("entrada", "retirada"):
        raise SaldoInvalido("O tipo precisa ser entrada ou retirada.")
    if not 1 <= valor_centavos <= LIMITE_MAXIMO_CENTAVOS:
        raise SaldoInvalido("O valor precisa ficar entre R$ 0,01 e R$ 1.000.000,00.")
    if data > hoje:
        raise SaldoInvalido("A data não pode ser no futuro.")
    if data <= _piso(sessao, conta, abertura):
        raise PeriodoConciliado("Este dia já está fechado (abertura ou conciliação). Use uma data posterior.")
    lancamento = LancamentoManual(
        conta_id=conta.id,
        data=data,
        valor_centavos=valor_centavos if tipo == "entrada" else -valor_centavos,
        motivo=motivo,
        origem=ORIGEM_MANUAL,
    )
    sessao.add(lancamento)
    sessao.flush()
    return lancamento


def apagar_manual(sessao: Session, lancamento_id: int) -> None:
    """Apaga um lançamento manual ainda não fechado por conciliação. Ajustes só saem desfazendo a conciliação. GRAVA."""
    lancamento = sessao.get(LancamentoManual, lancamento_id)
    if lancamento is None:
        raise LancamentoNaoEncontrado("Lançamento não encontrado.")
    if lancamento.origem != ORIGEM_MANUAL:
        raise PeriodoConciliado("O ajuste de uma conciliação só sai desfazendo a conciliação.")
    conta = sessao.get(Conta, lancamento.conta_id)
    abertura = _abertura(sessao, lancamento.conta_id)
    piso = _piso(sessao, conta, abertura) if abertura is not None and conta is not None else None
    if piso is not None and lancamento.data <= piso:
        raise PeriodoConciliado("Este dia já está fechado por uma conciliação. Desfaça a última para mexer nele.")
    sessao.delete(lancamento)
    sessao.flush()


def situacao(sessao: Session, conta: Conta, hoje: date) -> SituacaoDaConta:
    """Saldo atual, última conciliação e alertas de uma conta."""
    abertura = _abertura(sessao, conta.id)
    ultima = ultima_conciliacao(sessao, conta.id)
    saldo = None
    divergencia = 0
    if abertura is not None and hoje >= abertura.data:
        saldo = _saldo_em(sessao, conta.id, abertura, hoje)
        if ultima is not None:
            divergencia = _saldo_em(sessao, conta.id, abertura, ultima.data) - ultima.saldo_banco_centavos
    recentes = list(
        sessao.scalars(
            select(Conciliacao)
            .where(Conciliacao.conta_id == conta.id, Conciliacao.desfeita_em.is_(None))
            .order_by(Conciliacao.id.desc())
            .limit(3)
        )
    )
    repetidos = sum(1 for c in recentes if c.diferenca_centavos != 0) >= 2
    marco = ultima.data if ultima is not None else (abertura.data if abertura is not None else None)
    sugestao = None
    if marco is not None:
        sugestao = sessao.scalar(
            select(SaldoDoBanco)
            .where(SaldoDoBanco.conta_id == conta.id, SaldoDoBanco.data > marco, SaldoDoBanco.data <= hoje)
            .order_by(SaldoDoBanco.data.desc())
            .limit(1)
        )
    return SituacaoDaConta(
        conta=conta.rotulo,
        abertura_data=abertura.data if abertura else None,
        abertura_centavos=abertura.saldo_centavos if abertura else None,
        saldo_centavos=saldo,
        ultima_data=ultima.data if ultima else None,
        ultima_banco_centavos=ultima.saldo_banco_centavos if ultima else None,
        ultima_diferenca_centavos=ultima.diferenca_centavos if ultima else None,
        dias_sem_conciliar=(hoje - marco).days if marco is not None else None,
        divergencia_centavos=divergencia,
        ajustes_repetidos=repetidos,
        sugestao_data=sugestao.data if sugestao else None,
        sugestao_centavos=sugestao.saldo_centavos if sugestao else None,
    )


def situacoes(sessao: Session, hoje: date) -> list[SituacaoDaConta]:
    """A situação de cada conta corrente."""
    return [situacao(sessao, c, hoje) for c in contas_correntes(sessao)]


def historico_de_conciliacoes(sessao: Session, rotulo: str, limite: int = 10) -> list[Conciliacao]:
    """As últimas conciliações (inclusive as desfeitas), da mais nova para a mais velha."""
    conta = _conta(sessao, rotulo)
    return list(
        sessao.scalars(
            select(Conciliacao).where(Conciliacao.conta_id == conta.id).order_by(Conciliacao.id.desc()).limit(limite)
        )
    )


def extrato(sessao: Session, rotulo: str, inicio: date, fim: date) -> ExtratoDaConta:
    """Extrato com saldo corrido e o fluxo de caixa do período (entradas, saídas, saldo inicial e final)."""
    conta = _conta(sessao, rotulo)
    abertura = _abertura_obrigatoria(sessao, conta)
    if fim < inicio:
        raise SaldoInvalido("O fim do período é antes do início.")
    if (fim - inicio).days > MAX_DIAS_DO_EXTRATO:
        raise SaldoInvalido(f"O período do extrato pode ter no máximo {MAX_DIAS_DO_EXTRATO} dias.")
    inicio = max(inicio, abertura.data + timedelta(days=1))
    if fim < inicio:
        raise SaldoInvalido("O período é anterior ao saldo de abertura.")
    saldo_inicial = _saldo_em(sessao, conta.id, abertura, inicio - timedelta(days=1))
    bruto: list[tuple[date, int, int, str, str, int | None, int]] = []  # data, ordem, id, descricao, origem, manual, valor
    for t in sessao.scalars(
        select(Transacao).where(Transacao.conta_id == conta.id, Transacao.data >= inicio, Transacao.data <= fim)
    ):
        bruto.append((t.data, 0, t.id, t.descricao, "extrato", None, t.valor_centavos))
    for m in sessao.scalars(
        select(LancamentoManual).where(
            LancamentoManual.conta_id == conta.id, LancamentoManual.data >= inicio, LancamentoManual.data <= fim
        )
    ):
        bruto.append((m.data, 1, m.id, m.motivo, m.origem, m.id, m.valor_centavos))
    bruto.sort(key=lambda x: (x[0], x[1], x[2]))
    saldo = saldo_inicial
    entradas = saidas = ajustes = 0
    linhas: list[LinhaDoExtrato] = []
    for data, _ordem, _id, descricao, origem, id_manual, valor in bruto:
        saldo += valor
        if origem == ORIGEM_AJUSTE:
            ajustes += valor
        else:
            entradas += valor if valor > 0 else 0
            saidas += -valor if valor < 0 else 0
        linhas.append(LinhaDoExtrato(data, descricao, valor, origem, id_manual, saldo))
    cortado = len(linhas) > MAX_LINHAS_DO_EXTRATO
    return ExtratoDaConta(
        conta=rotulo,
        inicio=inicio,
        fim=fim,
        saldo_inicial_centavos=saldo_inicial,
        entradas_centavos=entradas,
        saidas_centavos=saidas,
        ajustes_centavos=ajustes,
        saldo_final_centavos=saldo,
        linhas=tuple(linhas[-MAX_LINHAS_DO_EXTRATO:]),
        cortado=cortado,
    )
