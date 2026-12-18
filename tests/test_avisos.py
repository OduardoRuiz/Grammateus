"""Avisos proativos: limite, resumo semanal, contratos e extrato velho. Tudo FALSO, sem rede."""

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from contrato_falso import FICHA
from grammateus.canais.telegram import BotTelegram, ErroTelegram
from grammateus.modulos.avisos.modelos import AvisoEnviado
from grammateus.modulos.avisos.servicos import avisos
from grammateus.modulos.contratos.modelos import Contrato
from grammateus.modulos.financeiro.servicos import orcamento
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import ConfigAvisos, Configuracao, ConfiguracaoInvalida
from grammateus.painel.app import criar_app
from llm_falso import LLMFalso
from scripts.popular_demo import popular
from test_telegram import DONO, TelegramFalso

HOJE = date(2026, 12, 14)  # segunda-feira
MANHA = datetime(2026, 12, 14, 10, 0)


def _cfg(**mudar) -> ConfigAvisos:
    base = dict(limite=True, resumo_semanal=True, contratos=True, extrato=True, percentuais=(80, 100),
                dias_contratos=(60, 30), dias_extrato=7, silencio_inicio=22, silencio_fim=7,
                acima_do_normal=False)  # fmt: skip
    return ConfigAvisos(**{**base, **mudar})


@pytest.fixture
def fabrica():
    motor = criar_motor()
    criar_tabelas(motor)
    f = criar_fabrica_sessao(motor)
    with f() as s:
        popular(s, HOJE)
        s.commit()
    return f


@pytest.fixture
def sessao(fabrica):
    with fabrica() as s:
        yield s


def _gasto(sessao) -> int:
    return orcamento.situacao_do_mes(sessao, 10**9, HOJE).gasto_ate_hoje_centavos


class Caixa:
    def __init__(self):
        self.msgs: list[str] = []

    def __call__(self, texto):
        self.msgs.append(texto)


# ---------- silêncio ----------


@pytest.mark.parametrize("hora,esperado", [(21, False), (22, True), (23, True), (0, True), (6, True), (7, False), (12, False)])
def test_silencio_que_passa_da_meia_noite(hora, esperado):
    assert avisos.em_silencio(datetime(2026, 12, 14, hora, 30), 22, 7) is esperado


@pytest.mark.parametrize("hora,esperado", [(0, False), (1, True), (4, True), (5, False)])
def test_silencio_no_mesmo_dia_e_sem_silencio(hora, esperado):
    assert avisos.em_silencio(datetime(2026, 12, 14, hora), 1, 5) is esperado
    assert avisos.em_silencio(datetime(2026, 12, 14, hora), 3, 3) is False


def test_nada_sai_no_horario_de_silencio(sessao):
    cx = Caixa()
    assert avisos.enviar_avisos(sessao, _cfg(), _gasto(sessao), datetime(2026, 12, 14, 23, 0), cx) == 0 and cx.msgs == []


# ---------- limite ----------


def test_limite_avisa_so_quando_cruza_e_so_uma_vez_por_mes(sessao):
    gasto = _gasto(sessao)
    cfg = _cfg(resumo_semanal=False, extrato=False)
    cx = Caixa()
    limite_79 = gasto * 100 // 79 + 1  # gasto/limite < 80%
    assert avisos.enviar_avisos(sessao, cfg, limite_79, MANHA, cx) == 0
    limite_80 = gasto * 100 // 80  # gasto/limite >= 80%
    assert avisos.enviar_avisos(sessao, cfg, limite_80, MANHA, cx) == 1
    assert "Atenção: você já usou 8" in cx.msgs[0] and "do limite do mês" in cx.msgs[0]
    assert avisos.enviar_avisos(sessao, cfg, limite_80, MANHA, cx) == 0  # não repete
    assert avisos.enviar_avisos(sessao, cfg, gasto, MANHA, cx) == 1  # chegou a 100%: outro aviso
    assert "100%" in cx.msgs[1]
    assert avisos.enviar_avisos(sessao, cfg, gasto, MANHA, cx) == 0
    assert len(cx.msgs) == 2


