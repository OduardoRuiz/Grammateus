"""A cobrança das tarefas atrasadas no bot do Telegram. Tudo FALSO, sem rede."""

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from grammateus.canais.telegram import BotTelegram, ErroTelegram
from grammateus.modulos.tarefas.modelos import Tarefa
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from tests.llm_falso import LLMFalso
from tests.test_telegram import DONO, TelegramFalso

AGORA = datetime(2026, 12, 18, 9, 0)


@pytest.fixture
def fabrica():
    motor = criar_motor()
    criar_tabelas(motor)
    f = criar_fabrica_sessao(motor)
    with f() as s:
        s.add(Tarefa(texto="declarar imposto", vence_dia=date(2026, 12, 15), criada_em=AGORA - timedelta(days=9)))
        s.commit()
    return f


def _bot(fabrica, telegram=None, agora=AGORA):
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    tg = telegram or TelegramFalso()
    relogio = {"agora": agora}
    bot = BotTelegram(tg, LLMFalso([]), Anonimizador({"CPF_EDUARDO": "111.444.777-35"}), DONO, fabrica, config, agora=lambda: relogio["agora"])
    return bot, tg, relogio


def test_bot_cobra_tarefa_atrasada_uma_vez_por_dia(fabrica):
    bot, tg, relogio = _bot(fabrica)
    assert bot.cobrar_tarefas() == 1
    assert tg.enviadas == [(DONO, "Tarefas atrasadas:\n- declarar imposto (atrasada há 3 dia(s))\nMarque como concluída no painel.")]
    relogio["agora"] = AGORA + timedelta(hours=6)
    assert bot.cobrar_tarefas() == 0 and len(tg.enviadas) == 1
    relogio["agora"] = AGORA + timedelta(days=1)
    assert bot.cobrar_tarefas() == 1 and len(tg.enviadas) == 2


def test_bot_nao_cobra_de_madrugada(fabrica):
    bot, tg, _ = _bot(fabrica, agora=datetime(2026, 12, 18, 6, 0))
    assert bot.cobrar_tarefas() == 0 and tg.enviadas == []


def test_rodar_cobra_no_laco_e_nao_cai_se_o_envio_falha(fabrica):
    class Falho(TelegramFalso):
        def __init__(self):
            super().__init__()
            self.falhar = True

        def novidades(self, _desloc):
            return []

        def enviar(self, conversa, texto_):
            if self.falhar:
                raise ErroTelegram("sem rede")
            super().enviar(conversa, texto_)

    bot, tg, _ = _bot(fabrica, Falho())
    bot.rodar(continuar=iter([True, True, False]).__next__, dormir=lambda _s: None)
    assert tg.enviadas == []  # falhou, o bot continuou e nada ficou marcado como cobrado
    with fabrica() as s:
        assert s.query(Tarefa).one().avisos_atraso == 0
    tg.falhar = False
    bot.rodar(continuar=iter([True, False]).__next__, dormir=lambda _s: None)
    assert len(tg.enviadas) == 1 and tg.enviadas[0][1].startswith("Tarefas atrasadas:")


def test_erro_inesperado_na_cobranca_nao_derruba_os_lembretes(fabrica, monkeypatch):
    from grammateus.modulos.tarefas.servicos import tarefas

    bot, tg, _ = _bot(fabrica)
    monkeypatch.setattr(tarefas, "cobrar_atrasadas", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("detalhe-secreto")))
    chamados = []
    monkeypatch.setattr(bot, "avisar_devidos", lambda: chamados.append("lembretes"))
    bot.rodar(continuar=iter([True, False]).__next__, dormir=lambda _s: None)
    assert chamados == ["lembretes"]  # os lembretes rodaram antes e a falha da cobrança ficou contida
