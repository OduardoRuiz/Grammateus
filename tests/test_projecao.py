"""Projeção de gastos: gastos cadastrados + fatura do cartão (fecha dia 3). Dados FALSOS."""

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from grammateus.modulos.financeiro.modelos import Conta, GastoPlanejado, Transacao
from grammateus.modulos.financeiro.servicos import projecao
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.modulos.financeiro.servicos.projecao import GastoInvalido, GastoNaoEncontrado
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.painel.app import criar_app

HOJE = date(2026, 12, 15)
CPF_FALSO = "111.444.777-35"
_n = [0]


def _compra(sessao, centavos, dia, conta=2):
    _n[0] += 1
    sessao.add(Transacao(conta_id=conta, data=dia, valor_centavos=-centavos, descricao="x",
                         operacao="COMPRA", contraparte="LOJA", ocorrencia=_n[0]))
    sessao.flush()


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau", tipo="conta"))
        s.add(Conta(rotulo="cartao_itau", tipo="cartao"))
        s.flush()
        yield s


def _com_faturas(s):
    _compra(s, 7000, date(2026, 12, 3))   # fatura que fechou em 3/12
    _compra(s, 3000, date(2026, 11, 20))  # idem: total 10000
    _compra(s, 20000, date(2026, 10, 10))  # fechou 3/11
    _compra(s, 30000, date(2026, 9, 10))  # fechou 3/10
    _compra(s, 10000, date(2026, 12, 5))  # fatura ABERTA
    _compra(s, 5000, date(2026, 12, 10))
    _compra(s, 99999, date(2026, 12, 10), conta=1)  # compra da conta corrente: não é do cartão


# ---- fatura ----

def test_fatura_aberta_conta_depois_do_fechamento_ate_hoje(sessao):
    _com_faturas(sessao)
    a = projecao.fatura_aberta(sessao, HOJE, 3)
    assert (a.ultimo_fechamento, a.fecha_em, a.gasto_ate_hoje_centavos) == (date(2026, 12, 3), date(2027, 1, 3), 15000)


def test_no_dia_do_fechamento_a_fatura_ainda_fecha_hoje(sessao):
    _com_faturas(sessao)
    a = projecao.fatura_aberta(sessao, date(2026, 12, 3), 3)
    assert (a.ultimo_fechamento, a.fecha_em) == (date(2026, 11, 3), date(2026, 12, 3))
    assert a.gasto_ate_hoje_centavos == 10000  # 20/11 + 3/12


def test_dia_seguinte_ao_fechamento_comeca_fatura_nova(sessao):
    _com_faturas(sessao)
    a = projecao.fatura_aberta(sessao, date(2026, 12, 4), 3)
    assert (a.ultimo_fechamento, a.fecha_em, a.gasto_ate_hoje_centavos) == (date(2026, 12, 3), date(2027, 1, 3), 0)


def test_virada_de_ano_e_estorno_abate(sessao):
    _compra(sessao, 5000, date(2026, 12, 20))
    _compra(sessao, -1000, date(2027, 1, 2))  # estorno
    a = projecao.fatura_aberta(sessao, date(2027, 1, 2), 3)
    assert (a.ultimo_fechamento, a.fecha_em, a.gasto_ate_hoje_centavos) == (date(2026, 12, 3), date(2027, 1, 3), 4000)


def test_media_das_ultimas_faturas_ignora_ciclos_sem_compras(sessao):
    assert projecao.media_das_faturas(sessao, projecao.fatura_aberta(sessao, HOJE, 3), 3) is None
    _com_faturas(sessao)
    assert projecao.media_das_faturas(sessao, projecao.fatura_aberta(sessao, HOJE, 3), 3) == 20000
    # só 2 ciclos com compra: a média é entre eles (o vazio não puxa para baixo)
    sessao.query(Transacao).filter(Transacao.data == date(2026, 9, 10)).delete()
    assert projecao.media_das_faturas(sessao, projecao.fatura_aberta(sessao, HOJE, 3), 3) == 15000


def test_so_as_tres_ultimas_faturas_entram_na_media(sessao):
    _com_faturas(sessao)
    _compra(sessao, 900000, date(2026, 8, 10))  # quarta fatura para trás: fora
    assert projecao.media_das_faturas(sessao, projecao.fatura_aberta(sessao, HOJE, 3), 3) == 20000


