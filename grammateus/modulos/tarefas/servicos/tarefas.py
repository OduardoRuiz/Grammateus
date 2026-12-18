"""Regra das tarefas: criar, listar, concluir, reabrir, excluir e cobrar as atrasadas.

'Agora' é sempre parâmetro. Quem chama faz o commit, exceto em 'cobrar_atrasadas', que grava depois
de cada mensagem enviada com sucesso (se o envio falhar, nada muda e tenta de novo na próxima volta).
Tarefa com dia e hora cria também um lembrete (Telegram); concluir ou excluir a tarefa cancela o lembrete.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.lembretes.modelos import ATIVO, Lembrete
from grammateus.modulos.lembretes.servicos import agenda
from grammateus.modulos.tarefas.modelos import Tarefa
from grammateus.nucleo.erros import ErroDeNegocio

MAX_TEXTO = 80
MAX_ABERTAS = 200
MAX_SUBTAREFAS = 20
MAX_HISTORICO = 50
MAX_COBRANCAS = 3  # cobranças de atraso por tarefa (uma por dia) antes de desistir
HORA_INICIO_COBRANCA = time(8, 0)
HORA_FIM_COBRANCA = time(21, 0)  # depois disso não cobra
MAX_NA_COBRANCA = 5  # tarefas citadas numa mesma mensagem


class TarefaInvalida(ErroDeNegocio):
    """Texto, data ou hora que não dá para usar."""


class TarefaNaoEncontrada(ErroDeNegocio):
    """Não existe tarefa com esse número."""

    status_http = 404


class LimiteDeTarefas(ErroDeNegocio):
    """Tarefas demais."""


@dataclass
class TarefaVista:
    """Uma tarefa pronta para a tela."""

    id: int
    texto: str
    vence_dia: date | None
    vence_hora: time | None
    atrasada: bool
    concluida_em: datetime | None
    com_lembrete: bool
    subtarefas: list["TarefaVista"] = field(default_factory=list)


def _limpar(texto: str) -> str:
    texto = " ".join(texto.split())
    if not texto or len(texto) > MAX_TEXTO:
        raise TarefaInvalida(f"O texto precisa ter de 1 a {MAX_TEXTO} caracteres.")
    return texto


def _obter(sessao: Session, numero: int) -> Tarefa:
    tarefa = sessao.get(Tarefa, numero)
    if tarefa is None:
        raise TarefaNaoEncontrada("Não achei uma tarefa com esse número.")
    return tarefa


def _cancelar_lembrete(sessao: Session, tarefa: Tarefa) -> None:
    """Cancela o lembrete ligado à tarefa, se ainda estiver ativo."""
    if tarefa.lembrete_id is None:
        return
    lembrete = sessao.get(Lembrete, tarefa.lembrete_id)
    if lembrete is not None and lembrete.estado == ATIVO:
        agenda.cancelar(sessao, lembrete.id)


def criar(
    sessao: Session,
    texto: str,
    agora: datetime,
    vence_dia: date | None = None,
    vence_hora: time | None = None,
    pai_id: int | None = None,
) -> Tarefa:
    """Cria uma tarefa (ou subtarefa). O texto deve vir já anonimizado."""
    texto = _limpar(texto)
    if vence_hora is not None and vence_dia is None:
        raise TarefaInvalida("Para marcar uma hora, escolha também o dia.")
    if vence_dia is not None and vence_dia < agora.date():
        raise TarefaInvalida("Esse dia já passou.")
    quando = datetime.combine(vence_dia, vence_hora) if vence_dia and vence_hora else None
    if quando is not None and quando <= agora:
        raise TarefaInvalida("Esse horário já passou.")
    abertas = sessao.scalar(select(func.count()).select_from(Tarefa).where(Tarefa.concluida_em.is_(None)))
    if (abertas or 0) >= MAX_ABERTAS:
        raise LimiteDeTarefas(f"Já existem {MAX_ABERTAS} tarefas abertas. Conclua ou exclua algumas.")
    if pai_id is not None:
        pai = _obter(sessao, pai_id)
        if pai.pai_id is not None:
            raise TarefaInvalida("Subtarefa não pode ter subtarefa.")
        if pai.concluida_em is not None:
            raise TarefaInvalida("Reabra a tarefa antes de acrescentar subtarefas.")
        filhas = sessao.scalar(select(func.count()).select_from(Tarefa).where(Tarefa.pai_id == pai_id))
        if (filhas or 0) >= MAX_SUBTAREFAS:
            raise LimiteDeTarefas(f"Uma tarefa pode ter no máximo {MAX_SUBTAREFAS} subtarefas.")
    lembrete = agenda.criar(sessao, texto, quando, agora) if quando is not None else None
    tarefa = Tarefa(
        texto=texto,
        pai_id=pai_id,
        vence_dia=vence_dia,
        vence_hora=vence_hora,
        criada_em=agora,
        lembrete_id=lembrete.id if lembrete is not None else None,
    )
    sessao.add(tarefa)
    sessao.flush()
    return tarefa


def _atrasada(tarefa: Tarefa, agora: datetime) -> bool:
    if tarefa.concluida_em is not None or tarefa.vence_dia is None:
        return False
    if tarefa.vence_dia < agora.date():
        return True
    return tarefa.vence_dia == agora.date() and tarefa.vence_hora is not None and tarefa.vence_hora <= agora.time()


def _vista(tarefa: Tarefa, agora: datetime) -> TarefaVista:
    return TarefaVista(
        id=tarefa.id,
        texto=tarefa.texto,
        vence_dia=tarefa.vence_dia,
        vence_hora=tarefa.vence_hora,
        atrasada=_atrasada(tarefa, agora),
        concluida_em=tarefa.concluida_em,
        com_lembrete=tarefa.lembrete_id is not None,
    )


def _chave_de_ordem(tarefa: Tarefa) -> tuple:
    """Com data primeiro (a mais cedo antes; sem hora depois das com hora do mesmo dia), sem data por último."""
    return (
        tarefa.vence_dia is None,
        tarefa.vence_dia or date.max,
        tarefa.vence_hora is None,
        tarefa.vence_hora or time.max,
        tarefa.id,
    )


def listar(sessao: Session, agora: datetime) -> tuple[list[TarefaVista], list[TarefaVista]]:
    """(abertas com suas subtarefas, histórico das concluídas: as mais recentes primeiro)."""
    todas = list(sessao.scalars(select(Tarefa)))
    filhas: dict[int, list[Tarefa]] = {}
    for t in todas:
        if t.pai_id is not None:
            filhas.setdefault(t.pai_id, []).append(t)
    abertas = []
    for pai in sorted((t for t in todas if t.pai_id is None and t.concluida_em is None), key=_chave_de_ordem):
        vista = _vista(pai, agora)
        vista.subtarefas = [_vista(f, agora) for f in sorted(filhas.get(pai.id, []), key=lambda f: (f.concluida_em is not None, *_chave_de_ordem(f)))]
        abertas.append(vista)
    concluidas = sorted((t for t in todas if t.pai_id is None and t.concluida_em is not None), key=lambda t: (t.concluida_em, t.id), reverse=True)
    historico = []
    for pai in concluidas[:MAX_HISTORICO]:
        vista = _vista(pai, agora)
        vista.subtarefas = [_vista(f, agora) for f in sorted(filhas.get(pai.id, []), key=_chave_de_ordem)]
        historico.append(vista)
    return abertas, historico


def concluir(sessao: Session, numero: int, agora: datetime) -> Tarefa:
    """Marca como concluída (e as subtarefas abertas junto). Cancela os lembretes ligados."""
    tarefa = _obter(sessao, numero)
    if tarefa.concluida_em is None:
        tarefa.concluida_em = agora
        _cancelar_lembrete(sessao, tarefa)
    for filha in sessao.scalars(select(Tarefa).where(Tarefa.pai_id == numero, Tarefa.concluida_em.is_(None))):
        filha.concluida_em = agora
        _cancelar_lembrete(sessao, filha)
    return tarefa


def reabrir(sessao: Session, numero: int) -> Tarefa:
    """Volta uma tarefa concluída para a lista (o lembrete que já foi cancelado não volta)."""
    tarefa = _obter(sessao, numero)
    tarefa.concluida_em = None
    tarefa.avisos_atraso = 0
    tarefa.ultimo_aviso_em = None
    if tarefa.pai_id is not None:
        pai = sessao.get(Tarefa, tarefa.pai_id)
        if pai is not None:
            pai.concluida_em = None
    return tarefa


def excluir(sessao: Session, numero: int) -> None:
    """Apaga a tarefa e as suas subtarefas (e cancela os lembretes ligados)."""
    tarefa = _obter(sessao, numero)
    filhas = list(sessao.scalars(select(Tarefa).where(Tarefa.pai_id == numero)))
    for item in (*filhas, tarefa):
        _cancelar_lembrete(sessao, item)
        sessao.delete(item)
    sessao.flush()


def _dias_de_atraso(tarefa: Tarefa, hoje: date) -> int:
    return (hoje - tarefa.vence_dia).days if tarefa.vence_dia else 0


def cobrar_atrasadas(sessao: Session, agora: datetime, enviar: Callable[[str], None]) -> int:
    """No máximo uma mensagem por dia, entre 8h e 21h, com as tarefas que já venceram (dia anterior ou antes).

    Cada tarefa é cobrada no máximo MAX_COBRANCAS vezes. Devolve quantas tarefas foram citadas.
    """
    if not (HORA_INICIO_COBRANCA <= agora.time() < HORA_FIM_COBRANCA):
        return 0
    hoje = agora.date()
    comeco_do_dia = datetime.combine(hoje, time.min)
    if sessao.scalar(select(func.count()).select_from(Tarefa).where(Tarefa.ultimo_aviso_em >= comeco_do_dia)):
        return 0  # já cobrou hoje (uma mensagem por dia, mesmo que tenham sobrado tarefas)
    candidatas = list(
        sessao.scalars(
            select(Tarefa).where(Tarefa.concluida_em.is_(None), Tarefa.vence_dia < hoje, Tarefa.avisos_atraso < MAX_COBRANCAS)
        )
    )
    if not candidatas:
        return 0
    candidatas.sort(key=lambda t: (t.avisos_atraso, t.vence_dia, t.id))  # quem foi menos cobrado vai primeiro
    citadas = candidatas[:MAX_NA_COBRANCA]
    linhas = [f"- {t.texto} (atrasada há {_dias_de_atraso(t, hoje)} dia(s))" for t in citadas]
    resto = len(candidatas) - len(citadas)
    mais = f"\n(e mais {resto})" if resto else ""
    enviar("Tarefas atrasadas:\n" + "\n".join(linhas) + mais + "\nMarque como concluída no painel.")
    for t in citadas:  # só quem foi citado conta como cobrado; o resto fica para o próximo dia
        t.avisos_atraso += 1
        t.ultimo_aviso_em = agora
    sessao.commit()
    return len(citadas)
