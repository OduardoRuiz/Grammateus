"""Lembretes pedidos em linguagem livre (IA). LLM FALSO; os comandos continuam funcionando em paralelo."""

import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError

from grammateus.canais.telegram import AVISO_DO_CANAL, PEDIDO_DE_SIM, BotTelegram, registro_agregado, registro_do_telegram
from grammateus.modulos.lembretes import ferramentas as ferr
from grammateus.modulos.lembretes.servicos import agenda
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import ArgumentosInvalidos, ConfirmacaoNecessaria
from tests.llm_falso import LLMFalso, chamada, texto
from tests.test_telegram import DONO, TelegramFalso, _msg

AGORA = datetime(2026, 12, 17, 10, 0)
ANON = Anonimizador({"CPF_EDUARDO": "111.444.777-35"})
CONFIG = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))


@pytest.fixture
def fabrica():
    motor = criar_motor()
    criar_tabelas(motor)
    return criar_fabrica_sessao(motor)


@pytest.fixture
def sessao(fabrica):
    with fabrica() as s:
        yield s


def _ctx(sessao, agora=AGORA):
    return Contexto(sessao=sessao, hoje=agora.date(), config=CONFIG, agora=agora)


def _pedir(args: dict) -> str:
    return json.dumps(args)


# ---------- argumentos ----------


@pytest.mark.parametrize(
    "args",
    [
        {"texto": "x"},  # sem quando
        {"texto": "x", "data": "2026-12-20"},  # data sem hora
        {"texto": "x", "hora": "17:00", "em_minutos": 5},  # os dois jeitos
        {"texto": "x", "data": "2026-12-20", "em_minutos": 5},
        {"texto": "x", "em_minutos": 0},
        {"texto": "x", "em_minutos": 60 * 24 * 365 + 1},
        {"texto": "", "hora": "17:00"},
        {"texto": "x" * 81, "hora": "17:00"},
        {"texto": "x", "hora": "17:00", "id": 3},  # a IA nunca manda id
        {"texto": "x", "hora": "25:00"},
    ],
)
def test_pedido_invalido(args):
    with pytest.raises(ValidationError):
        ferr.ArgsCriarLembrete.model_validate(args)


@pytest.mark.parametrize(
    "args",
    [{"texto": "x", "hora": "17:00"}, {"texto": "x" * 80, "hora": "17:00:00"}, {"texto": "x", "data": "2026-12-20", "hora": "09:30"},
     {"texto": "x", "em_minutos": 1}, {"texto": "x", "em_minutos": 60 * 24 * 365}],
)
def test_pedido_valido(args):
    ferr.ArgsCriarLembrete.model_validate(args)


def test_quando_do_pedido():
    def q(**kw):
        return ferr.quando_do_pedido(ferr.ArgsCriarLembrete(texto="x", **kw), AGORA)

    assert q(hora=time(17, 0)) == datetime(2026, 12, 17, 17, 0)
    assert q(hora=time(8, 0)) == datetime(2026, 12, 18, 8, 0)  # já passou: amanhã
    assert q(hora=time(10, 0)) == datetime(2026, 12, 18, 10, 0)  # igual a agora conta como passado
    assert q(hora=time(9, 0), data=date(2026, 12, 20)) == datetime(2026, 12, 20, 9, 0)
    assert q(hora=time(8, 0), data=date(2026, 12, 17)) == datetime(2026, 12, 17, 8, 0)  # data explícita não pula (o serviço recusa)
    assert q(em_minutos=120) == datetime(2026, 12, 17, 12, 0)
    assert q(hora=time(17, 0, 45)) == datetime(2026, 12, 17, 17, 0)  # segundos descartados


# ---------- registro ----------


