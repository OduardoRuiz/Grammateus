"""Testes das tarefas (serviços e cobrança das atrasadas). Tudo FALSO, banco em memória."""

from datetime import date, datetime, time, timedelta

import pytest
from sqlalchemy import select

from grammateus.modulos.lembretes import modelos as _lembretes  # noqa: F401
from grammateus.modulos.lembretes.modelos import ATIVO, CANCELADO, Lembrete
from grammateus.modulos.tarefas.modelos import Tarefa
from grammateus.modulos.tarefas.servicos import tarefas
from grammateus.modulos.tarefas.servicos.tarefas import (
    LimiteDeTarefas,
    TarefaInvalida,
    TarefaNaoEncontrada,
)
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas

AGORA = datetime(2026, 12, 18, 10, 30)
HOJE = AGORA.date()


@pytest.fixture()
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        yield s


def _nova(sessao, texto="comprar pão", **kw):
    t = tarefas.criar(sessao, texto, kw.pop("agora", AGORA), **kw)
    sessao.commit()
    return t


# ---------- criar ----------


def test_cria_tarefa_sem_data_so_na_lista(sessao):
    t = _nova(sessao)
    assert (t.texto, t.vence_dia, t.vence_hora, t.lembrete_id, t.concluida_em, t.pai_id) == ("comprar pão", None, None, None, None, None)
    assert t.criada_em == AGORA and sessao.scalars(select(Lembrete)).all() == []


def test_texto_limpa_espacos_e_valida_tamanho(sessao):
    assert _nova(sessao, "  pagar   a   luz ").texto == "pagar a luz"
    _nova(sessao, "x" * 80)
    for ruim in ("", "   ", "x" * 81):
        with pytest.raises(TarefaInvalida, match="1 a 80"):
            tarefas.criar(sessao, ruim, AGORA)


def test_hora_sem_dia_e_recusada(sessao):
    with pytest.raises(TarefaInvalida, match="escolha também o dia"):
        tarefas.criar(sessao, "x", AGORA, vence_hora=time(15, 0))


def test_dia_passado_recusado_mas_hoje_vale(sessao):
    with pytest.raises(TarefaInvalida, match="dia já passou"):
        tarefas.criar(sessao, "x", AGORA, vence_dia=HOJE - timedelta(days=1))
    assert _nova(sessao, "hoje", vence_dia=HOJE).vence_dia == HOJE


def test_horario_que_ja_passou_recusado_e_o_instante_exato_tambem(sessao):
    with pytest.raises(TarefaInvalida, match="horário já passou"):
        tarefas.criar(sessao, "x", AGORA, vence_dia=HOJE, vence_hora=time(10, 29))
    with pytest.raises(TarefaInvalida, match="horário já passou"):
        tarefas.criar(sessao, "x", AGORA, vence_dia=HOJE, vence_hora=time(10, 30))
    assert _nova(sessao, "ok", vence_dia=HOJE, vence_hora=time(10, 31)).lembrete_id is not None


def test_dia_e_hora_criam_lembrete_ligado_com_o_mesmo_texto_e_horario(sessao):
    t = _nova(sessao, "ligar para o dentista", vence_dia=date(2026, 12, 20), vence_hora=time(9, 15))
    lembrete = sessao.get(Lembrete, t.lembrete_id)
    assert (lembrete.texto, lembrete.proximo_em, lembrete.estado) == ("ligar para o dentista", datetime(2026, 12, 20, 9, 15), ATIVO)
    assert not lembrete.repete_diario and not lembrete.exige_confirmacao


def test_so_o_dia_nao_cria_lembrete(sessao):
    assert _nova(sessao, "x", vence_dia=date(2026, 12, 20)).lembrete_id is None


