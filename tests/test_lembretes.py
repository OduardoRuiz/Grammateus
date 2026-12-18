"""Testes dos lembretes e rotinas. Dados FALSOS; sem rede; 'agora' sempre passado por parâmetro."""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from grammateus.canais.telegram import BotTelegram, ErroTelegram
from grammateus.modulos.lembretes.servicos import agenda, comandos
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from tests.llm_falso import LLMFalso, texto
from tests.test_telegram import DONO, TelegramFalso, _msg

AGORA = datetime(2026, 12, 17, 10, 0)
ANON = Anonimizador({"CPF_EDUARDO": "111.444.777-35"})


@pytest.fixture
def fabrica():
    motor = criar_motor()
    criar_tabelas(motor)
    return criar_fabrica_sessao(motor)


@pytest.fixture
def sessao(fabrica):
    with fabrica() as s:
        yield s


def _cmd(sessao, entrada, agora=AGORA):
    return comandos.tratar(sessao, ANON, entrada, agora)


# ---------- agenda ----------


def test_cria_e_lista_em_ordem(sessao):
    agenda.criar(sessao, "segundo", AGORA + timedelta(hours=2), AGORA)
    agenda.criar(sessao, "primeiro", AGORA + timedelta(hours=1), AGORA)
    assert [x.texto for x in agenda.listar(sessao)] == ["primeiro", "segundo"]


@pytest.mark.parametrize("texto_", ["", "   ", "x" * 81])
def test_texto_invalido(sessao, texto_):
    with pytest.raises(agenda.LembreteInvalido):
        agenda.criar(sessao, texto_, AGORA + timedelta(hours=1), AGORA)


def test_texto_de_80_caracteres_passa(sessao):
    assert agenda.criar(sessao, "x" * 80, AGORA + timedelta(hours=1), AGORA).texto == "x" * 80


def test_horario_passado_ou_igual_a_agora_e_recusado(sessao):
    with pytest.raises(agenda.LembreteInvalido, match="passou"):
        agenda.criar(sessao, "a", AGORA, AGORA)
    agenda.criar(sessao, "a", AGORA + timedelta(seconds=1), AGORA)


def test_limite_de_50_ativos(sessao):
    for i in range(50):
        agenda.criar(sessao, f"t{i}", AGORA + timedelta(minutes=i + 1), AGORA)
    with pytest.raises(agenda.LimiteDeLembretes):
        agenda.criar(sessao, "um a mais", AGORA + timedelta(hours=9), AGORA)
    agenda.cancelar(sessao, 1)
    agenda.criar(sessao, "agora cabe", AGORA + timedelta(hours=9), AGORA)  # cancelado não conta


def test_cancelar(sessao):
    item = agenda.criar(sessao, "a", AGORA + timedelta(hours=1), AGORA)
    assert agenda.cancelar(sessao, item.id).estado == "cancelado"
    assert agenda.listar(sessao) == []
    with pytest.raises(agenda.LembreteNaoEncontrado):
        agenda.cancelar(sessao, item.id)  # já cancelado
    with pytest.raises(agenda.LembreteNaoEncontrado):
        agenda.cancelar(sessao, 999)


def test_proxima_ocorrencia():
    base = datetime(2026, 12, 10, 8, 0)
    assert agenda.proxima_ocorrencia(base, datetime(2026, 12, 17, 7, 0)) == datetime(2026, 12, 17, 8, 0)
    assert agenda.proxima_ocorrencia(base, datetime(2026, 12, 17, 8, 0)) == datetime(2026, 12, 18, 8, 0)
    assert agenda.proxima_ocorrencia(base, datetime(2026, 12, 17, 9, 0)) == datetime(2026, 12, 18, 8, 0)
    assert agenda.proxima_ocorrencia(base, datetime(2026, 12, 1, 9, 0)) == base  # base ainda no futuro


# ---------- disparo ----------


def _disparar(sessao, agora):
    saidas: list[str] = []
    n = agenda.disparar_devidos(sessao, agora, saidas.append)
    return n, saidas


