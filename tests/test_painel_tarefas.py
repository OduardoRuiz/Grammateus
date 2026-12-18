"""Testes das rotas de tarefas e lembretes do painel. Tudo FALSO."""

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from grammateus.modulos.lembretes.modelos import Lembrete
from grammateus.modulos.tarefas.modelos import Tarefa
from grammateus.nucleo.anonimizador import AnonimizacaoErro, Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.painel.app import criar_app

AGORA = datetime(2026, 12, 18, 10, 30)
AMANHA = (AGORA.date() + timedelta(days=1)).isoformat()
CPF_FALSO = "111.444.777-35"
OK = {"confirmado": True}


def _montar(anonimizador="padrao", exigir=False):
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    if anonimizador == "padrao":
        anonimizador = Anonimizador({"CPF_DEMO": CPF_FALSO})
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    app = criar_app(config, fabrica, hosts_extras=["testserver"], agora=lambda: AGORA, anonimizador=anonimizador, exigir_acesso=exigir)
    return TestClient(app), fabrica


@pytest.fixture()
def api():
    return _montar()


def _post(c, caminho, **corpo):
    return c.post(caminho, json={**OK, **corpo})


# ---------- listar ----------


def test_lista_vazia_tem_a_forma_certa(api):
    c, _ = api
    assert c.get("/api/tarefas").json() == {"agora": "2026-12-18T10:30", "abertas": [], "historico": [], "lembretes": []}


def test_cria_e_lista_com_vencimento_atraso_e_subtarefa(api):
    c, _ = api
    pai = _post(c, "/api/tarefas", texto="viagem", vence_dia=AMANHA).json()["id"]
    _post(c, "/api/tarefas", texto="malas", pai_id=pai)
    _post(c, "/api/tarefas", texto="aviso", vence_dia="2026-12-18", vence_hora="23:00")
    dados = c.get("/api/tarefas").json()
    textos = [t["texto"] for t in dados["abertas"]]
    assert textos == ["aviso", "viagem"]
    aviso, viagem = dados["abertas"]
    assert aviso["vence_hora"] == "23:00" and aviso["com_lembrete"] is True and aviso["atrasada"] is False
    assert viagem["vence_dia"] == AMANHA and viagem["vence_hora"] is None and [s["texto"] for s in viagem["subtarefas"]] == ["malas"]
    assert dados["lembretes"] == []  # o lembrete da tarefa não aparece solto


def test_atrasada_vem_marcada(api):
    c, fabrica = api
    with fabrica() as s:
        s.add(Tarefa(texto="velha", vence_dia=date(2026, 12, 1), criada_em=AGORA))
        s.commit()
    assert c.get("/api/tarefas").json()["abertas"][0]["atrasada"] is True


# ---------- gravar: só com confirmação, JSON e campos certos ----------


@pytest.mark.parametrize(
    ("caminho", "corpo"),
    [
        ("/api/tarefas", {"texto": "x"}),
        ("/api/tarefas/concluir", {"id": 1}),
        ("/api/tarefas/reabrir", {"id": 1}),
        ("/api/tarefas/excluir", {"id": 1}),
        ("/api/lembretes", {"texto": "x", "data": "2026-12-30", "hora": "09:00"}),
        ("/api/lembretes/cancelar", {"id": 1}),
        ("/api/lembretes/editar", {"id": 1, "texto": "x", "data": "2026-12-30", "hora": "09:00"}),
    ],
)
def test_sem_confirmado_true_nada_grava(api, caminho, corpo):
    c, fabrica = api
    assert c.post(caminho, json=corpo).status_code == 422
    assert c.post(caminho, json={**corpo, "confirmado": False}).status_code == 422
    assert c.post(caminho, json={**corpo, "confirmado": True, "intruso": 1}).status_code == 422
    with fabrica() as s:
        assert s.query(Tarefa).count() == 0 and s.query(Lembrete).count() == 0


def test_validacao_diz_o_campo_sem_repetir_o_valor(api):
    c, _ = api
    r = _post(c, "/api/tarefas", texto="x" * 201)
    assert r.status_code == 422 and r.json() == {"erro": "parâmetro inválido", "campos": ["texto"]}
    for ruim in ({"texto": ""}, {"texto": "x", "vence_dia": "ontem"}, {"texto": "x", "pai_id": 0}, {"texto": "x", "vence_hora": "25:00"}):
        assert _post(c, "/api/tarefas", **ruim).status_code == 422


def test_regras_do_servico_viram_422_com_mensagem(api):
    c, _ = api
    r = _post(c, "/api/tarefas", texto="x", vence_hora="09:00")
    assert r.status_code == 422 and "escolha também o dia" in r.json()["erro"]
    assert "dia já passou" in _post(c, "/api/tarefas", texto="x", vence_dia="2026-12-01").json()["erro"]
    assert "horário já passou" in _post(c, "/api/tarefas", texto="x", vence_dia="2026-12-18", vence_hora="10:00").json()["erro"]
    assert "81" not in _post(c, "/api/tarefas", texto="y" * 81).json()["erro"] and _post(c, "/api/tarefas", texto="y" * 81).status_code == 422