def test_limite_de_tarefas_abertas(sessao, monkeypatch):
    monkeypatch.setattr(tarefas, "MAX_ABERTAS", 2)
    _nova(sessao, "a")
    b = _nova(sessao, "b")
    with pytest.raises(LimiteDeTarefas):
        tarefas.criar(sessao, "c", AGORA)
    tarefas.concluir(sessao, b.id, AGORA)  # concluída libera uma vaga
    sessao.commit()
    _nova(sessao, "c")


def test_lembretes_demais_barra_a_tarefa_com_hora_sem_criar_nada(sessao, monkeypatch):
    from grammateus.modulos.lembretes.servicos import agenda

    monkeypatch.setattr(agenda, "MAX_ATIVOS", 0)
    with pytest.raises(agenda.LimiteDeLembretes):
        tarefas.criar(sessao, "x", AGORA, vence_dia=HOJE, vence_hora=time(23, 0))
    sessao.rollback()
    assert sessao.scalars(select(Tarefa)).all() == []


# ---------- subtarefas ----------


def test_subtarefa_so_um_nivel_e_so_em_tarefa_aberta(sessao):
    pai = _nova(sessao, "viagem")
    filha = _nova(sessao, "malas", pai_id=pai.id)
    assert filha.pai_id == pai.id
    with pytest.raises(TarefaInvalida, match="não pode ter subtarefa"):
        tarefas.criar(sessao, "x", AGORA, pai_id=filha.id)
    with pytest.raises(TarefaNaoEncontrada):
        tarefas.criar(sessao, "x", AGORA, pai_id=999)
    tarefas.concluir(sessao, pai.id, AGORA)
    with pytest.raises(TarefaInvalida, match="Reabra"):
        tarefas.criar(sessao, "x", AGORA, pai_id=pai.id)


def test_limite_de_subtarefas(sessao, monkeypatch):
    monkeypatch.setattr(tarefas, "MAX_SUBTAREFAS", 2)
    pai = _nova(sessao, "p")
    _nova(sessao, "a", pai_id=pai.id)
    _nova(sessao, "b", pai_id=pai.id)
    with pytest.raises(LimiteDeTarefas, match="subtarefas"):
        tarefas.criar(sessao, "c", AGORA, pai_id=pai.id)


# ---------- listar ----------


def test_ordem_com_data_primeiro_depois_sem_data_e_hora_antes_de_so_dia(sessao):
    _nova(sessao, "sem data a")
    _nova(sessao, "amanhã", vence_dia=HOJE + timedelta(days=1))
    _nova(sessao, "hoje só dia", vence_dia=HOJE)
    _nova(sessao, "hoje 18h", vence_dia=HOJE, vence_hora=time(18, 0))
    _nova(sessao, "hoje 11h", vence_dia=HOJE, vence_hora=time(11, 0))
    _nova(sessao, "sem data b")
    abertas, _ = tarefas.listar(sessao, AGORA)
    assert [t.texto for t in abertas] == ["hoje 11h", "hoje 18h", "hoje só dia", "amanhã", "sem data a", "sem data b"]


def test_atrasada_dia_anterior_ou_hora_ja_passada_hoje(sessao):
    ontem = Tarefa(texto="ontem", vence_dia=HOJE - timedelta(days=1), criada_em=AGORA)
    hora_passou = Tarefa(texto="9h hoje", vence_dia=HOJE, vence_hora=time(9, 0), criada_em=AGORA)
    na_hora = Tarefa(texto="10:30 hoje", vence_dia=HOJE, vence_hora=time(10, 30), criada_em=AGORA)
    hora_vem = Tarefa(texto="12h hoje", vence_dia=HOJE, vence_hora=time(12, 0), criada_em=AGORA)
    so_hoje = Tarefa(texto="só hoje", vence_dia=HOJE, criada_em=AGORA)
    sem_data = Tarefa(texto="livre", criada_em=AGORA)
    sessao.add_all([ontem, hora_passou, na_hora, hora_vem, so_hoje, sem_data])
    sessao.commit()
    abertas, _ = tarefas.listar(sessao, AGORA)
    assert {t.texto: t.atrasada for t in abertas} == {
        "ontem": True, "9h hoje": True, "10:30 hoje": True, "12h hoje": False, "só hoje": False, "livre": False,
    }  # fmt: skip


