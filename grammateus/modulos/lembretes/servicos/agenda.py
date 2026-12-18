"""Regra dos lembretes: criar, listar, cancelar, confirmar e disparar os avisos devidos.

'Agora' é sempre parâmetro (nunca datetime.now() aqui dentro). Quem chama faz o commit,
exceto em 'disparar_devidos', que grava depois de cada aviso enviado com sucesso: se o envio
falhar, o estado não muda e o aviso sai na próxima tentativa (nunca se perde em silêncio).
"""

import re
import unicodedata
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.lembretes.modelos import ATIVO, CANCELADO, CONCLUIDO, EXPIRADO, Lembrete
from grammateus.nucleo.erros import ErroDeNegocio

MAX_TEXTO = 80
MAX_ATIVOS = 50
INTERVALO_COBRANCA = timedelta(minutes=30)  # de quanto em quanto tempo cobra o "feito"
MAX_AVISOS = 3  # avisos por rodada antes de desistir


class LembreteInvalido(ErroDeNegocio):
    """Texto ou horário que não dá para agendar."""


class LembreteNaoEncontrado(ErroDeNegocio):
    """Não existe lembrete ativo com esse número."""

    status_http = 404


class LimiteDeLembretes(ErroDeNegocio):
    """Já há lembretes ativos demais."""


class NadaAguardando(ErroDeNegocio):
    """Não há nenhuma confirmação pendente."""


class ConfirmacaoAmbigua(ErroDeNegocio):
    """Há mais de uma confirmação pendente e não deu para saber qual."""


def criar(
    sessao: Session,
    texto: str,
    quando: datetime,
    agora: datetime,
    repete_diario: bool = False,
    exige_confirmacao: bool = False,
) -> Lembrete:
    """Agenda um aviso. O texto deve vir já anonimizado."""
    texto = " ".join(texto.split())
    if not texto or len(texto) > MAX_TEXTO:
        raise LembreteInvalido(f"O texto precisa ter de 1 a {MAX_TEXTO} caracteres.")
    if quando <= agora:
        raise LembreteInvalido("Esse horário já passou.")
    ativos = sessao.scalar(select(func.count()).select_from(Lembrete).where(Lembrete.estado == ATIVO))
    if (ativos or 0) >= MAX_ATIVOS:
        raise LimiteDeLembretes(f"Já existem {MAX_ATIVOS} lembretes ativos. Cancele algum antes.")
    lembrete = Lembrete(
        texto=texto,
        base_em=quando,
        proximo_em=quando,
        repete_diario=repete_diario,
        exige_confirmacao=exige_confirmacao,
    )
    sessao.add(lembrete)
    sessao.flush()
    return lembrete


def editar(
    sessao: Session,
    numero: int,
    texto: str,
    quando: datetime,
    agora: datetime,
    repete_diario: bool,
    exige_confirmacao: bool,
) -> Lembrete:
    """Troca texto, horário e opções de um lembrete ativo. O texto deve vir já anonimizado. GRAVA.

    O horário novo recomeça a contagem de avisos (e deixa de esperar o 'feito' de antes).
    """
    lembrete = sessao.get(Lembrete, numero)
    if lembrete is None or lembrete.estado != ATIVO:
        raise LembreteNaoEncontrado("Não achei um lembrete ativo com esse número.")
    texto = " ".join(texto.split())
    if not texto or len(texto) > MAX_TEXTO:
        raise LembreteInvalido(f"O texto precisa ter de 1 a {MAX_TEXTO} caracteres.")
    if quando <= agora:
        raise LembreteInvalido("Esse horário já passou.")
    lembrete.texto = texto
    lembrete.base_em = lembrete.proximo_em = quando
    lembrete.repete_diario = repete_diario
    lembrete.exige_confirmacao = exige_confirmacao
    lembrete.aguardando = False
    lembrete.avisos = 0
    sessao.flush()
    return lembrete


def listar(sessao: Session) -> list[Lembrete]:
    """Lembretes ativos, do mais próximo para o mais distante."""
    consulta = select(Lembrete).where(Lembrete.estado == ATIVO).order_by(Lembrete.proximo_em, Lembrete.id)
    return list(sessao.scalars(consulta))


def cancelar(sessao: Session, numero: int) -> Lembrete:
    """Cancela um lembrete ativo."""
    lembrete = sessao.get(Lembrete, numero)
    if lembrete is None or lembrete.estado != ATIVO:
        raise LembreteNaoEncontrado("Não achei um lembrete ativo com esse número.")
    lembrete.estado = CANCELADO
    lembrete.aguardando = False
    return lembrete


def achar_por_trecho(sessao: Session, trecho: str) -> Lembrete:
    """O único lembrete ativo cujo texto contém todas as palavras do trecho (a IA nunca usa número)."""
    palavras = _palavras(trecho)
    if not palavras:
        raise LembreteNaoEncontrado("Diga uma palavra do lembrete (com pelo menos 3 letras).")
    achados = [x for x in listar(sessao) if palavras <= _palavras(x.texto)]
    if not achados:
        raise LembreteNaoEncontrado("Não achei lembrete ativo com essas palavras.")
    if len(achados) > 1:
        raise ConfirmacaoAmbigua(f"Há {len(achados)} lembretes com essas palavras. Peça uma palavra que os diferencie.")
    return achados[0]