def test_registro_do_telegram_tem_agregadas_mais_lembretes_e_o_agregado_puro_continua_puro():
    nomes = {d["function"]["name"] for d in registro_do_telegram().descricoes()}
    assert {"total_do_mes", "listar_lembretes", "criar_lembrete", "cancelar_lembrete"} <= nomes
    assert "maiores_gastos" not in nomes and "reclassificar_categoria" not in nomes
    puro = {d["function"]["name"] for d in registro_agregado().descricoes()}
    assert not puro & {"listar_lembretes", "criar_lembrete", "cancelar_lembrete"}


def test_criar_e_cancelar_gravam_e_listar_nao():
    por_nome = {f.nome: f for f in ferr.FERRAMENTAS}
    assert por_nome["criar_lembrete"].grava and por_nome["cancelar_lembrete"].grava
    assert not por_nome["listar_lembretes"].grava


def test_criar_pela_ia_exige_confirmacao_e_nao_grava_antes(sessao):
    registro = registro_do_telegram()
    with pytest.raises(ConfirmacaoNecessaria):
        registro.executar("criar_lembrete", _pedir({"texto": "lixo", "hora": "17:00"}), _ctx(sessao))
    assert agenda.listar(sessao) == []
    r = registro.executar("criar_lembrete", _pedir({"texto": "lixo", "hora": "17:00"}), _ctx(sessao), confirmado=True)
    assert r == {"agendado_para": "17/12/2026 17:00", "texto": "lixo", "mensagem": "Agendado para hoje às 17:00: «lixo»."}
    assert [x.texto for x in agenda.listar(sessao)] == ["lixo"]


def test_ferramentas_recusam_campo_estranho(sessao):
    with pytest.raises(ArgumentosInvalidos):
        registro_do_telegram().executar("cancelar_lembrete", _pedir({"trecho": "lixo", "id": 1}), _ctx(sessao), confirmado=True)


def test_sem_relogio_nao_agenda(sessao):
    ctx = Contexto(sessao=sessao, hoje=AGORA.date(), config=CONFIG)
    with pytest.raises(ferr.SemRelogio):
        registro_do_telegram().executar("criar_lembrete", _pedir({"texto": "x", "hora": "17:00"}), ctx, confirmado=True)


def test_rotina_pela_ia_e_horario_passado_com_data_explicita(sessao):
    registro = registro_do_telegram()
    registro.executar(
        "criar_lembrete", _pedir({"texto": "remedio", "hora": "08:00", "repete_diario": True, "exige_confirmacao": True}), _ctx(sessao), confirmado=True
    )
    item = agenda.listar(sessao)[0]
    assert (item.repete_diario, item.exige_confirmacao, item.proximo_em) == (True, True, datetime(2026, 12, 18, 8, 0))
    with pytest.raises(agenda.LembreteInvalido):
        registro.executar("criar_lembrete", _pedir({"texto": "x", "data": "2026-12-17", "hora": "08:00"}), _ctx(sessao), confirmado=True)


def test_listar_e_cancelar_por_palavras(sessao):
    agenda.criar(sessao, "tirar o lixo", AGORA + timedelta(hours=2), AGORA)
    agenda.criar(sessao, "pagar a conta de luz", AGORA + timedelta(hours=1), AGORA, repete_diario=True)
    agenda.criar(sessao, "pagar a conta de agua", AGORA + timedelta(hours=3), AGORA)
    registro = registro_do_telegram()
    lista = registro.executar("listar_lembretes", "{}", _ctx(sessao))["lembretes"]
    assert [x["texto"] for x in lista] == ["pagar a conta de luz", "tirar o lixo", "pagar a conta de agua"]
    assert lista[0] == {"texto": "pagar a conta de luz", "proximo_aviso": "17/12/2026 11:00", "todo_dia": True, "cobra_feito": False, "aguardando_feito": False}
    assert "id" not in lista[0]
    with pytest.raises(agenda.ConfirmacaoAmbigua):
        registro.executar("cancelar_lembrete", _pedir({"trecho": "pagar conta"}), _ctx(sessao), confirmado=True)
    with pytest.raises(agenda.LembreteNaoEncontrado):
        registro.executar("cancelar_lembrete", _pedir({"trecho": "dentista"}), _ctx(sessao), confirmado=True)
    with pytest.raises(agenda.LembreteNaoEncontrado, match="pelo menos 3"):
        registro.executar("cancelar_lembrete", _pedir({"trecho": "de a"}), _ctx(sessao), confirmado=True)
    r = registro.executar("cancelar_lembrete", _pedir({"trecho": "LIXO"}), _ctx(sessao), confirmado=True)
    assert r == {"cancelado": "tirar o lixo", "mensagem": "Cancelado: «tirar o lixo»."}
    assert len(agenda.listar(sessao)) == 2