def test_concluida_nunca_e_atrasada(sessao):
    t = Tarefa(texto="velha", vence_dia=HOJE - timedelta(days=5), criada_em=AGORA, concluida_em=AGORA)
    sessao.add(t)
    sessao.commit()
    _, historico = tarefas.listar(sessao, AGORA)
    assert historico[0].atrasada is False


def test_subtarefas_vem_dentro_do_pai_abertas_antes_das_concluidas(sessao):
    pai = _nova(sessao, "viagem")
    a = _nova(sessao, "malas", pai_id=pai.id)
    _nova(sessao, "passagem", pai_id=pai.id)
    tarefas.concluir(sessao, a.id, AGORA)
    sessao.commit()
    abertas, _ = tarefas.listar(sessao, AGORA)
    assert [s.texto for s in abertas[0].subtarefas] == ["passagem", "malas"]
    assert abertas[0].subtarefas[1].concluida_em == AGORA


def test_historico_mais_recente_primeiro_com_teto(sessao, monkeypatch):
    monkeypatch.setattr(tarefas, "MAX_HISTORICO", 2)
    for i, nome in enumerate(["a", "b", "c"]):
        t = _nova(sessao, nome)
        tarefas.concluir(sessao, t.id, AGORA + timedelta(minutes=i))
    sessao.commit()
    _, historico = tarefas.listar(sessao, AGORA + timedelta(hours=1))
    assert [t.texto for t in historico] == ["c", "b"]


def test_com_lembrete_aparece_na_lista(sessao):
    _nova(sessao, "com aviso", vence_dia=HOJE, vence_hora=time(23, 0))
    _nova(sessao, "sem aviso", vence_dia=HOJE)
    abertas, _ = tarefas.listar(sessao, AGORA)
    assert {t.texto: t.com_lembrete for t in abertas} == {"com aviso": True, "sem aviso": False}


# ---------- concluir / reabrir / excluir ----------


def test_concluir_marca_a_hora_some_da_lista_e_cancela_o_lembrete(sessao):
    t = _nova(sessao, "x", vence_dia=HOJE, vence_hora=time(23, 0))
    tarefas.concluir(sessao, t.id, AGORA + timedelta(minutes=5))
    sessao.commit()
    assert t.concluida_em == AGORA + timedelta(minutes=5)
    assert sessao.get(Lembrete, t.lembrete_id).estado == CANCELADO
    abertas, historico = tarefas.listar(sessao, AGORA)
    assert abertas == [] and [h.texto for h in historico] == ["x"]


def test_concluir_duas_vezes_mantem_a_primeira_hora(sessao):
    t = _nova(sessao, "x")
    tarefas.concluir(sessao, t.id, AGORA)
    tarefas.concluir(sessao, t.id, AGORA + timedelta(hours=3))
    assert t.concluida_em == AGORA


def test_concluir_o_pai_conclui_as_subtarefas_abertas_e_cancela_os_lembretes_delas(sessao):
    pai = _nova(sessao, "viagem")
    f1 = _nova(sessao, "malas", pai_id=pai.id, vence_dia=HOJE, vence_hora=time(22, 0))
    f2 = _nova(sessao, "passagem", pai_id=pai.id)
    tarefas.concluir(sessao, f2.id, AGORA)  # esta já estava feita antes
    tarefas.concluir(sessao, pai.id, AGORA + timedelta(hours=1))
    sessao.commit()
    assert f1.concluida_em == AGORA + timedelta(hours=1) and f2.concluida_em == AGORA
    assert sessao.get(Lembrete, f1.lembrete_id).estado == CANCELADO