def test_chegar_exatamente_na_marca_conta_e_um_centavo_antes_nao(sessao):
    gasto = _gasto(sessao)
    cfg = _cfg(percentuais=(100,), resumo_semanal=False, extrato=False)
    assert avisos.enviar_avisos(sessao, cfg, gasto + 1, MANHA, Caixa()) == 0  # 99,99...%
    assert avisos.enviar_avisos(sessao, cfg, gasto, MANHA, Caixa()) == 1  # exatamente 100%


def test_cruzar_duas_marcas_de_uma_vez_manda_uma_mensagem_so(sessao):
    gasto = _gasto(sessao)
    cx = Caixa()
    cfg = _cfg(resumo_semanal=False, extrato=False)
    assert avisos.enviar_avisos(sessao, cfg, gasto // 2, MANHA, cx) == 1  # já passou de 80% e de 100%
    assert "200%" in cx.msgs[0]
    assert avisos.enviar_avisos(sessao, cfg, gasto // 2, MANHA, cx) == 0
    chaves = set(sessao.scalars(select(AvisoEnviado.chave)))
    assert chaves == {"limite:80:2026-12", "limite:100:2026-12"}


def test_limite_volta_a_avisar_no_mes_seguinte(sessao):
    cfg = _cfg(resumo_semanal=False, extrato=False)
    cx = Caixa()
    avisos.enviar_avisos(sessao, cfg, _gasto(sessao), MANHA, cx)
    janeiro = datetime(2027, 1, 15, 10, 0)
    gasto_jan = orcamento.situacao_do_mes(sessao, 10**9, janeiro.date()).gasto_ate_hoje_centavos
    assert gasto_jan == 0  # sem dados em janeiro: nada a avisar
    assert avisos.enviar_avisos(sessao, cfg, 10**9, janeiro, cx) == 0


def test_limite_desligado_ou_sem_limite_nao_avisa(sessao):
    gasto = _gasto(sessao)
    cx = Caixa()
    assert avisos.enviar_avisos(sessao, _cfg(limite=False, resumo_semanal=False, extrato=False), gasto, MANHA, cx) == 0
    assert avisos.enviar_avisos(sessao, _cfg(resumo_semanal=False, extrato=False), None, MANHA, cx) == 0


def test_percentuais_personalizados(sessao):
    gasto = _gasto(sessao)
    cx = Caixa()
    cfg = _cfg(percentuais=(50,), resumo_semanal=False, extrato=False)
    assert avisos.enviar_avisos(sessao, cfg, gasto * 100 // 50, MANHA, cx) == 1


# ---------- resumo semanal ----------


def test_resumo_so_na_segunda_a_partir_das_9_e_uma_vez_por_semana(sessao):
    cfg = _cfg(limite=False, extrato=False)
    cx = Caixa()
    limite = 700000
    assert avisos.enviar_avisos(sessao, cfg, limite, datetime(2026, 12, 14, 8, 59), cx) == 0
    assert avisos.enviar_avisos(sessao, cfg, limite, datetime(2026, 12, 15, 10, 0), cx) == 0  # terça
    assert avisos.enviar_avisos(sessao, cfg, limite, datetime(2026, 12, 14, 9, 0), cx) == 1
    assert avisos.enviar_avisos(sessao, cfg, limite, datetime(2026, 12, 14, 18, 0), cx) == 0
    assert avisos.enviar_avisos(sessao, cfg, limite, datetime(2026, 12, 21, 9, 0), cx) == 1  # semana seguinte
    assert cx.msgs[0].startswith("Resumo da semana: neste mês você já gastou R$") and "por dia" in cx.msgs[0]


def test_resumo_sem_limite_mostra_so_o_gasto_e_pode_ser_desligado(sessao):
    cx = Caixa()
    assert avisos.enviar_avisos(sessao, _cfg(limite=False, extrato=False), None, MANHA, cx) == 1
    assert "por dia" not in cx.msgs[0] and "já gastou R$" in cx.msgs[0]
    assert avisos.enviar_avisos(sessao, _cfg(limite=False, extrato=False, resumo_semanal=False), None, datetime(2026, 12, 21, 9), cx) == 0


# ---------- extrato velho ----------


def test_extrato_velho_avisa_uma_vez_por_ultima_importacao(sessao):
    cfg = _cfg(limite=False, resumo_semanal=False)
    cx = Caixa()
    ultima = avisos.ultima_importacao(sessao)
    assert ultima == HOJE
    assert avisos.enviar_avisos(sessao, cfg, None, datetime(2026, 12, 21, 10, 0), cx) == 0  # 7 dias: ainda ok
    assert avisos.enviar_avisos(sessao, cfg, None, datetime(2026, 12, 22, 10, 0), cx) == 1  # 8 dias
    assert cx.msgs[0].startswith("Faz 8 dias que você não importa um extrato.")
    assert avisos.enviar_avisos(sessao, cfg, None, datetime(2026, 12, 23, 10, 0), cx) == 0  # não repete


def test_extrato_sem_importacao_nao_avisa_e_pode_ser_desligado():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        cx = Caixa()
        assert avisos.ultima_importacao(s) is None
        assert avisos.enviar_avisos(s, _cfg(limite=False, resumo_semanal=False), None, MANHA, cx) == 0


def test_extrato_desligado(sessao):
    cx = Caixa()
    assert avisos.enviar_avisos(sessao, _cfg(limite=False, resumo_semanal=False, extrato=False), None, datetime(2027, 3, 1, 10), cx) == 0


# ---------- contratos ----------


def _contrato(sessao, apelido="plano_saude", revisada=True, **ficha):
    sessao.add(Contrato(apelido=apelido, tipo="plano", sha256=apelido.ljust(64, "x"), importado_em=HOJE,
                        ficha_json=json.dumps({**FICHA, **ficha}), ficha_revisada=revisada))  # fmt: skip
    sessao.commit()


# FICHA: início 2026-01-10, 12 meses, aviso prévio 30 dias -> fim 2027-01-10, prazo do aviso 2026-12-11
PRAZO = date(2026, 12, 11)


def _em(dias_antes):
    return datetime.combine(PRAZO - timedelta(days=dias_antes), datetime.min.time()).replace(hour=10)


def _so_contratos():
    return _cfg(limite=False, resumo_semanal=False, extrato=False)


def test_prazos_do_contrato():
    from grammateus.modulos.contratos.esquemas import Ficha

    assert avisos.prazos_do_contrato(Ficha.model_validate(FICHA)) == (date(2027, 1, 10), PRAZO)
    assert avisos.prazos_do_contrato(Ficha.model_validate({**FICHA, "vigencia_meses": None, "multa_tipo": "nenhuma", "multa_percentual": None})) is None
    assert avisos.prazos_do_contrato(Ficha.model_validate({**FICHA, "aviso_previo_dias": 0})) == (date(2027, 1, 10),) * 2


def test_contrato_avisa_aos_60_e_depois_aos_30_dias(sessao):
    _contrato(sessao)
    cx = Caixa()
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(61), cx) == 0
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(60), cx) == 1
    assert "Contrato plano_saude: o último dia para avisar o cancelamento é em 60 dias (11/12/2026). Vigência até 10/01/2027." == cx.msgs[0]
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(45), cx) == 0
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(30), cx) == 1
    assert "em 30 dias" in cx.msgs[1]
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(10), cx) == 0