def proxima_ocorrencia(base: datetime, agora: datetime) -> datetime:
    """Próxima vez, depois de 'agora', no mesmo horário de 'base' (de dia em dia)."""
    candidato = base + timedelta(days=max(0, (agora - base).days))
    while candidato <= agora:
        candidato += timedelta(days=1)
    return candidato


def _palavras(texto: str) -> set[str]:
    sem_acento = unicodedata.normalize("NFKD", texto.lower()).encode("ascii", "ignore").decode()
    return {p for p in re.findall(r"[a-z0-9]+", sem_acento) if len(p) >= 3}


def aguardando(sessao: Session) -> list[Lembrete]:
    """Lembretes que já avisaram e esperam o dono confirmar."""
    consulta = select(Lembrete).where(Lembrete.estado == ATIVO, Lembrete.aguardando.is_(True)).order_by(Lembrete.id)
    return list(sessao.scalars(consulta))


def confirmar(sessao: Session, agora: datetime, numero: int | None = None, dica: str = "") -> Lembrete:
    """O dono disse que fez. Sem número: serve se só há um pendente ou se a 'dica' aponta um só."""
    pendentes = aguardando(sessao)
    if not pendentes:
        raise NadaAguardando("Não há nada esperando confirmação.")
    if numero is not None:
        escolhidos = [p for p in pendentes if p.id == numero]
        if not escolhidos:
            raise NadaAguardando("Esse número não está esperando confirmação.")
    elif len(pendentes) == 1:
        escolhidos = pendentes
    else:
        palavras = _palavras(dica)
        escolhidos = [p for p in pendentes if palavras & _palavras(p.texto)]
        if len(escolhidos) != 1:
            raise ConfirmacaoAmbigua("Há mais de um pendente. Diga o número: " + ", ".join(str(p.id) for p in pendentes) + ".")
    lembrete = escolhidos[0]
    lembrete.aguardando = False
    lembrete.avisos = 0
    if lembrete.repete_diario:
        lembrete.proximo_em = proxima_ocorrencia(lembrete.base_em, agora)
    else:
        lembrete.estado = CONCLUIDO
    return lembrete


def _proximo_passo(lembrete: Lembrete, agora: datetime) -> tuple[str, Callable[[], None]]:
    """Mensagem a enviar agora e a mudança de estado que vale se ela for enviada."""
    if not lembrete.exige_confirmacao:
        def depois_simples() -> None:
            if lembrete.repete_diario:
                lembrete.proximo_em = proxima_ocorrencia(lembrete.base_em, agora)
            else:
                lembrete.estado = CONCLUIDO

        return f"Lembrete: {lembrete.texto}", depois_simples
    if not lembrete.aguardando:
        def depois_primeiro() -> None:
            lembrete.aguardando = True
            lembrete.avisos = 1
            lembrete.proximo_em = agora + INTERVALO_COBRANCA

        return f"Hora de: {lembrete.texto}. Responda 'feito' quando fizer (n. {lembrete.id}).", depois_primeiro
    if lembrete.avisos < MAX_AVISOS:
        def depois_cobranca() -> None:
            lembrete.avisos += 1
            lembrete.proximo_em = agora + INTERVALO_COBRANCA

        return f"Ainda sem confirmação: {lembrete.texto}. Responda 'feito' (n. {lembrete.id}).", depois_cobranca

    def depois_desistir() -> None:
        lembrete.aguardando = False
        lembrete.avisos = 0
        if lembrete.repete_diario:
            lembrete.proximo_em = proxima_ocorrencia(lembrete.base_em, agora)
        else:
            lembrete.estado = EXPIRADO

    amanha = " Pergunto de novo amanhã." if lembrete.repete_diario else ""
    return f"Sem confirmação de: {lembrete.texto}.{amanha}", depois_desistir


def disparar_devidos(sessao: Session, agora: datetime, enviar: Callable[[str], None]) -> int:
    """Envia os avisos cujo horário chegou. Devolve quantos saíram.

    Grava (commit) depois de cada envio. Se 'enviar' levantar erro, o estado daquele aviso fica
    como estava e o erro sobe para quem chamou tentar de novo mais tarde.
    """
    consulta = (
        select(Lembrete).where(Lembrete.estado == ATIVO, Lembrete.proximo_em <= agora).order_by(Lembrete.proximo_em, Lembrete.id)
    )
    enviados = 0
    for lembrete in list(sessao.scalars(consulta)):
        mensagem, aplicar = _proximo_passo(lembrete, agora)
        enviar(mensagem)
        aplicar()
        sessao.commit()
        enviados += 1
    return enviados