# ---- cadastro ----

def _cad(sessao, **mudar):
    base = dict(descricao="IPVA", valor_centavos=35000, tipo="pontual", hoje=HOJE, data=date(2026, 12, 20))
    return projecao.cadastrar(sessao, **{**base, **mudar})


def test_cadastra_normaliza_texto_e_apaga(sessao):
    g = _cad(sessao, descricao="  IPVA   do   carro ")
    assert g.descricao == "IPVA do carro"
    projecao.apagar(sessao, g.id)
    assert projecao.cadastrados(sessao) == []
    with pytest.raises(GastoNaoEncontrado):
        projecao.apagar(sessao, g.id)


@pytest.mark.parametrize(
    "mudar",
    [
        dict(descricao=""), dict(descricao="   "), dict(descricao="x" * 61),
        dict(valor_centavos=0), dict(valor_centavos=LIMITE_MAXIMO_CENTAVOS + 1),
        dict(data=None), dict(data=date(2026, 12, 14)), dict(dia_do_mes=5),
        dict(tipo="mensal", data=None, dia_do_mes=None), dict(tipo="mensal", data=date(2026, 12, 20), dia_do_mes=5),
        dict(tipo="mensal", data=None, dia_do_mes=0), dict(tipo="mensal", data=None, dia_do_mes=32),
        dict(tipo="anual"),
    ],
)
def test_cadastro_invalido_e_recusado(sessao, mudar):
    with pytest.raises(GastoInvalido):
        _cad(sessao, **mudar)
    assert projecao.cadastrados(sessao) == []


def test_limites_validos_do_cadastro(sessao):
    _cad(sessao, descricao="x" * 60, valor_centavos=1, data=HOJE)  # hoje vale
    _cad(sessao, valor_centavos=LIMITE_MAXIMO_CENTAVOS)
    _cad(sessao, tipo="mensal", data=None, dia_do_mes=1)
    _cad(sessao, tipo="mensal", data=None, dia_do_mes=31)
    assert len(projecao.cadastrados(sessao)) == 4


def test_limite_de_gastos_cadastrados(sessao):
    for _ in range(projecao.MAX_CADASTRADOS):
        sessao.add(GastoPlanejado(descricao="a", valor_centavos=1, tipo="mensal", dia_do_mes=1))
    sessao.flush()
    with pytest.raises(GastoInvalido):
        _cad(sessao)


def test_cadastrados_mensais_primeiro_depois_pontuais_por_data(sessao):
    _cad(sessao, descricao="b", data=date(2026, 12, 25))
    _cad(sessao, descricao="a", data=date(2026, 12, 20))
    _cad(sessao, descricao="m", tipo="mensal", data=None, dia_do_mes=9)
    assert [g.descricao for g in projecao.cadastrados(sessao)] == ["m", "a", "b"]


# ---- projeção ----

def test_projecao_junta_pontuais_mensais_e_fatura(sessao):
    _com_faturas(sessao)
    _cad(sessao, descricao="IPVA", valor_centavos=35000, data=date(2026, 12, 20))
    _cad(sessao, descricao="Seguro", valor_centavos=20000, data=date(2027, 2, 10))
    _cad(sessao, descricao="Aluguel", valor_centavos=100000, tipo="mensal", data=None, dia_do_mes=10)
    _cad(sessao, descricao="Internet", valor_centavos=9000, tipo="mensal", data=None, dia_do_mes=15)  # hoje: conta
    p = projecao.projetar(sessao, HOJE, 3, meses=4)
    dez, jan, fev, mar = p.meses
    assert [(i.origem, i.descricao) for i in dez.itens] == [("mensal", "Internet"), ("pontual", "IPVA")]
    assert dez.total_centavos == 44000  # o aluguel do dia 10 já passou; a fatura só fecha em janeiro
    assert [i.descricao for i in jan.itens] == ["Fatura do cartão (aberta)", "Aluguel", "Internet"]
    assert jan.total_centavos == 15000 + 100000 + 9000
    assert [(i.origem, i.valor_centavos) for i in fev.itens if i.origem.startswith("fatura")] == [("fatura_estimada", 20000)]
    assert "Seguro" in [i.descricao for i in fev.itens]
    assert mar.total_centavos == 100000 + 9000 + 20000
    assert [(m.ano, m.mes) for m in p.meses] == [(2026, 12), (2027, 1), (2027, 2), (2027, 3)]
    assert p.media_das_faturas_centavos == 20000