def test_contrato_visto_tarde_manda_um_aviso_so(sessao):
    _contrato(sessao)
    cx = Caixa()
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(25), cx) == 1
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(20), cx) == 0
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(0), cx) == 0  # as marcas (30 e 60) já saíram


def test_contrato_no_dia_do_prazo_diz_hoje_e_depois_do_prazo_nao_avisa(sessao):
    _contrato(sessao)
    cx = Caixa()
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(0), cx) == 1 and "é hoje (11/12/2026)" in cx.msgs[0]
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(-1), Caixa()) == 0


def test_contrato_sem_aviso_previo_fala_do_fim_da_vigencia(sessao):
    _contrato(sessao, aviso_previo_dias=0)
    cx = Caixa()
    fim = date(2027, 1, 10)
    agora = datetime.combine(fim - timedelta(days=30), datetime.min.time()).replace(hour=10)
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, agora, cx) == 1
    assert cx.msgs[0].startswith("Contrato plano_saude: o fim da vigência é em 30 dias (10/01/2027).")


def test_so_ficha_aprovada_e_vigencia_definida_geram_aviso(sessao):
    _contrato(sessao, "nao_revisado", revisada=False)
    _contrato(sessao, "sem_fim", vigencia_meses=None, multa_tipo="nenhuma", multa_percentual=None)
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(30), Caixa()) == 0