# ---------- no bot ----------


def _bot(fabrica, respostas, agora=AGORA):
    tg = TelegramFalso()
    llm = LLMFalso(respostas)
    relogio = {"agora": agora}
    bot = BotTelegram(tg, llm, ANON, DONO, fabrica, CONFIG, hoje=lambda: relogio["agora"].date(), agora=lambda: relogio["agora"])
    return bot, tg, llm, relogio


def _pedido_de_lembrete(texto_="lixo", **extra):
    return [chamada("criar_lembrete", _pedir({"texto": texto_, "hora": "17:00", **extra}))]


def _lembretes(fabrica):
    with fabrica() as s:
        return [(x.texto, x.proximo_em) for x in agenda.listar(s)]


def test_ia_pede_e_so_grava_depois_do_sim(fabrica):
    bot, tg, _, _ = _bot(fabrica, _pedido_de_lembrete())
    bot.processar(_msg(1, texto_="me avisa do lixo no fim da tarde, umas 5"))
    resposta = tg.enviadas[-1][1]
    assert resposta == "Posso fazer isto: Agendar «lixo» para hoje às 17:00. Você confirma?" + PEDIDO_DE_SIM
    assert _lembretes(fabrica) == []  # ainda não gravou
    bot.processar(_msg(2, texto_="Sim!"))
    assert tg.enviadas[-1] == (DONO, "Agendado para hoje às 17:00: «lixo».")
    assert _lembretes(fabrica) == [("lixo", datetime(2026, 12, 17, 17, 0))]


@pytest.mark.parametrize("negativa", ["não", "Nao", "cancela", "n"])
def test_nao_cancela_o_pedido(fabrica, negativa):
    bot, tg, _, _ = _bot(fabrica, [*_pedido_de_lembrete(), texto("sem pedido")])
    bot.processar(_msg(1, texto_="me avisa do lixo às 17h"))
    bot.processar(_msg(2, texto_=negativa))
    assert tg.enviadas[-1] == (DONO, "Tudo bem, não executei nada.")
    bot.processar(_msg(3, texto_="sim"))  # o pedido morreu: "sim" solto não executa nada
    assert _lembretes(fabrica) == [] and "Agendado" not in tg.enviadas[-1][1]


def test_outro_assunto_descarta_o_pedido_e_segue_normal(fabrica):
    bot, tg, _, _ = _bot(fabrica, [*_pedido_de_lembrete(), texto("resposta nova"), texto("sem pedido")])
    bot.processar(_msg(1, texto_="me avisa do lixo às 17h"))
    bot.processar(_msg(2, texto_="outra pergunta qualquer"))
    assert tg.enviadas[-1] == (DONO, "resposta nova")
    bot.processar(_msg(3, texto_="sim"))
    assert _lembretes(fabrica) == []


def test_comando_depois_do_pedido_descarta_o_pedido_e_executa_o_comando(fabrica):
    bot, tg, _, _ = _bot(fabrica, [*_pedido_de_lembrete(), texto("sem pedido")])
    bot.processar(_msg(1, texto_="me avisa do lixo às 17h"))
    bot.processar(_msg(2, texto_="/lembrar 18:00 jantar"))
    assert "Agendado" in tg.enviadas[-1][1]
    bot.processar(_msg(3, texto_="sim"))
    assert _lembretes(fabrica) == [("jantar", datetime(2026, 12, 17, 18, 0))]