def test_mes_curto_usa_o_ultimo_dia_e_pontual_passado_some(sessao):
    _cad(sessao, descricao="Mensal31", tipo="mensal", data=None, dia_do_mes=31)
    _cad(sessao, descricao="Pontual", data=date(2026, 12, 15))
    p = projecao.projetar(sessao, HOJE, 3, meses=3)
    assert [(i.data) for i in p.meses[2].itens] == [date(2027, 2, 28)]
    assert [i.data for i in p.meses[1].itens if i.origem == "mensal"] == [date(2027, 1, 31)]
    assert [i.descricao for i in p.meses[0].itens] == ["Pontual", "Mensal31"]
    assert projecao.projetar(sessao, date(2026, 12, 16), 3, meses=1).meses[0].itens[0].descricao == "Mensal31"


def test_sem_historico_nao_inventa_estimativa(sessao):
    _compra(sessao, 5000, date(2026, 12, 5))
    p = projecao.projetar(sessao, HOJE, 3, meses=3)
    assert p.media_das_faturas_centavos is None
    assert [i.origem for m in p.meses for i in m.itens] == ["fatura"]


def test_fechamento_ja_passado_poe_a_fatura_no_mes_seguinte_e_dia_configuravel(sessao):
    _compra(sessao, 5000, date(2026, 12, 12))
    p = projecao.projetar(sessao, HOJE, 10, meses=2)  # fecha dia 10: a aberta fecha em 10/01
    assert p.fatura_aberta.fecha_em == date(2027, 1, 10) and p.fatura_aberta.gasto_ate_hoje_centavos == 5000
    p2 = projecao.projetar(sessao, HOJE, 20, meses=2)  # fecha dia 20: fecha neste mês
    assert p2.fatura_aberta.fecha_em == date(2026, 12, 20)
    assert [i.origem for i in p2.meses[0].itens] == ["fatura"]


# ---- rotas ----

def _montar(anonimizador="padrao", exigir=False, dia=3):
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    with fabrica() as s:
        s.add(Conta(rotulo="conta_itau", tipo="conta"))
        s.add(Conta(rotulo="cartao_itau", tipo="cartao"))
        s.flush()
        _compra(s, 15000, date(2026, 12, 5))
        s.commit()
    if anonimizador == "padrao":
        anonimizador = Anonimizador({"CPF_DEMO": CPF_FALSO})
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), dia_fechamento_cartao=dia)
    app = criar_app(config, fabrica, hoje=lambda: HOJE, hosts_extras=["testserver"], anonimizador=anonimizador, exigir_acesso=exigir)
    return TestClient(app)


OK = {"confirmado": True}


def test_rota_le_projecao_e_cadastra_e_apaga():
    c = _montar()
    dados = c.get("/api/projecao").json()
    assert dados["dia_fechamento"] == 3 and dados["cadastrados"] == []
    assert dados["fatura_aberta"] == {"ultimo_fechamento": "2026-12-03", "fecha_em": "2027-01-03", "gasto_ate_hoje_centavos": 15000}
    assert [m["mes"] for m in dados["meses"]] == [12, 1, 2, 3, 4, 5]
    r = c.post("/api/projecao/gasto", json={**OK, "descricao": "IPVA", "valor_centavos": 35000, "tipo": "pontual", "data": "2026-12-20"})
    assert r.status_code == 200
    (g,) = r.json()["cadastrados"]
    assert g["descricao"] == "IPVA" and g["data"] == "2026-12-20" and g["dia_do_mes"] is None
    assert r.json()["meses"][0]["total_centavos"] == 35000
    r = c.post("/api/projecao/gasto/apagar", json={**OK, "id": g["id"]})
    assert r.json()["cadastrados"] == [] and r.json()["meses"][0]["total_centavos"] == 0


def test_dia_de_fechamento_vem_da_configuracao():
    assert _montar(dia=20).get("/api/projecao").json()["fatura_aberta"]["fecha_em"] == "2026-12-20"