def test_falha_do_servico_nao_deixa_nada_pela_metade(api):
    c, fabrica = api
    _post(c, "/api/tarefas", texto="x", vence_hora="09:00")
    with fabrica() as s:
        assert s.query(Tarefa).count() == 0 and s.query(Lembrete).count() == 0


# ---------- anonimização ----------


def test_texto_e_anonimizado_antes_de_gravar(api):
    c, fabrica = api
    _post(c, "/api/tarefas", texto=f"pagar boleto do cpf {CPF_FALSO}")
    _post(c, "/api/lembretes", texto=f"ligar {CPF_FALSO}", data=AMANHA, hora="09:00")
    with fabrica() as s:
        guardados = [t.texto for t in s.query(Tarefa)] + [x.texto for x in s.query(Lembrete)]
    assert guardados == ["pagar boleto do cpf [CPF DEMO]", "ligar [CPF DEMO]"]
    assert CPF_FALSO not in c.get("/api/tarefas").text


def test_anonimizacao_que_barra_nao_grava_e_nao_vaza_o_texto():
    class Barra:
        def anonimizar(self, texto):
            raise AnonimizacaoErro("bloqueado")

    c, fabrica = _montar(anonimizador=Barra())
    r = _post(c, "/api/tarefas", texto="segredo-do-dono")
    assert r.status_code == 422 and "bloqueado pela anonimização" in r.json()["erro"] and "segredo" not in r.text
    assert _post(c, "/api/lembretes", texto="segredo", data=AMANHA, hora="09:00").status_code == 422
    with fabrica() as s:
        assert s.query(Tarefa).count() == 0 and s.query(Lembrete).count() == 0


def test_sem_anonimizador_o_texto_nao_e_gravado():
    c, fabrica = _montar(anonimizador=None)
    r = _post(c, "/api/tarefas", texto="x")
    assert r.status_code == 503 and "ANON__" in r.json()["erro"]
    assert _post(c, "/api/lembretes", texto="x", data=AMANHA, hora="09:00").status_code == 503
    assert c.get("/api/tarefas").status_code == 200  # ler continua valendo
    c2 = _montar(anonimizador=None)[0]
    _post_sem = c2.post("/api/tarefas/excluir", json={**OK, "id": 1})
    assert _post_sem.status_code == 404  # ações sem texto digitado não dependem do anonimizador


# ---------- concluir / reabrir / excluir ----------


def test_ciclo_concluir_historico_reabrir_excluir(api):
    c, _ = api
    i = _post(c, "/api/tarefas", texto="x").json()["id"]
    assert _post(c, "/api/tarefas/concluir", id=i).json() == {"ok": True}
    dados = c.get("/api/tarefas").json()
    assert dados["abertas"] == [] and dados["historico"][0]["texto"] == "x" and dados["historico"][0]["concluida_em"] == "2026-12-18T10:30"
    _post(c, "/api/tarefas/reabrir", id=i)
    assert [t["texto"] for t in c.get("/api/tarefas").json()["abertas"]] == ["x"]
    _post(c, "/api/tarefas/excluir", id=i)
    assert c.get("/api/tarefas").json()["abertas"] == []


def test_numero_que_nao_existe_da_404(api):
    c, _ = api
    for caminho in ("/api/tarefas/concluir", "/api/tarefas/reabrir", "/api/tarefas/excluir", "/api/lembretes/cancelar"):
        r = _post(c, caminho, id=99)
        assert r.status_code == 404 and "Não achei" in r.json()["erro"]


# ---------- lembretes ----------


def test_cria_lista_e_cancela_lembrete_solto(api):
    c, _ = api
    i = _post(c, "/api/lembretes", texto="tirar o lixo", data=AMANHA, hora="17:00", repete_diario=True, exige_confirmacao=True).json()["id"]
    lembrete = c.get("/api/tarefas").json()["lembretes"][0]
    assert lembrete == {"id": i, "texto": "tirar o lixo", "base_em": f"{AMANHA}T17:00", "proximo_em": f"{AMANHA}T17:00",
                        "repete_diario": True, "exige_confirmacao": True}  # fmt: skip
    _post(c, "/api/lembretes/cancelar", id=i)
    assert c.get("/api/tarefas").json()["lembretes"] == []
    assert _post(c, "/api/lembretes/cancelar", id=i).status_code == 404  # já cancelado