def test_sim_sem_pedido_nao_faz_nada_e_vai_para_a_ia(fabrica):
    bot, tg, llm, _ = _bot(fabrica, [texto("não entendi")])
    bot.processar(_msg(1, texto_="sim"))
    assert tg.enviadas[-1] == (DONO, "não entendi") and len(llm.recebidas) == 1


def test_pedido_vencido_nao_executa(fabrica):
    tempo = {"t": 0.0}
    bot, tg, _, _ = _bot(fabrica, _pedido_de_lembrete())
    bot._chat._relogio = lambda: tempo["t"]
    bot.processar(_msg(1, texto_="me avisa do lixo às 17h"))
    tempo["t"] = 601.0
    bot.processar(_msg(2, texto_="sim"))
    assert "não existe mais" in tg.enviadas[-1][1] and _lembretes(fabrica) == []


def test_horario_passado_e_barrado_antes_de_pedir_o_sim(fabrica):
    """Não vale pedir confirmação de algo que vai falhar: a IA recebe o erro e explica."""
    bot, tg, llm, _ = _bot(
        fabrica,
        [chamada("criar_lembrete", _pedir({"texto": "x", "data": "2026-12-17", "hora": "08:00"})), texto("Esse horário já passou. Qual outro?")],
    )
    bot.processar(_msg(1, texto_="lembra de x hoje às 8h"))
    assert tg.enviadas[-1] == (DONO, "Esse horário já passou. Qual outro?")
    assert "já passou" in json.dumps(llm.recebidas[1], ensure_ascii=False) and bot._pendente is None


def test_cancelar_pela_ia(fabrica):
    with fabrica() as s:
        agenda.criar(s, "tirar o lixo", AGORA + timedelta(hours=1), AGORA)
        s.commit()
    bot, tg, _, _ = _bot(fabrica, [chamada("cancelar_lembrete", _pedir({"trecho": "lixo"})), texto("ok")])
    bot.processar(_msg(1, texto_="não precisa mais lembrar do lixo"))
    assert tg.enviadas[-1][1].startswith("Posso fazer isto: Cancelar o lembrete «tirar o lixo». Você confirma?")
    assert len(_lembretes(fabrica)) == 1
    bot.processar(_msg(2, texto_="sim"))
    assert tg.enviadas[-1] == (DONO, "Cancelado: «tirar o lixo».") and _lembretes(fabrica) == []


def test_listar_pela_ia_nao_pede_confirmacao(fabrica):
    with fabrica() as s:
        agenda.criar(s, "tirar o lixo", AGORA + timedelta(hours=1), AGORA)
        s.commit()
    bot, tg, llm, _ = _bot(fabrica, [chamada("listar_lembretes"), texto("Você tem um lembrete.")])
    bot.processar(_msg(1, texto_="o que tenho agendado?"))
    assert tg.enviadas[-1] == (DONO, "Você tem um lembrete.")
    assert "tirar o lixo" in json.dumps(llm.recebidas[1])  # o resultado voltou à IA


def test_ia_nao_pode_dizer_que_agendou_sem_confirmacao(fabrica):
    bot, tg, llm, _ = _bot(fabrica, [texto("Pronto, agendei o lembrete!"), texto("Quer que eu agende? Qual hora?")])
    bot.processar(_msg(1, texto_="me lembra de algo"))
    assert tg.enviadas[-1] == (DONO, "Quer que eu agende? Qual hora?")
    assert "agendei" not in tg.enviadas[-1][1] and len(llm.recebidas) == 2


