"""Interpreta o texto do dono ('/lembrar 17:00 tirar o lixo', 'tomei remédio') SEM usar IA.

Nada daqui vai para a API da Mistral: é só código. O texto do lembrete passa pelo
anonimizador (falha fechada) antes de ser gravado. 'Agora' é parâmetro.
"""

import re
from datetime import date, datetime, time, timedelta

from sqlalchemy.orm import Session

from grammateus.modulos.lembretes.servicos import agenda
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.erros import ErroDeNegocio

PALAVRAS_DE_CONFIRMACAO = ("feito", "tomei", "fiz", "pronto", "conclui", "concluí")
USO = (
    "Lembretes:\n"
    "/lembrar 17:00 tirar o lixo (ou: me lembre de tirar o lixo às 17h)\n"
    "/lembrar amanhã 9h pagar a conta (ou 25/12 9h ...)\n"
    "/diario 8:00 texto (todo dia)\n"
    "/rotina 8:00 tomar o remédio (todo dia e cobra o 'feito')\n"
    "/lista, /cancelar N, /feito [N]"
)

_HORA = re.compile(r"^(\d{1,2})(?:[:hH](\d{2})?)?[hH]?$")
_DATA = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{4}))?$")
_NATURAL = re.compile(
    r"^\s*me\s+lembr[ea]\s+(?:de\s+)?(?P<texto>.+?)(?:\s+(?P<amanha>amanh[ãa]))?\s+(?:às|as|a)\s+(?P<hora>\S+)\s*$",
    re.IGNORECASE,
)


class ComandoInvalido(ErroDeNegocio):
    """O texto parece um comando de lembrete, mas está incompleto ou errado."""


def _hora(token: str) -> time:
    achado = _HORA.match(token)
    if achado is None:
        raise ComandoInvalido("Não entendi a hora. Use 17:00, 17h ou 17h30.")
    hora, minuto = int(achado.group(1)), int(achado.group(2) or 0)
    if hora > 23 or minuto > 59:
        raise ComandoInvalido("Hora inválida.")
    return time(hora, minuto)


def _data(token: str, agora: datetime) -> date | None:
    """'amanhã', 'hoje', 'DD/MM' ou 'DD/MM/AAAA'; None se o token não é data."""
    minusculo = token.lower()
    if minusculo in ("amanha", "amanhã"):
        return agora.date() + timedelta(days=1)
    if minusculo == "hoje":
        return agora.date()
    achado = _DATA.match(token)
    if achado is None:
        return None
    dia, mes = int(achado.group(1)), int(achado.group(2))
    ano = int(achado.group(3) or agora.year)
    try:
        resultado = date(ano, mes, dia)
    except ValueError:
        raise ComandoInvalido("Data inválida.") from None
    if achado.group(3) is None and datetime.combine(resultado, time(23, 59)) < agora:
        resultado = date(ano + 1, mes, dia)  # sem ano e já passou: vale a do ano que vem
    return resultado


_PREPOSICOES_DE_HORA = ("as", "às", "a")
_TODO_DIA = re.compile(r"\b(todos os dias|todo santo dia|todo dia|diariamente)\b", re.IGNORECASE)


def _posicao_da_hora(palavras: list[str]) -> int | None:
    """Onde está a hora: a primeira palavra com cara de hora (17:00, 8h, 8h30) ou depois de 'às'.

    Número solto (como o '2' de 'tomar 2 comprimidos') só vale no começo ou depois de 'às'.
    """
    for i, palavra in enumerate(palavras):
        if _HORA.match(palavra) is None:
            continue
        depois_de_as = i > 0 and palavras[i - 1].lower() in _PREPOSICOES_DE_HORA
        if i == 0 or ":" in palavra or "h" in palavra.lower() or depois_de_as:
            return i
    return None


def _quando(argumentos: list[str], agora: datetime, aceita_data: bool, todo_dia: bool = False) -> tuple[datetime, str]:
    """Acha [data], a hora e o texto (a hora pode vir antes ou depois do texto).

    Sem data, é hoje (ou amanhã, se a hora já passou). Em /diario e /rotina, 'todo dia' é tirado do texto.
    """
    if not argumentos:
        raise ComandoInvalido("Faltou o horário e o texto.\n" + USO)
    if not aceita_data and _data(argumentos[0], agora) is not None:
        raise ComandoInvalido("Aqui não se usa data (é todo dia). Para uma data específica, use /lembrar.")
    dia = _data(argumentos[0], agora) if aceita_data else None
    resto = argumentos[1:] if dia is not None else argumentos
    if not resto:
        raise ComandoInvalido("Faltou o horário e o texto.\n" + USO)
    posicao = _posicao_da_hora(resto)
    if posicao is None:
        raise ComandoInvalido("Não entendi a hora. Use 17:00, 17h ou 17h30.")
    horario = _hora(resto[posicao])
    inicio = posicao - 1 if posicao > 0 and resto[posicao - 1].lower() in _PREPOSICOES_DE_HORA else posicao
    texto = " ".join([*resto[:inicio], *resto[posicao + 1 :]])
    if todo_dia:
        texto = _TODO_DIA.sub("", texto)
    texto = " ".join(texto.split())
    if not texto:
        raise ComandoInvalido("Faltou o texto do lembrete.")
    explicito = dia is not None
    quando = datetime.combine(dia or agora.date(), horario)
    if not explicito and quando <= agora:
        quando += timedelta(days=1)
    return quando, texto