def test_edita_um_lembrete_solto(api):
    c, fabrica = api
    i = _post(c, "/api/lembretes", texto="tirar o lixo", data=AMANHA, hora="17:00").json()["id"]
    r = _post(c, "/api/lembretes/editar", id=i, texto="levar o lixo", data="2026-12-30", hora="08:15",
              repete_diario=True, exige_confirmacao=True)  # fmt: skip
    assert r.status_code == 200 and r.json() == {"ok": True}
    (l,) = c.get("/api/tarefas").json()["lembretes"]
    assert l == {"id": i, "texto": "levar o lixo", "base_em": "2026-12-30T08:15", "proximo_em": "2026-12-30T08:15",
                 "repete_diario": True, "exige_confirmacao": True}  # fmt: skip
    with fabrica() as s:
        assert s.query(Lembrete).count() == 1  # editou o mesmo, não criou outro


def test_edicao_passa_pelo_anonimizador_e_falha_fechado(api):
    c, _ = api
    i = _post(c, "/api/lembretes", texto="x", data=AMANHA, hora="17:00").json()["id"]
    _post(c, "/api/lembretes/editar", id=i, texto=f"ligar {CPF_FALSO}", data=AMANHA, hora="18:00")
    texto = c.get("/api/tarefas").json()["lembretes"][0]["texto"]
    assert CPF_FALSO not in texto and "[CPF DEMO]" in texto
    c2, _ = _montar(anonimizador=None)
    assert _post(c2, "/api/lembretes/editar", id=1, texto="x", data=AMANHA, hora="09:00").status_code == 503


def test_edicao_recusa_passado_texto_vazio_inexistente_e_cancelado(api):
    c, _ = api
    i = _post(c, "/api/lembretes", texto="x", data=AMANHA, hora="17:00").json()["id"]
    r = _post(c, "/api/lembretes/editar", id=i, texto="x", data="2026-12-18", hora="10:00")
    assert r.status_code == 422 and "já passou" in r.json()["erro"]
    assert _post(c, "/api/lembretes/editar", id=i, texto="   ", data=AMANHA, hora="17:00").status_code == 422
    assert c.get("/api/tarefas").json()["lembretes"][0]["proximo_em"] == f"{AMANHA}T17:00"  # nada mudou
    assert _post(c, "/api/lembretes/editar", id=99, texto="x", data=AMANHA, hora="17:00").status_code == 404
    _post(c, "/api/lembretes/cancelar", id=i)
    assert _post(c, "/api/lembretes/editar", id=i, texto="x", data=AMANHA, hora="17:00").status_code == 404


def test_lembrete_de_tarefa_nao_se_edita_por_aqui(api):
    c, fabrica = api
    _post(c, "/api/tarefas", texto="x", vence_dia=AMANHA, vence_hora="09:00")
    with fabrica() as s:
        numero = s.query(Lembrete).one().id
    r = _post(c, "/api/lembretes/editar", id=numero, texto="y", data=AMANHA, hora="10:00")
    assert r.status_code == 422 and "tarefa" in r.json()["erro"]
    with fabrica() as s:
        assert s.query(Lembrete).one().texto != "y"


def test_lembrete_no_passado_e_recusado(api):
    c, _ = api
    r = _post(c, "/api/lembretes", texto="x", data="2026-12-18", hora="10:00")
    assert r.status_code == 422 and "já passou" in r.json()["erro"]


def test_concluir_tarefa_some_com_o_lembrete_dela(api):
    c, fabrica = api
    i = _post(c, "/api/tarefas", texto="x", vence_dia="2026-12-18", vence_hora="23:00").json()["id"]
    _post(c, "/api/tarefas/concluir", id=i)
    with fabrica() as s:
        assert s.query(Lembrete).one().estado == "cancelado"


# ---------- acesso e origem ----------


def test_com_login_exigido_nada_de_tarefas_abre_sem_sessao():
    c, _ = _montar(exigir=True)
    assert c.get("/api/tarefas").status_code == 401
    assert c.post("/api/tarefas", json={**OK, "texto": "x"}).status_code == 401
    assert c.post("/api/tarefas/excluir", json={**OK, "id": 1}).status_code == 401


def test_pedido_de_outro_site_ou_sem_json_e_recusado(api):
    c, fabrica = api
    assert c.post("/api/tarefas", json={**OK, "texto": "x"}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/tarefas", content="texto=x", headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code == 403
    with fabrica() as s:
        assert s.query(Tarefa).count() == 0


def test_outros_erros_de_negocio_continuam_422_com_mensagem(api):
    c, _ = api
    i = _post(c, "/api/tarefas", texto="x").json()["id"]
    r = _post(c, "/api/tarefas", texto="filha", pai_id=i)
    r2 = _post(c, "/api/tarefas", texto="neta", pai_id=r.json()["id"])
    assert r2.status_code == 422 and "não pode ter subtarefa" in r2.json()["erro"]


def test_lembrete_sem_as_opcoes_nao_repete_nem_cobra_feito(api):
    c, fabrica = api
    _post(c, "/api/lembretes", texto="pagar a luz", data=AMANHA, hora="09:00")
    lembrete = c.get("/api/tarefas").json()["lembretes"][0]
    assert lembrete["repete_diario"] is False and lembrete["exige_confirmacao"] is False