def test_pergunta_anonimizada_antes_de_ir_para_a_ia(fabrica):
    bot, _, llm, _ = _bot(fabrica, [texto("ok")])
    bot.processar(_msg(1, texto_="me lembra do boleto do cpf 111.444.777-35"))
    assert "111.444.777-35" not in json.dumps(llm.recebidas) and "[CPF EDUARDO]" in json.dumps(llm.recebidas)


def test_o_aviso_do_canal_orienta_sobre_lembretes_e_o_prompt_leva_o_horario_do_sistema(fabrica):
    assert "em_minutos" in AVISO_DO_CANAL and "'sim'" in AVISO_DO_CANAL
    bot, _, llm, _ = _bot(fabrica, [texto("ok")])
    bot.processar(_msg(1, texto_="oi"))
    assert "Hoje é 2026-12-17" in llm.recebidas[0][0]["content"]


def test_comandos_continuam_funcionando_com_a_ia_ligada(fabrica):
    bot, tg, llm, relogio = _bot(fabrica, [])
    bot.processar(_msg(1, texto_="me lembre de tirar o lixo às 17h"))
    assert tg.enviadas[-1] == (DONO, "Agendado (n. 1) para 17/12 17:00.") and llm.recebidas == []
    relogio["agora"] = datetime(2026, 12, 17, 17, 0)
    assert bot.avisar_devidos() == 1


def test_padroes_do_pedido_sao_lembrete_unico_sem_cobranca():
    args = ferr.ArgsCriarLembrete(texto="x", hora=time(9, 0))
    assert (args.repete_diario, args.exige_confirmacao, args.data, args.em_minutos) == (False, False, None, None)


@pytest.mark.parametrize(("trecho", "ok"), [("ab", False), ("abc", True), ("a" * 80, True), ("a" * 81, False)])
def test_limite_do_trecho(trecho, ok):
    if ok:
        ferr.ArgsCancelarLembrete(trecho=trecho)
    else:
        with pytest.raises(ValidationError):
            ferr.ArgsCancelarLembrete(trecho=trecho)


def test_trecho_com_exatamente_as_palavras_do_lembrete_acha(sessao):
    agenda.criar(sessao, "tirar lixo", AGORA + timedelta(hours=1), AGORA)
    assert agenda.achar_por_trecho(sessao, "tirar lixo").texto == "tirar lixo"


# ---------- contratos no Telegram (só carência e cancelamento) ----------


def test_telegram_tem_carencia_e_cancelamento_mas_nao_o_texto_do_contrato():
    from grammateus.canais.telegram import FERRAMENTAS_DE_CONTRATO

    nomes = {d["function"]["name"] for d in registro_do_telegram().descricoes()}
    assert FERRAMENTAS_DE_CONTRATO == {"listar_contratos", "carencia_cumprida", "custo_cancelamento"}
    assert FERRAMENTAS_DE_CONTRATO <= nomes
    assert "buscar_no_contrato" not in nomes and "ficha_do_contrato" not in nomes
    assert "só há carência" in AVISO_DO_CANAL


def test_carencia_pelo_bot_usa_o_calculo_do_codigo(fabrica):
    from grammateus.modulos.contratos.servicos import fichas
    from grammateus.modulos.contratos.servicos.ingestao import importar_contrato
    from tests.contrato_falso import TEXTO, resposta_ficha

    with fabrica() as s:
        importar_contrato(s, ANON, LLMFalso([resposta_ficha()]), None, TEXTO.encode(), ".md", "plano_saude", "plano", date(2026, 7, 10))
        fichas.aprovar_ficha(s, "plano_saude")
        s.commit()
    bot, tg, llm, _ = _bot(
        fabrica,
        [chamada("carencia_cumprida", _pedir({"contrato": "plano_saude", "procedimento": "parto"})), texto("O parto libera em 2026-11-06.")],
    )
    bot.processar(_msg(1, texto_="já saí da carência do parto?"))
    assert tg.enviadas[-1] == (DONO, "O parto libera em 2026-11-06.")
    assert "2026-11-06" in json.dumps(llm.recebidas[1])  # a data veio da ferramenta, não da IA