def test_lembrete_simples_avisa_uma_vez(sessao):
    agenda.criar(sessao, "tirar o lixo", AGORA + timedelta(hours=7), AGORA)
    assert _disparar(sessao, AGORA + timedelta(hours=6, minutes=59)) == (0, [])
    assert _disparar(sessao, AGORA + timedelta(hours=7)) == (1, ["Lembrete: tirar o lixo"])
    assert _disparar(sessao, AGORA + timedelta(hours=8)) == (0, [])
    assert sessao.get(agenda.Lembrete, 1).estado == "concluido"


def test_diario_sem_confirmacao_repete_no_dia_seguinte(sessao):
    agenda.criar(sessao, "alongar", datetime(2026, 12, 18, 8, 0), AGORA, repete_diario=True)
    assert _disparar(sessao, datetime(2026, 12, 18, 8, 0))[0] == 1
    item = sessao.get(agenda.Lembrete, 1)
    assert item.estado == "ativo" and item.proximo_em == datetime(2026, 12, 19, 8, 0)


def test_diario_apos_ficar_dias_desligado_avisa_uma_vez_so(sessao):
    agenda.criar(sessao, "alongar", datetime(2026, 12, 18, 8, 0), AGORA, repete_diario=True)
    n, saidas = _disparar(sessao, datetime(2026, 12, 22, 9, 0))
    assert n == 1 and sessao.get(agenda.Lembrete, 1).proximo_em == datetime(2026, 12, 23, 8, 0)


def test_rotina_cobra_ate_3_vezes_e_desiste(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "tomar remedio", base, AGORA, repete_diario=True, exige_confirmacao=True)
    _, a = _disparar(sessao, base)
    assert a == ["Hora de: tomar remedio. Responda 'feito' quando fizer (n. 1)."]
    assert _disparar(sessao, base + timedelta(minutes=29))[0] == 0
    _, b = _disparar(sessao, base + timedelta(minutes=30))
    assert b == ["Ainda sem confirmação: tomar remedio. Responda 'feito' (n. 1)."]
    _, c = _disparar(sessao, base + timedelta(minutes=60))
    assert c == ["Ainda sem confirmação: tomar remedio. Responda 'feito' (n. 1)."]
    _, d = _disparar(sessao, base + timedelta(minutes=90))
    assert d == ["Sem confirmação de: tomar remedio. Pergunto de novo amanhã."]
    item = sessao.get(agenda.Lembrete, 1)
    assert item.aguardando is False and item.avisos == 0 and item.proximo_em == datetime(2026, 12, 19, 8, 0)
    assert _disparar(sessao, base + timedelta(minutes=120))[0] == 0  # parou de cobrar


def test_rotina_nao_repetida_expira(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "ligar pro medico", base, AGORA, exige_confirmacao=True)
    for minutos in (0, 30, 60):
        _disparar(sessao, base + timedelta(minutes=minutos))
    _, saidas = _disparar(sessao, base + timedelta(minutes=90))
    assert saidas == ["Sem confirmação de: ligar pro medico."]
    assert sessao.get(agenda.Lembrete, 1).estado == "expirado"


def test_confirmar_encerra_a_cobranca_e_agenda_o_proximo_dia(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "tomar remedio", base, AGORA, repete_diario=True, exige_confirmacao=True)
    _disparar(sessao, base)
    feito = agenda.confirmar(sessao, base + timedelta(minutes=10))
    assert feito.aguardando is False and feito.proximo_em == datetime(2026, 12, 19, 8, 0)
    assert _disparar(sessao, base + timedelta(minutes=40))[0] == 0


def test_confirmar_sem_repeticao_conclui(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "ligar", base, AGORA, exige_confirmacao=True)
    _disparar(sessao, base)
    assert agenda.confirmar(sessao, base).estado == "concluido"