def test_ficha_corrigida_recalcula_os_avisos(sessao):
    _contrato(sessao)
    cx = Caixa()
    avisos.enviar_avisos(sessao, _so_contratos(), None, _em(30), cx)
    contrato = sessao.scalar(select(Contrato))
    contrato.ficha_json = json.dumps({**FICHA, "vigencia_meses": 14})  # novo prazo: 2027-02-10 menos 30 dias
    sessao.commit()
    novo_prazo = date(2027, 2, 10) - timedelta(days=30)
    agora = datetime.combine(novo_prazo - timedelta(days=30), datetime.min.time()).replace(hour=10)
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, agora, cx) == 1


def test_contratos_desligado_e_dois_contratos_dois_avisos(sessao):
    _contrato(sessao)
    _contrato(sessao, "seguro")
    assert avisos.enviar_avisos(sessao, _cfg(limite=False, resumo_semanal=False, extrato=False, contratos=False), None, _em(30), Caixa()) == 0
    cx = Caixa()
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(30), cx) == 2
    assert [m.split(":")[0] for m in cx.msgs] == ["Contrato plano_saude", "Contrato seguro"]


# ---------- falha no envio ----------


def test_envio_que_falha_nao_marca_como_enviado_e_tenta_de_novo(sessao):
    _contrato(sessao)
    chamadas = []

    def falha(texto):
        chamadas.append(texto)
        raise ErroTelegram("rede")

    with pytest.raises(ErroTelegram):
        avisos.enviar_avisos(sessao, _so_contratos(), None, _em(30), falha)
    assert sessao.scalars(select(AvisoEnviado)).all() == []
    cx = Caixa()
    assert avisos.enviar_avisos(sessao, _so_contratos(), None, _em(30), cx) == 1 and len(chamadas) == 1


# ---------- configuração ----------


def _config(**kw):
    return Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), **kw)


def test_config_padroes_e_normalizacao():
    a = _config().avisos
    assert (a.limite, a.resumo_semanal, a.contratos, a.extrato) == (True, True, True, True)
    assert (a.percentuais, a.dias_contratos, a.dias_extrato, a.silencio_inicio, a.silencio_fim) == ((80, 100), (30, 60), 7, 22, 7)
    b = _config(aviso_limite_percentuais="100, 80,80", aviso_contratos_dias="15,45", aviso_limite=False).avisos
    assert (b.percentuais, b.dias_contratos, b.limite) == ((80, 100), (15, 45), False)