# ---------- frases legíveis ----------


@pytest.mark.parametrize(
    ("quando", "esperado"),
    [
        (datetime(2026, 12, 17, 23, 0), "hoje"),
        (datetime(2026, 12, 18, 0, 5), "amanhã"),
        (datetime(2026, 12, 19, 9, 0), "sábado, 19/12"),
        (datetime(2026, 12, 21, 9, 0), "segunda, 21/12"),
        (datetime(2026, 12, 20, 9, 0), "domingo, 20/12"),
        (datetime(2027, 1, 4, 9, 0), "segunda, 04/01/2027"),
    ],
)
def test_rotulo_do_dia(quando, esperado):
    assert ferr.rotulo_do_dia(quando, AGORA) == esperado


def test_pedido_descreve_rotina_e_dia_da_semana(sessao):
    registro = registro_do_telegram()
    args = {"texto": "remédio", "hora": "08:00", "repete_diario": True, "exige_confirmacao": True}
    with pytest.raises(ConfirmacaoNecessaria) as erro:
        registro.executar("criar_lembrete", _pedir(args), _ctx(sessao))
    assert erro.value.resumo == "Agendar «remédio» para amanhã às 08:00. Repete todo dia. Vou cobrar o 'feito'."
    with pytest.raises(ConfirmacaoNecessaria) as erro:
        registro.executar("criar_lembrete", _pedir({"texto": "dentista", "data": "2026-12-23", "hora": "09:30"}), _ctx(sessao))
    assert erro.value.resumo == "Agendar «dentista» para quarta, 23/12 às 09:30."


def test_pedir_para_cancelar_o_que_nao_existe_ou_e_ambiguo_nao_pede_o_sim(sessao):
    agenda.criar(sessao, "pagar conta de luz", AGORA + timedelta(hours=1), AGORA)
    agenda.criar(sessao, "pagar conta de agua", AGORA + timedelta(hours=2), AGORA)
    registro = registro_do_telegram()
    with pytest.raises(agenda.ConfirmacaoAmbigua):
        registro.executar("cancelar_lembrete", _pedir({"trecho": "pagar conta"}), _ctx(sessao))
    with pytest.raises(agenda.LembreteNaoEncontrado):
        registro.executar("cancelar_lembrete", _pedir({"trecho": "dentista"}), _ctx(sessao))


def test_ferramenta_sem_descricao_ou_com_descricao_quebrada_cai_no_resumo_generico(sessao):
    from pydantic import BaseModel

    from grammateus.nucleo.ferramentas import Ferramenta, RegistroFerramentas

    class Args(BaseModel):
        x: int = 1

    def quebrada(_c, _a):
        raise RuntimeError("bug")

    registro = RegistroFerramentas()
    registro.registrar(Ferramenta("g1", "d", Args, lambda c, a: {}, grava=True))
    registro.registrar(Ferramenta("g2", "d", Args, lambda c, a: {}, grava=True, descrever=quebrada))
    for nome in ("g1", "g2"):
        with pytest.raises(ConfirmacaoNecessaria) as erro:
            registro.executar(nome, "{}", None)
        assert erro.value.resumo is None


def test_pedido_para_o_exato_minuto_de_agora_ja_passou(sessao):
    registro = registro_do_telegram()
    with pytest.raises(agenda.LembreteInvalido):
        registro.executar("criar_lembrete", _pedir({"texto": "x", "data": "2026-12-17", "hora": "10:00"}), _ctx(sessao))
    with pytest.raises(ConfirmacaoNecessaria):  # um minuto depois já vale
        registro.executar("criar_lembrete", _pedir({"texto": "x", "data": "2026-12-17", "hora": "10:01"}), _ctx(sessao))