def test_confirmar_sem_nada_pendente(sessao):
    with pytest.raises(agenda.NadaAguardando):
        agenda.confirmar(sessao, AGORA)
    agenda.criar(sessao, "x", AGORA + timedelta(hours=1), AGORA, exige_confirmacao=True)  # ainda não avisou
    with pytest.raises(agenda.NadaAguardando):
        agenda.confirmar(sessao, AGORA)


def test_confirmar_com_varios_pendentes(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "tomar remedio", base, AGORA, exige_confirmacao=True)
    agenda.criar(sessao, "beber agua", base, AGORA, exige_confirmacao=True)
    _disparar(sessao, base)
    with pytest.raises(agenda.ConfirmacaoAmbigua, match="1, 2"):
        agenda.confirmar(sessao, base)
    assert agenda.confirmar(sessao, base, dica="tomei o remédio").texto == "tomar remedio"  # sem acento também casa
    assert agenda.confirmar(sessao, base, numero=2).texto == "beber agua"


def test_confirmar_numero_que_nao_espera(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "a", base, AGORA, exige_confirmacao=True)
    _disparar(sessao, base)
    with pytest.raises(agenda.NadaAguardando):
        agenda.confirmar(sessao, base, numero=7)


def test_falha_no_envio_nao_perde_o_aviso(sessao):
    agenda.criar(sessao, "tirar o lixo", AGORA + timedelta(hours=1), AGORA)

    def cai(_msg):
        raise ErroTelegram("sem rede")

    with pytest.raises(ErroTelegram):
        agenda.disparar_devidos(sessao, AGORA + timedelta(hours=1), cai)
    assert sessao.get(agenda.Lembrete, 1).estado == "ativo"
    assert _disparar(sessao, AGORA + timedelta(hours=1, minutes=5))[0] == 1  # sai na próxima volta


# ---------- comandos ----------


def test_lembrar_hoje_e_amanha_se_ja_passou(sessao):
    assert "17/12 17:00" in _cmd(sessao, "/lembrar 17:00 tirar o lixo")
    assert "18/12 08:00" in _cmd(sessao, "/lembrar 8h acordar")  # 8h já passou: amanhã
    assert "18/12 10:00" in _cmd(sessao, "/lembrar 10:00 agora mesmo")  # igual a agora conta como passado


def test_lembrar_com_data(sessao):
    assert "18/12 09:30" in _cmd(sessao, "/lembrar amanhã 9h30 pagar conta")
    assert "25/12 09:00" in _cmd(sessao, "/lembrar 25/12 9h presente")
    assert "05/03 08:00" in _cmd(sessao, "/lembrar 05/03 8:00 renovar")  # ano que vem
    assert _cmd(sessao, "/lembrar 25/12/2027 9h presente").endswith("25/12 09:00.")
    assert "17/12 18:00" in _cmd(sessao, "/lembrar hoje 18:00 jantar")


def test_datas_e_horas_invalidas(sessao):
    assert "Data inválida" in _cmd(sessao, "/lembrar 31/02 9h x")
    assert "Hora inválida" in _cmd(sessao, "/lembrar 25:00 x")
    assert "Hora inválida" in _cmd(sessao, "/lembrar 9:60 x")
    assert "Não entendi a hora" in _cmd(sessao, "/lembrar tarde x")
    assert "Faltou o horário" in _cmd(sessao, "/lembrar")
    assert "Faltou o horário" in _cmd(sessao, "/lembrar amanhã")
    assert "Faltou o texto" in _cmd(sessao, "/lembrar 17:00")
    assert agenda.listar(sessao) == []


def test_hoje_explicito_com_hora_passada_e_recusado(sessao):
    assert "já passou" in _cmd(sessao, "/lembrar hoje 8:00 x")


def test_linguagem_natural(sessao):
    assert "17/12 17:00" in _cmd(sessao, "me lembre de tirar o lixo às 17h")
    assert "18/12 09:00" in _cmd(sessao, "Me lembre de pagar a conta amanhã às 9h")
    assert "18/12 08:30" in _cmd(sessao, "me lembra de ligar para a mãe as 8:30")
    assert [x.texto for x in agenda.listar(sessao)] == ["tirar o lixo", "ligar para a mãe", "pagar a conta"]


