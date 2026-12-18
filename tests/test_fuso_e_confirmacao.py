"""Fuso horário configurável e frases legíveis nos pedidos de confirmação. Dados FALSOS."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic import BaseModel

from grammateus.canais.telegram import BotTelegram
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.chat import Chat
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import Ferramenta, RegistroFerramentas
from tests.llm_falso import LLMFalso, chamada, texto

PASTA = Path("C:/dados_falsos_agente")


def _config(**kw) -> Configuracao:
    return Configuracao(_env_file=None, pasta_dados=PASTA, **kw)


# ---------- fuso ----------


def test_fuso_padrao_e_sao_paulo():
    c = _config()
    assert c.fuso_horario == "America/Sao_Paulo" and c.fuso == ZoneInfo("America/Sao_Paulo")


@pytest.mark.parametrize("valor", ["", "   "])
def test_fuso_vazio_vira_o_padrao(valor):
    assert _config(fuso_horario=valor).fuso_horario == "America/Sao_Paulo"


def test_fuso_escolhido_e_sem_espacos():
    assert _config(fuso_horario=" America/Manaus ").fuso_horario == "America/Manaus"


@pytest.mark.parametrize("valor", ["Marte/Olimpo", "nao existe", "../etc/passwd"])
def test_fuso_invalido_e_recusado_sem_repetir_o_valor(valor):
    with pytest.raises(ConfiguracaoInvalida) as erro:
        _config(fuso_horario=valor)
    assert "FUSO_HORARIO" in str(erro.value) and valor.strip() not in str(erro.value)


def test_agora_local_segue_o_fuso():
    sp, toquio = _config(), _config(fuso_horario="Asia/Tokyo")
    diferenca = toquio.agora_local() - sp.agora_local()
    assert timedelta(hours=11, minutes=59) < diferenca < timedelta(hours=12, minutes=1)  # Tóquio +9, São Paulo -3
    assert sp.agora_local().tzinfo is None  # sem fuso: é assim que fica no banco


def test_hoje_local_e_a_data_do_agora_local():
    c = _config(fuso_horario="Pacific/Kiritimati")  # +14: quase sempre outro dia que em SP
    assert c.hoje_local() == datetime.now(ZoneInfo("Pacific/Kiritimati")).date()


def test_bot_usa_o_fuso_da_configuracao_quando_nao_recebe_relogio():
    fabrica = criar_fabrica_sessao(criar_motor())
    config = _config(fuso_horario="Asia/Tokyo")
    bot = BotTelegram(object(), LLMFalso([]), Anonimizador({"CPF_X": "111.444.777-35"}), 1, fabrica, config)
    esperado = datetime.now(ZoneInfo("Asia/Tokyo")).replace(tzinfo=None)
    assert abs(bot._agora() - esperado) < timedelta(seconds=5)
    assert bot._hoje() == bot._agora().date()


def test_bot_prefere_o_relogio_recebido():
    fabrica = criar_fabrica_sessao(criar_motor())
    fixo = datetime(2026, 1, 2, 3, 4)
    bot = BotTelegram(object(), LLMFalso([]), Anonimizador({"CPF_X": "111.444.777-35"}), 1, fabrica, _config(), agora=lambda: fixo)
    assert bot._agora() == fixo and bot._hoje() == fixo.date()


# ---------- confirmação legível ----------


class _Args(BaseModel):
    x: int = 1


def _chat(descrever=None, retorno=None):
    registro = RegistroFerramentas()
    registro.registrar(Ferramenta("grava_algo", "d", _Args, lambda c, a: retorno or {}, grava=True, descrever=descrever))
    llm = LLMFalso([chamada("grava_algo", "{}")])
    return Chat(llm, registro)


@pytest.fixture
def contexto():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        yield Contexto(sessao=s, hoje=datetime(2026, 12, 17).date(), config=_config())


def test_pedido_usa_a_frase_da_ferramenta_sem_ponto_duplicado(contexto):
    chat = _chat(descrever=lambda c, a: "Fazer a coisa certa.")
    resposta = chat.responder("faz", [], contexto)
    assert resposta.texto == "Posso fazer isto: Fazer a coisa certa. Você confirma?" and resposta.pendente.resumo == "Fazer a coisa certa."


def test_pedido_sem_frase_usa_o_resumo_generico(contexto):
    resposta = _chat().responder("faz", [], contexto)
    assert resposta.texto == "Posso fazer isto: grava_algo (x: 1). Você confirma?"


def test_resposta_final_usa_a_mensagem_da_ferramenta(contexto):
    chat = _chat(retorno={"mensagem": "Feito do jeito claro."})
    token = chat.responder("faz", [], contexto).pendente.token
    assert chat.confirmar(token, contexto).texto == "Feito do jeito claro."


@pytest.mark.parametrize("retorno", [{}, {"mensagem": ""}, {"mensagem": 5}])
def test_resposta_final_padrao_sem_mensagem_valida(contexto, retorno):
    chat = _chat(retorno=retorno)
    token = chat.responder("faz", [], contexto).pendente.token
    assert chat.confirmar(token, contexto).texto == "Pronto, executei: grava_algo."