def test_descricao_passa_pelo_anonimizador_e_falha_fechado():
    c = _montar()
    r = c.post("/api/projecao/gasto", json={**OK, "descricao": f"IPVA {CPF_FALSO}", "valor_centavos": 100, "tipo": "mensal", "dia_do_mes": 5})
    assert r.status_code == 200
    assert CPF_FALSO not in str(r.json()) and "[CPF DEMO]" in r.json()["cadastrados"][0]["descricao"]
    sem = _montar(anonimizador=None)
    r = sem.post("/api/projecao/gasto", json={**OK, "descricao": "x", "valor_centavos": 100, "tipo": "mensal", "dia_do_mes": 5})
    assert r.status_code == 503 and sem.get("/api/projecao").json()["cadastrados"] == []


@pytest.mark.parametrize(
    "corpo",
    [
        {"descricao": "x", "valor_centavos": 100, "tipo": "mensal", "dia_do_mes": 5},  # sem confirmado
        {"descricao": "x", "valor_centavos": 100, "tipo": "mensal", "dia_do_mes": 5, "confirmado": False},
        {"descricao": "x", "valor_centavos": 100, "tipo": "mensal", "dia_do_mes": 5, "confirmado": True, "id": 1},
        {"descricao": "", "valor_centavos": 100, "tipo": "mensal", "dia_do_mes": 5, "confirmado": True},
        {"descricao": "x" * 201, "valor_centavos": 100, "tipo": "mensal", "dia_do_mes": 5, "confirmado": True},
        {"descricao": "x", "valor_centavos": 0, "tipo": "mensal", "dia_do_mes": 5, "confirmado": True},
        {"descricao": "x", "valor_centavos": LIMITE_MAXIMO_CENTAVOS + 1, "tipo": "mensal", "dia_do_mes": 5, "confirmado": True},
        {"descricao": "x", "valor_centavos": 100, "tipo": "anual", "dia_do_mes": 5, "confirmado": True},
        {"descricao": "x", "valor_centavos": 100, "tipo": "mensal", "dia_do_mes": 0, "confirmado": True},
        {"descricao": "x", "valor_centavos": 100, "tipo": "mensal", "dia_do_mes": 32, "confirmado": True},
    ],
)
def test_pedido_invalido_nao_grava(corpo):
    c = _montar()
    assert c.post("/api/projecao/gasto", json=corpo).status_code == 422
    assert c.get("/api/projecao").json()["cadastrados"] == []


def test_limites_validos_do_corpo_e_erros_de_negocio():
    c = _montar()
    base = {**OK, "descricao": "x" * 200, "tipo": "mensal"}
    assert c.post("/api/projecao/gasto", json={**base, "valor_centavos": 1, "dia_do_mes": 1}).status_code >= 400  # 200 > 60: o serviço recusa
    ok = {**OK, "descricao": "x", "tipo": "mensal"}
    assert c.post("/api/projecao/gasto", json={**ok, "valor_centavos": 1, "dia_do_mes": 1}).status_code == 200
    assert c.post("/api/projecao/gasto", json={**ok, "valor_centavos": LIMITE_MAXIMO_CENTAVOS, "dia_do_mes": 31}).status_code == 200
    r = c.post("/api/projecao/gasto", json={**OK, "descricao": "x", "valor_centavos": 100, "tipo": "pontual", "data": "2026-12-14"})
    assert r.status_code >= 400 and "erro" in r.json()
    r = c.post("/api/projecao/gasto", json={**OK, "descricao": "x", "valor_centavos": 100, "tipo": "pontual"})
    assert r.status_code >= 400 and "erro" in r.json()
    assert len(c.get("/api/projecao").json()["cadastrados"]) == 2


def test_apagar_inexistente_e_pedido_sem_confirmacao():
    c = _montar()
    r = c.post("/api/projecao/gasto/apagar", json={**OK, "id": 99})
    assert r.status_code == 404 and "erro" in r.json()
    assert c.post("/api/projecao/gasto/apagar", json={"id": 1}).status_code == 422
    assert c.post("/api/projecao/gasto/apagar", json={**OK, "id": 0}).status_code == 422
    assert c.post("/api/projecao/gasto/apagar", json={**OK, "id": 1, "x": 1}).status_code == 422


def test_sem_login_e_recusado():
    c = _montar(exigir=True)
    assert c.get("/api/projecao").status_code == 401
    assert c.post("/api/projecao/gasto/apagar", json={**OK, "id": 1}).status_code == 401