def test_diario_e_rotina(sessao):
    assert "Agendado" in _cmd(sessao, "/diario 7:00 alongar")
    assert "Agendado" in _cmd(sessao, "/rotina 8:00 tomar remédio")
    diario, rotina = sorted(agenda.listar(sessao), key=lambda x: x.id)
    assert (diario.repete_diario, diario.exige_confirmacao) == (True, False)
    assert (rotina.repete_diario, rotina.exige_confirmacao) == (True, True)
    assert "Faltou" in _cmd(sessao, "/diario 7:00")


def test_diario_nao_aceita_data(sessao):
    assert "não se usa data" in _cmd(sessao, "/diario amanhã 7:00 x")


def test_lista_e_cancelar(sessao):
    assert _cmd(sessao, "/lista") == "Nenhum lembrete ativo."
    _cmd(sessao, "/lembrar 17:00 lixo")
    _cmd(sessao, "/rotina 18:00 remédio")
    lista = _cmd(sessao, "/lista")
    assert "1. 17/12 17:00 - lixo" in lista and "2. 17/12 18:00 - remédio (todo dia) + cobra feito" in lista
    assert _cmd(sessao, "/cancelar 1") == "Cancelado: lixo."
    assert "lixo" not in _cmd(sessao, "/lista")
    assert "Não achei" in _cmd(sessao, "/cancelar 1")
    assert "Diga qual" in _cmd(sessao, "/cancelar")
    assert "só o número" in _cmd(sessao, "/cancelar abc")
    assert "só o número" in _cmd(sessao, "/cancelar 1 2")


def test_feito_e_palavras_de_confirmacao(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "tomar remédio", base, AGORA, repete_diario=True, exige_confirmacao=True)
    assert _cmd(sessao, "tomei remédio") is None  # nada pendente ainda: segue para o fluxo normal
    _disparar(sessao, base)
    assert _cmd(sessao, "Tomei o remédio!", base) == "Anotado: tomar remédio."
    assert "nada esperando" in _cmd(sessao, "/feito", base)
    assert _cmd(sessao, "/feito abc", base).startswith("Informe só o número")


@pytest.mark.parametrize("palavra", ["feito", "tomei", "fiz", "pronto", "conclui", "concluí", "Feito.", "feito!"])
def test_cada_palavra_confirma(sessao, palavra):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "algo", base, AGORA, exige_confirmacao=True)
    _disparar(sessao, base)
    assert _cmd(sessao, palavra, base) == "Anotado: algo."


def test_feito_com_numero_e_comando_com_nome_do_bot(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "a", base, AGORA, exige_confirmacao=True)
    agenda.criar(sessao, "b", base, AGORA, exige_confirmacao=True)
    _disparar(sessao, base)
    assert "mais de um" in _cmd(sessao, "/feito", base)
    assert _cmd(sessao, "/feito@meu_bot 2", base) == "Anotado: b."


def test_texto_comum_nao_e_assunto_de_lembrete(sessao):
    for entrada in ("quanto gastei em dezembro?", "", "   ", "/start", "me lembre"):
        assert _cmd(sessao, entrada) is None


def test_dado_real_no_texto_e_barrado_e_nada_e_gravado(sessao):
    resposta = _cmd(sessao, "/lembrar 17:00 pagar boleto do cpf 111.444.777-35")
    assert agenda.listar(sessao)[0].texto == "pagar boleto do cpf [CPF EDUARDO]"
    assert "111" not in agenda.listar(sessao)[0].texto and "Agendado" in resposta


def test_erro_de_negocio_desfaz(sessao):
    for i in range(50):
        _cmd(sessao, f"/lembrar 23:00 t{i}")
    assert "Já existem 50" in _cmd(sessao, "/lembrar 23:00 mais um")
    assert len(agenda.listar(sessao)) == 50