def test_concluir_subtarefa_nao_conclui_o_pai(sessao):
    pai = _nova(sessao, "p")
    f = _nova(sessao, "f", pai_id=pai.id)
    tarefas.concluir(sessao, f.id, AGORA)
    assert pai.concluida_em is None


def test_reabrir_volta_para_a_lista_e_zera_a_cobranca(sessao):
    t = _nova(sessao, "x")
    t.avisos_atraso, t.ultimo_aviso_em = 2, AGORA
    tarefas.concluir(sessao, t.id, AGORA)
    tarefas.reabrir(sessao, t.id)
    assert (t.concluida_em, t.avisos_atraso, t.ultimo_aviso_em) == (None, 0, None)


def test_reabrir_subtarefa_reabre_o_pai(sessao):
    pai = _nova(sessao, "p")
    f = _nova(sessao, "f", pai_id=pai.id)
    tarefas.concluir(sessao, pai.id, AGORA)
    tarefas.reabrir(sessao, f.id)
    assert f.concluida_em is None and pai.concluida_em is None


def test_excluir_apaga_tarefa_subtarefas_e_cancela_lembretes(sessao):
    pai = _nova(sessao, "p", vence_dia=HOJE, vence_hora=time(23, 0))
    f = _nova(sessao, "f", pai_id=pai.id, vence_dia=HOJE, vence_hora=time(23, 30))
    lembretes = [pai.lembrete_id, f.lembrete_id]
    tarefas.excluir(sessao, pai.id)
    sessao.commit()
    assert sessao.scalars(select(Tarefa)).all() == []
    assert [sessao.get(Lembrete, i).estado for i in lembretes] == [CANCELADO, CANCELADO]


def test_excluir_subtarefa_deixa_o_pai(sessao):
    pai = _nova(sessao, "p")
    f = _nova(sessao, "f", pai_id=pai.id)
    tarefas.excluir(sessao, f.id)
    sessao.commit()
    assert [t.texto for t in sessao.scalars(select(Tarefa))] == ["p"]


def test_numero_inexistente_em_todas_as_acoes(sessao):
    for acao in (lambda: tarefas.concluir(sessao, 7, AGORA), lambda: tarefas.reabrir(sessao, 7), lambda: tarefas.excluir(sessao, 7)):
        with pytest.raises(TarefaNaoEncontrada) as erro:
            acao()
        assert erro.value.status_http == 404


def test_lembrete_ja_cancelado_nao_atrapalha_concluir(sessao):
    from grammateus.modulos.lembretes.servicos import agenda

    t = _nova(sessao, "x", vence_dia=HOJE, vence_hora=time(23, 0))
    agenda.cancelar(sessao, t.lembrete_id)
    tarefas.concluir(sessao, t.id, AGORA)  # não levanta
    tarefas.excluir(sessao, t.id)


# ---------- cobrança das atrasadas ----------


def _atrasada(sessao, texto="declarar imposto", dias=2, **kw):
    t = Tarefa(texto=texto, vence_dia=HOJE - timedelta(days=dias), criada_em=AGORA - timedelta(days=10), **kw)
    sessao.add(t)
    sessao.commit()
    return t


def test_cobra_com_texto_e_dias_de_atraso_e_marca_o_aviso(sessao):
    t = _atrasada(sessao, "declarar imposto", dias=3)
    enviadas = []
    assert tarefas.cobrar_atrasadas(sessao, AGORA, enviadas.append) == 1
    assert enviadas == ["Tarefas atrasadas:\n- declarar imposto (atrasada há 3 dia(s))\nMarque como concluída no painel."]
    assert (t.avisos_atraso, t.ultimo_aviso_em) == (1, AGORA)


def test_uma_mensagem_por_dia_mesmo_se_o_laco_rodar_de_novo(sessao):
    _atrasada(sessao)
    enviadas = []
    tarefas.cobrar_atrasadas(sessao, AGORA, enviadas.append)
    assert tarefas.cobrar_atrasadas(sessao, AGORA + timedelta(hours=5), enviadas.append) == 0
    assert len(enviadas) == 1
    assert tarefas.cobrar_atrasadas(sessao, AGORA + timedelta(days=1), enviadas.append) == 1
    assert len(enviadas) == 2