def _criar(sessao: Session, anonimizador: Anonimizador, agora: datetime, quando: datetime, texto: str, **opcoes: bool) -> str:
    seguro = anonimizador.anonimizar(texto)  # falha fechada: se sobrar dado real, não grava
    lembrete = agenda.criar(sessao, seguro, quando, agora, **opcoes)
    sessao.commit()
    return f"Agendado (n. {lembrete.id}) para {quando:%d/%m %H:%M}."


def _lista(sessao: Session) -> str:
    itens = agenda.listar(sessao)
    if not itens:
        return "Nenhum lembrete ativo."
    linhas = []
    for item in itens:
        marca = " (todo dia)" if item.repete_diario else ""
        marca += " + cobra feito" if item.exige_confirmacao else ""
        espera = " [aguardando feito]" if item.aguardando else ""
        linhas.append(f"{item.id}. {item.proximo_em:%d/%m %H:%M} - {item.texto}{marca}{espera}")
    return "\n".join(linhas)


def _numero(argumentos: list[str]) -> int | None:
    if not argumentos:
        return None
    if len(argumentos) != 1 or not argumentos[0].isdigit():
        raise ComandoInvalido("Informe só o número, por exemplo: /cancelar 3")
    return int(argumentos[0])


def _confirmou(sessao: Session, agora: datetime, numero: int | None, dica: str) -> str:
    lembrete = agenda.confirmar(sessao, agora, numero, dica)
    sessao.commit()
    return f"Anotado: {lembrete.texto}."


def tratar(sessao: Session, anonimizador: Anonimizador, texto: str, agora: datetime) -> str | None:
    """Responde se o texto é assunto de lembretes; devolve None se não for (o bot segue o fluxo normal)."""
    limpo = texto.strip()
    try:
        return _tratar(sessao, anonimizador, limpo, agora)
    except ErroDeNegocio as erro:
        sessao.rollback()
        return str(erro)


def _tratar(sessao: Session, anonimizador: Anonimizador, limpo: str, agora: datetime) -> str | None:
    partes = limpo.split()
    if not partes:
        return None
    primeiro = partes[0].lower().split("@")[0]  # '/lista@meubot' também vale
    argumentos = partes[1:]
    if primeiro == "/lembrar":
        quando, conteudo = _quando(argumentos, agora, aceita_data=True)
        return _criar(sessao, anonimizador, agora, quando, conteudo)
    if primeiro == "/diario":
        quando, conteudo = _quando(argumentos, agora, aceita_data=False, todo_dia=True)
        return _criar(sessao, anonimizador, agora, quando, conteudo, repete_diario=True)
    if primeiro == "/rotina":
        quando, conteudo = _quando(argumentos, agora, aceita_data=False, todo_dia=True)
        return _criar(sessao, anonimizador, agora, quando, conteudo, repete_diario=True, exige_confirmacao=True)
    if primeiro in ("/lista", "/lembretes"):
        return _lista(sessao)
    if primeiro == "/cancelar":
        numero = _numero(argumentos)
        if numero is None:
            raise ComandoInvalido("Diga qual: /cancelar N (veja /lista).")
        cancelado = agenda.cancelar(sessao, numero)
        sessao.commit()
        return f"Cancelado: {cancelado.texto}."
    if primeiro == "/feito":
        return _confirmou(sessao, agora, _numero(argumentos), "")
    natural = _NATURAL.match(limpo)
    if natural is not None:
        quando, conteudo = _quando_natural(natural, agora)
        return _criar(sessao, anonimizador, agora, quando, conteudo)
    if primeiro.strip(".,!") in PALAVRAS_DE_CONFIRMACAO and agenda.aguardando(sessao):
        return _confirmou(sessao, agora, None, limpo)
    return None


def _quando_natural(achado: re.Match[str], agora: datetime) -> tuple[datetime, str]:
    horario = _hora(achado.group("hora"))
    amanha = achado.group("amanha") is not None
    quando = datetime.combine(agora.date() + timedelta(days=1 if amanha else 0), horario)
    if not amanha and quando <= agora:
        quando += timedelta(days=1)
    return quando, achado.group("texto").strip()