# ---------- no bot do Telegram ----------


def _bot(fabrica, agora=AGORA):
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    tg = TelegramFalso()
    relogio = {"agora": agora}
    bot = BotTelegram(tg, LLMFalso([texto("resposta da IA")]), ANON, DONO, fabrica, config, agora=lambda: relogio["agora"])
    return bot, tg, relogio


def test_bot_agenda_e_avisa_na_hora_certa(fabrica):
    bot, tg, relogio = _bot(fabrica)
    bot.processar(_msg(1, texto_="me lembre de tirar o lixo às 17h"))
    assert tg.enviadas[-1] == (DONO, "Agendado (n. 1) para 17/12 17:00.")
    assert bot.avisar_devidos() == 0
    relogio["agora"] = datetime(2026, 12, 17, 17, 0)
    assert bot.avisar_devidos() == 1
    assert tg.enviadas[-1] == (DONO, "Lembrete: tirar o lixo")
    assert bot.avisar_devidos() == 0


def test_bot_tomei_remedio_fluxo_completo(fabrica):
    bot, tg, relogio = _bot(fabrica)
    bot.processar(_msg(1, texto_="/rotina 8:00 tomar remédio"))
    relogio["agora"] = datetime(2026, 12, 18, 8, 0)
    bot.avisar_devidos()
    relogio["agora"] = datetime(2026, 12, 18, 8, 30)
    bot.avisar_devidos()
    assert "Ainda sem confirmação" in tg.enviadas[-1][1]
    bot.processar(_msg(2, texto_="tomei remédio"))
    assert tg.enviadas[-1] == (DONO, "Anotado: tomar remédio.")
    relogio["agora"] = datetime(2026, 12, 18, 9, 30)
    assert bot.avisar_devidos() == 0


def test_bot_texto_normal_continua_indo_para_a_ia_e_comando_desconhecido_para_ajuda(fabrica):
    bot, tg, _ = _bot(fabrica)
    bot.processar(_msg(1, texto_="quanto gastei?"))
    bot.processar(_msg(2, texto_="/qualquer"))
    assert tg.enviadas[0] == (DONO, "resposta da IA")
    assert "/rotina" in tg.enviadas[1][1]


def test_bot_barra_dado_real_do_dono_no_lembrete(fabrica):
    bot, tg, _ = _bot(fabrica)
    bot.processar(_msg(1, texto_="/lembrar 17:00 cpf 111.444.777-35"))
    with fabrica() as s:
        assert [x.texto for x in agenda.listar(s)] == ["cpf [CPF EDUARDO]"]


def test_rodar_manda_aviso_mesmo_sem_mensagens_e_nao_cai_se_o_envio_falha(fabrica):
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

    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    tg = Falho()
    with fabrica() as s:
        agenda.criar(s, "tirar o lixo", AGORA + timedelta(minutes=1), AGORA)
        s.commit()
    bot = BotTelegram(tg, LLMFalso([]), ANON, DONO, fabrica, config, agora=lambda: AGORA + timedelta(minutes=2))
    voltas = iter([True, True, False])
    bot.rodar(continuar=lambda: next(voltas), dormir=lambda _s: None)
    assert tg.enviadas == []  # falhou, mas o bot não caiu
    tg.falhar = False
    voltas = iter([True, False])
    bot.rodar(continuar=lambda: next(voltas), dormir=lambda _s: None)
    assert tg.enviadas == [(DONO, "Lembrete: tirar o lixo")]


def test_palavras_com_3_letras_valem_e_com_2_nao(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "comprar pao", base, AGORA, exige_confirmacao=True)
    agenda.criar(sessao, "ligar ao banco", base, AGORA, exige_confirmacao=True)
    _disparar(sessao, base)
    with pytest.raises(agenda.ConfirmacaoAmbigua):
        agenda.confirmar(sessao, base, dica="ao")  # 2 letras não bastam
    assert agenda.confirmar(sessao, base, dica="pao").texto == "comprar pao"  # 3 letras bastam