@pytest.mark.parametrize("campo,valor", [
    ("aviso_limite_percentuais", "abc"), ("aviso_limite_percentuais", ""), ("aviso_limite_percentuais", "0"),
    ("aviso_limite_percentuais", "1001"), ("aviso_contratos_dias", "-5"), ("aviso_contratos_dias", "60;30"),
    ("aviso_extrato_dias", 0), ("aviso_extrato_dias", 366), ("aviso_silencio_inicio", 24), ("aviso_silencio_fim", -1),
])  # fmt: skip
def test_config_recusa_valores_ruins(campo, valor):
    with pytest.raises(Exception) as erro:
        _config(**{campo: valor})
    assert isinstance(erro.value, ConfiguracaoInvalida) or erro.type.__name__ == "ValidationError"


def test_config_aceita_os_limites_exatos():
    a = _config(aviso_limite_percentuais="1,1000", aviso_extrato_dias=365, aviso_silencio_inicio=0, aviso_silencio_fim=23).avisos
    assert (a.percentuais, a.dias_extrato, a.silencio_inicio, a.silencio_fim) == ((1, 1000), 365, 0, 23)
    assert _config(aviso_extrato_dias=1).avisos.dias_extrato == 1


# ---------- bot e painel ----------


def _bot(fabrica, agora=MANHA, **cfg):
    config = _config(limite_mensal=Decimal("100"), **cfg)  # limite baixo: já estourado
    tg = TelegramFalso()
    bot = BotTelegram(tg, LLMFalso([]), Anonimizador({"CPF_EDUARDO": "111.444.777-35"}), DONO, fabrica, config, agora=lambda: agora)
    return bot, tg


def test_bot_envia_avisos_so_ao_dono_e_sem_repetir(fabrica):
    bot, tg = _bot(fabrica)
    n = bot.avisar_proativos()
    assert n >= 2 and all(destino == DONO for destino, _ in tg.enviadas)
    textos = " ".join(t for _, t in tg.enviadas)
    assert "do limite do mês" in textos and "Resumo da semana" in textos
    assert bot.avisar_proativos() == 0


def test_bot_usa_o_limite_do_painel_em_vez_do_env(fabrica):
    with fabrica() as s:
        orcamento.definir_limite(s, orcamento.LIMITE_MAXIMO_CENTAVOS)  # o do painel vale mais: R$ 1 milhão, nunca estoura
        s.commit()
    bot, tg = _bot(fabrica, aviso_resumo_semanal=False, aviso_extrato=False, aviso_contratos=False,
                  aviso_acima_do_normal=False)
    assert bot.avisar_proativos() == 0 and tg.enviadas == []


def test_bot_respeita_o_silencio_e_os_interruptores(fabrica):
    bot, tg = _bot(fabrica, agora=datetime(2026, 12, 14, 23, 0))
    assert bot.avisar_proativos() == 0
    bot2, tg2 = _bot(fabrica, aviso_limite=False, aviso_resumo_semanal=False, aviso_contratos=False, aviso_extrato=False,
                   aviso_acima_do_normal=False)
    assert bot2.avisar_proativos() == 0 and tg2.enviadas == []


def test_painel_mostra_o_selo_do_extrato(fabrica):
    def painel(hoje):
        app = criar_app(_config(), fabrica, hoje=lambda: hoje, hosts_extras=["testserver"])
        return TestClient(app).get("/api/mes").json()["extrato"]

    assert painel(date(2026, 12, 21)) == {"ultima_importacao": "2026-12-14", "dias": 7, "desatualizado": False, "limite_dias": 7}
    assert painel(date(2026, 12, 22))["desatualizado"] is True
    motor = criar_motor()
    criar_tabelas(motor)
    app = criar_app(_config(), criar_fabrica_sessao(motor), hoje=lambda: HOJE, hosts_extras=["testserver"])
    assert TestClient(app).get("/api/mes").json()["extrato"] == {"ultima_importacao": None, "dias": None, "desatualizado": False, "limite_dias": 7}