def test_so_cobra_entre_8h_e_21h(sessao):
    _atrasada(sessao)
    for hora, cobra in [(7, False), (8, True)]:
        sessao.rollback()
        enviadas = []
        n = tarefas.cobrar_atrasadas(sessao, AGORA.replace(hour=hora, minute=0 if hora == 8 else 59), enviadas.append)
        assert (n == 1) is cobra
        sessao.query(Tarefa).update({"avisos_atraso": 0, "ultimo_aviso_em": None})
        sessao.commit()
    for hora, minuto, cobra in [(20, 59, True), (21, 0, False)]:
        enviadas = []
        n = tarefas.cobrar_atrasadas(sessao, AGORA.replace(hour=hora, minute=minuto), enviadas.append)
        assert (n == 1) is cobra
        sessao.query(Tarefa).update({"avisos_atraso": 0, "ultimo_aviso_em": None})
        sessao.commit()


def test_desiste_depois_de_tres_cobrancas(sessao):
    t = _atrasada(sessao)
    enviadas = []
    for dia in range(5):
        tarefas.cobrar_atrasadas(sessao, AGORA + timedelta(days=dia), enviadas.append)
    assert len(enviadas) == 3 == tarefas.MAX_COBRANCAS and t.avisos_atraso == 3


def test_nao_cobra_concluida_sem_data_do_dia_ou_do_futuro(sessao):
    sessao.add_all([
        Tarefa(texto="feita", vence_dia=HOJE - timedelta(days=3), criada_em=AGORA, concluida_em=AGORA),
        Tarefa(texto="livre", criada_em=AGORA),
        Tarefa(texto="hoje", vence_dia=HOJE, criada_em=AGORA),
        Tarefa(texto="amanha", vence_dia=HOJE + timedelta(days=1), criada_em=AGORA),
    ])  # fmt: skip
    sessao.commit()
    enviadas = []
    assert tarefas.cobrar_atrasadas(sessao, AGORA, enviadas.append) == 0 and enviadas == []


def test_envio_que_falha_nao_marca_nada_e_tenta_de_novo(sessao):
    t = _atrasada(sessao)

    def falha(_):
        raise RuntimeError("rede caiu")

    with pytest.raises(RuntimeError):
        tarefas.cobrar_atrasadas(sessao, AGORA, falha)
    sessao.rollback()
    assert (t.avisos_atraso, t.ultimo_aviso_em) == (0, None)
    enviadas = []
    assert tarefas.cobrar_atrasadas(sessao, AGORA, enviadas.append) == 1


def test_varias_atrasadas_cita_ate_cinco_e_as_que_sobram_ficam_para_amanha(sessao):
    for i in range(7):
        _atrasada(sessao, f"tarefa {i}", dias=10 - i)
    enviadas = []
    assert tarefas.cobrar_atrasadas(sessao, AGORA, enviadas.append) == 5
    assert enviadas[0].count("\n- ") == 5 and "(e mais 2)" in enviadas[0] and "tarefa 0" in enviadas[0]
    assert tarefas.cobrar_atrasadas(sessao, AGORA + timedelta(hours=2), enviadas.append) == 0  # hoje não repete
    assert tarefas.cobrar_atrasadas(sessao, AGORA + timedelta(days=1), enviadas.append) == 5
    assert "tarefa 5" in enviadas[1] and "tarefa 6" in enviadas[1]  # as menos cobradas vão primeiro


def test_dias_de_atraso_na_mensagem(sessao):
    _atrasada(sessao, "a", dias=1)
    enviadas = []
    tarefas.cobrar_atrasadas(sessao, AGORA, enviadas.append)
    assert "atrasada há 1 dia(s)" in enviadas[0]