def test_confirmar_zera_os_avisos_e_cancelar_tira_da_espera(sessao):
    base = datetime(2026, 12, 18, 8, 0)
    agenda.criar(sessao, "a", base, AGORA, repete_diario=True, exige_confirmacao=True)
    agenda.criar(sessao, "b", base, AGORA, exige_confirmacao=True)
    _disparar(sessao, base)
    _disparar(sessao, base + timedelta(minutes=30))
    assert sessao.get(agenda.Lembrete, 1).avisos == 2
    assert agenda.confirmar(sessao, base, numero=1).avisos == 0
    assert agenda.cancelar(sessao, 2).aguardando is False


def test_limites_de_hora_e_minuto(sessao):
    assert "23:59" in _cmd(sessao, "/lembrar 23:59 x")
    assert "00:00" in _cmd(sessao, "/lembrar 0h x")
    assert "Hora inválida" in _cmd(sessao, "/lembrar 24:00 x")
    assert "Hora inválida" in _cmd(sessao, "/lembrar 12:60 x")


def test_data_sem_ano_que_ja_passou_vai_para_o_ano_seguinte_e_com_ano_passado_e_recusada(sessao):
    _cmd(sessao, "/lembrar 05/03 8:00 renovar")
    assert agenda.listar(sessao)[0].proximo_em == datetime(2027, 3, 5, 8, 0)
    assert "já passou" in _cmd(sessao, "/lembrar 01/01/2026 9h x")
    assert "Agendado" in _cmd(sessao, "/lembrar 17/12 18:00 hoje mesmo, sem ano")  # hoje ainda vale no mesmo ano
    assert agenda.listar(sessao)[0].proximo_em == datetime(2026, 12, 17, 18, 0)


def test_data_de_hoje_sem_ano_com_hora_passada_nao_pula_um_ano(sessao):
    assert "já passou" in _cmd(sessao, "/lembrar 17/12 8:00 x")


def test_rotina_nao_aceita_data(sessao):
    assert "não se usa data" in _cmd(sessao, "/rotina amanhã 7:00 x")


def test_natural_no_exato_minuto_atual_vai_para_amanha(sessao):
    assert "18/12 10:00" in _cmd(sessao, "me lembre de algo às 10h")


# ---------- hora em qualquer lugar da frase (o que falhou no uso real) ----------


@pytest.mark.parametrize(
    "entrada",
    [
        "/rotina remédio todos os dias as 8h00",
        "/rotina remédio todos os dias as 8h",
        "/rotina remédio todos os dias as 8:00",
        "/rotina remédio todo dia às 8h",
        "/rotina 8:00 remédio",
        "/rotina remédio 8h",
        "/rotina às 8h remédio diariamente",
    ],
)
def test_rotina_aceita_a_hora_em_qualquer_lugar(sessao, entrada):
    assert "Agendado" in _cmd(sessao, entrada)
    item = agenda.listar(sessao)[0]
    assert item.texto == "remédio" and (item.repete_diario, item.exige_confirmacao) == (True, True)
    assert item.proximo_em == datetime(2026, 12, 18, 8, 0)


def test_hora_depois_do_texto_em_lembrar_e_diario(sessao):
    assert "17/12 17:00" in _cmd(sessao, "/lembrar tirar o lixo às 17h")
    assert "18/12 07:00" in _cmd(sessao, "/diario alongar as 7h")
    assert "18/12 09:00" in _cmd(sessao, "/lembrar amanhã pagar a conta 9h")
    assert [x.texto for x in sorted(agenda.listar(sessao), key=lambda x: x.id)] == ["tirar o lixo", "alongar", "pagar a conta"]