def test_configuracao_recusa_dia_de_fechamento_fora_de_1_a_28():
    for dia in (0, 29):
        with pytest.raises(Exception):
            Configuracao(_env_file=None, pasta_dados=Path("C:/x"), dia_fechamento_cartao=dia)
    assert Configuracao(_env_file=None, pasta_dados=Path("C:/x")).dia_fechamento_cartao == 3
    assert Configuracao(_env_file=None, pasta_dados=Path("C:/x"), dia_fechamento_cartao=28).dia_fechamento_cartao == 28


def test_limites_exatos_de_cada_ciclo_da_fatura(sessao):
    # ciclos de fechamento dia 3: [4/9, 3/10], [4/10, 3/11], [4/11, 3/12], aberta [4/12, hoje]
    _compra(sessao, 777, date(2026, 9, 3))  # antes do ciclo mais antigo: fora
    _compra(sessao, 300, date(2026, 9, 4))  # primeiro dia do ciclo mais antigo
    _compra(sessao, 2000, date(2026, 10, 3))
    _compra(sessao, 1000, date(2026, 10, 4))
    _compra(sessao, 6000, date(2026, 11, 3))
    _compra(sessao, 4000, date(2026, 11, 4))
    _compra(sessao, 800, date(2026, 12, 3))
    _compra(sessao, 300, date(2026, 12, 4))  # primeiro dia da aberta
    _compra(sessao, 50, HOJE)  # hoje conta
    _compra(sessao, 7, date(2026, 12, 16))  # amanhã não
    aberta = projecao.fatura_aberta(sessao, HOJE, 3)
    assert aberta.gasto_ate_hoje_centavos == 350
    # 4/11-3/12: 4000+800; 4/10-3/11: 1000+6000; 4/9-3/10: 2000
    assert projecao.media_das_faturas(sessao, aberta, 3) == (4800 + 7000 + 2300) // 3


def test_mensais_ficam_em_ordem_do_dia_e_nao_do_cadastro(sessao):
    _cad(sessao, descricao="tarde", tipo="mensal", data=None, dia_do_mes=20)
    _cad(sessao, descricao="cedo", tipo="mensal", data=None, dia_do_mes=9)
    assert [g.descricao for g in projecao.cadastrados(sessao)] == ["cedo", "tarde"]


# ---- ferramenta da IA (chat do painel e Telegram) ----

def _ferramenta(sessao, dia=3, hoje=HOJE):
    from grammateus.modulos.financeiro import ferramentas
    from grammateus.nucleo.contexto import Contexto
    from grammateus.nucleo.ferramentas import RegistroFerramentas

    registro = RegistroFerramentas()
    ferramentas.registrar_ferramentas(registro)
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/x"), dia_fechamento_cartao=dia)
    return registro.executar("projecao_de_gastos", {}, Contexto(sessao=sessao, hoje=hoje, config=config))


def test_ferramenta_traz_so_totais_por_origem_sem_descricoes(sessao):
    _com_faturas(sessao)
    _cad(sessao, descricao="IPVA do carro", valor_centavos=35000, data=date(2026, 12, 20))
    _cad(sessao, descricao="Aluguel", valor_centavos=100000, tipo="mensal", data=None, dia_do_mes=10)
    r = _ferramenta(sessao)
    assert "IPVA" not in str(r) and "Aluguel" not in str(r)
    dez, jan, fev = r["meses"][:3]
    assert dez["mes"] == "2026-12" and dez["gastos_pontuais"]["centavos"] == 35000 and dez["gastos_mensais"]["centavos"] == 0
    assert jan["fatura_do_cartao"]["centavos"] == 15000 and jan["fatura_e_estimativa"] is False
    assert jan["gastos_mensais"]["centavos"] == 100000 and jan["total"]["centavos"] == 115000
    assert fev["fatura_do_cartao"]["centavos"] == 20000 and fev["fatura_e_estimativa"] is True
    assert r["fatura_aberta"]["fecha_em"] == "2027-01-03" and r["hoje"] == "2026-12-15"
    assert len(r["meses"]) == 6 and "garantia" in r["aviso"]


def test_ferramenta_usa_o_dia_de_fechamento_da_configuracao(sessao):
    assert _ferramenta(sessao, dia=20)["fatura_aberta"]["fecha_em"] == "2026-12-20"


def test_telegram_tem_a_projecao_agregada():
    from grammateus.canais.telegram import registro_agregado

    assert "projecao_de_gastos" in {d["function"]["name"] for d in registro_agregado().descricoes()}