def test_numero_solto_no_texto_nao_vira_hora(sessao):
    assert "Não entendi a hora" in _cmd(sessao, "/lembrar tomar 2 comprimidos")
    assert "17/12 17:00" in _cmd(sessao, "/lembrar tomar 2 comprimidos às 17")  # depois de 'às' vale
    assert agenda.listar(sessao)[0].texto == "tomar 2 comprimidos"


def test_so_a_hora_sem_texto_e_texto_so_de_todo_dia(sessao):
    assert "Faltou o texto" in _cmd(sessao, "/rotina às 8h")
    assert "Faltou o texto" in _cmd(sessao, "/rotina todos os dias 8h")
    assert agenda.listar(sessao) == []


def test_numero_solto_vale_no_comeco_ou_depois_de_as(sessao):
    assert "17/12 17:00" in _cmd(sessao, "/lembrar 17 tirar lixo")  # no começo
    assert "18/12 08:00" in _cmd(sessao, "/lembrar às 8 comprar pão")  # depois de 'às', mesmo no meio
    assert [x.texto for x in sorted(agenda.listar(sessao), key=lambda x: x.id)] == ["tirar lixo", "comprar pão"]


def test_palavra_a_no_fim_do_texto_nao_e_tirada_quando_a_hora_esta_no_comeco(sessao):
    _cmd(sessao, "/lembrar 17:00 tomar vitamina a")
    assert agenda.listar(sessao)[0].texto == "tomar vitamina a"


def test_todo_dia_so_sai_do_texto_em_diario_e_rotina(sessao):
    _cmd(sessao, "/lembrar 17:00 ligar todo dia")
    _cmd(sessao, "/diario 7:00 alongar todo dia")
    _cmd(sessao, "/rotina 8:00 remédio todos os dias")
    assert [x.texto for x in sorted(agenda.listar(sessao), key=lambda x: x.id)] == ["ligar todo dia", "alongar", "remédio"]


# ---------- editar ----------


def test_editar_troca_tudo_e_zera_a_cobranca(sessao):
    x = agenda.criar(sessao, "antigo", AGORA + timedelta(hours=1), AGORA, exige_confirmacao=True)
    x.aguardando, x.avisos = True, 2
    novo = AGORA + timedelta(days=2)
    y = agenda.editar(sessao, x.id, "  novo   texto ", novo, AGORA, repete_diario=True, exige_confirmacao=False)
    assert y is x
    assert (x.texto, x.base_em, x.proximo_em, x.repete_diario, x.exige_confirmacao) == ("novo texto", novo, novo, True, False)
    assert (x.aguardando, x.avisos, x.estado) == (False, 0, "ativo")


@pytest.mark.parametrize("texto_", ["", "   ", "x" * 81])
def test_editar_recusa_texto_invalido_e_nao_muda_nada(sessao, texto_):
    x = agenda.criar(sessao, "ok", AGORA + timedelta(hours=1), AGORA)
    with pytest.raises(agenda.LembreteInvalido):
        agenda.editar(sessao, x.id, texto_, AGORA + timedelta(hours=2), AGORA, False, False)
    assert x.texto == "ok"


def test_editar_aceita_80_caracteres_e_recusa_horario_passado_ou_igual_a_agora(sessao):
    x = agenda.criar(sessao, "ok", AGORA + timedelta(hours=1), AGORA)
    agenda.editar(sessao, x.id, "x" * 80, AGORA + timedelta(minutes=1), AGORA, False, False)
    for quando in (AGORA, AGORA - timedelta(minutes=1)):
        with pytest.raises(agenda.LembreteInvalido):
            agenda.editar(sessao, x.id, "y", quando, AGORA, False, False)
    assert x.texto == "x" * 80


def test_editar_so_lembrete_ativo(sessao):
    x = agenda.criar(sessao, "ok", AGORA + timedelta(hours=1), AGORA)
    agenda.cancelar(sessao, x.id)
    for numero in (x.id, 999):
        with pytest.raises(agenda.LembreteNaoEncontrado):
            agenda.editar(sessao, numero, "y", AGORA + timedelta(hours=2), AGORA, False, False)
