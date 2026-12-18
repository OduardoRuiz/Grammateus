"""Palavras de categoria e correção de fixos feitas pelo dono: serviço e rotas. Dados FALSOS."""

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from grammateus.modulos.financeiro.esquemas import Periodo
from grammateus.modulos.financeiro.modelos import Conta, Reclassificacao, Transacao
from grammateus.modulos.financeiro.servicos import categorias, recorrentes
from grammateus.modulos.financeiro.servicos.categorias import (
    CategoriaInvalida,
    RegraInvalida,
    adicionar_regra,
    classificar,
    remover_regra,
)
from grammateus.modulos.financeiro.servicos.recorrentes import (
    FixoInvalido,
    FixoNaoEncontrado,
    ajustar_fixo,
    desfazer_ajuste_fixo,
    detectar_fixos,
)
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.painel.app import criar_app

HOJE = date(2026, 12, 15)
_n = [0]


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        yield s


def _gasto(sessao, centavos, nome, dia, operacao="PIX"):
    _n[0] += 1
    sessao.add(Transacao(conta_id=1, data=dia, valor_centavos=-centavos, descricao="x",
                         operacao=operacao, contraparte=nome, ocorrencia=_n[0]))
    sessao.flush()


def _tres_meses(sessao, nome, centavos=10000, dia=10):
    for mes in (9, 10, 11):
        _gasto(sessao, centavos, nome, date(2026, mes, dia))


# ---- palavras de categoria ----

def test_palavra_do_dono_vale_mais_que_a_regra_da_casa_e_menos_que_a_troca_manual():
    assert classificar("PIX", "PADOCA DO ZE", {}) == categorias.SEM_CATEGORIA
    regras = {"padoca": "lazer e jogos"}
    assert classificar("PIX", "PADOCA DO ZE", {}, regras) == "lazer e jogos"
    # 'mercado' é regra da casa; a palavra do dono ganha
    assert classificar("PIX", "MERCADO BOM", {}, {"mercado": "transporte"}) == "transporte"
    # a troca manual por nome ganha da palavra
    assert classificar("PIX", "PADOCA DO ZE", {"PADOCA DO ZE": "saúde"}, regras) == "saúde"


def test_adicionar_normaliza_atualiza_e_apaga(sessao):
    assert adicionar_regra(sessao, "  Açaí ", "mercado e alimentação") == "acai"
    adicionar_regra(sessao, "ACAI", "lazer e jogos")  # atualiza, não duplica
    assert categorias.carregar_regras_do_dono(sessao) == {"acai": "lazer e jogos"}
    remover_regra(sessao, "Açaí")
    assert categorias.carregar_regras_do_dono(sessao) == {}
    remover_regra(sessao, "acai")  # apagar o que não existe não levanta


@pytest.mark.parametrize("palavra", ["", "   ", "duas palavras", "ab", "x" * 41, "!!!"])
def test_palavra_invalida_e_recusada(sessao, palavra):
    with pytest.raises(RegraInvalida):
        adicionar_regra(sessao, palavra, "transporte")
    assert categorias.carregar_regras_do_dono(sessao) == {}


def test_limites_do_tamanho_da_palavra(sessao):
    adicionar_regra(sessao, "abc", "transporte")
    adicionar_regra(sessao, "x" * 40, "transporte")
    assert len(categorias.carregar_regras_do_dono(sessao)) == 2


def test_categoria_fora_da_lista_e_recusada(sessao):
    with pytest.raises(CategoriaInvalida):
        adicionar_regra(sessao, "padoca", "inventada")
    with pytest.raises(RegraInvalida):
        remover_regra(sessao, "duas palavras")


def test_totais_por_categoria_usam_a_palavra_do_dono(sessao):
    _gasto(sessao, 5000, "PADOCA DO ZE", date(2026, 12, 5))
    periodo = Periodo(inicio=date(2026, 12, 1), fim=date(2026, 12, 31))
    assert categorias.totais_por_categoria(sessao, periodo) == {categorias.SEM_CATEGORIA: (5000, 1)}
    adicionar_regra(sessao, "padoca", "lazer e jogos")
    assert categorias.totais_por_categoria(sessao, periodo) == {"lazer e jogos": (5000, 1)}
    sessao.add(Reclassificacao(nome="PADOCA DO ZE", categoria="saúde"))
    sessao.flush()
    assert categorias.totais_por_categoria(sessao, periodo) == {"saúde": (5000, 1)}


# ---- fixos ----

def test_excluir_tira_da_lista_e_desfazer_devolve(sessao):
    _tres_meses(sessao, "LUZ CASA")
    assert [f.nome for f in detectar_fixos(sessao, HOJE)] == ["LUZ CASA"]
    assert ajustar_fixo(sessao, "luz casa", "excluir") == "LUZ CASA"
    assert detectar_fixos(sessao, HOJE) == []
    desfazer_ajuste_fixo(sessao, "LUZ CASA")
    assert [f.nome for f in detectar_fixos(sessao, HOJE)] == ["LUZ CASA"]
    desfazer_ajuste_fixo(sessao, "LUZ CASA")  # de novo: nada acontece


def test_incluir_poe_na_lista_com_valor_e_dia_e_diz_se_ja_pagou(sessao):
    _gasto(sessao, 8000, "ACADEMIA", date(2026, 11, 3))  # só 1 mês: a regra não acha
    assert detectar_fixos(sessao, HOJE) == []
    ajustar_fixo(sessao, "academia", "incluir", 9000, 5)
    (fixo,) = detectar_fixos(sessao, HOJE)
    assert (fixo.nome, fixo.valor_esperado_centavos, fixo.dia_tipico) == ("ACADEMIA", 9000, 5)
    assert fixo.pendente and fixo.pago_no_mes_centavos == 0
    _gasto(sessao, 9000, "ACADEMIA", date(2026, 12, 5))
    (fixo,) = detectar_fixos(sessao, HOJE)
    assert not fixo.pendente and fixo.pago_no_mes_centavos == 9000


def test_incluir_vale_mais_que_a_deteccao_e_trocar_a_acao_substitui(sessao):
    _tres_meses(sessao, "LUZ CASA", 10000, 10)
    ajustar_fixo(sessao, "LUZ CASA", "incluir", 12000, 20)
    (fixo,) = detectar_fixos(sessao, HOJE)
    assert (fixo.valor_esperado_centavos, fixo.dia_tipico) == (12000, 20)
    ajustar_fixo(sessao, "LUZ CASA", "excluir")  # troca a ação: não duplica
    assert detectar_fixos(sessao, HOJE) == []
    assert recorrentes.carregar_ajustes(sessao)["LUZ CASA"].valor_centavos is None


@pytest.mark.parametrize(
    "acao,valor,dia",
    [
        ("incluir", None, 5), ("incluir", 0, 5), ("incluir", recorrentes.VALOR_MAXIMO_CENTAVOS + 1, 5),
        ("incluir", 100, None), ("incluir", 100, 0), ("incluir", 100, 32),
        ("excluir", 100, None), ("excluir", None, 5), ("apagar", None, None),
    ],
)
def test_ajuste_invalido_e_recusado(sessao, acao, valor, dia):
    _tres_meses(sessao, "LUZ CASA")
    with pytest.raises(FixoInvalido):
        ajustar_fixo(sessao, "LUZ CASA", acao, valor, dia)
    assert recorrentes.carregar_ajustes(sessao) == {}


def test_limites_validos_do_ajuste(sessao):
    _tres_meses(sessao, "LUZ CASA")
    ajustar_fixo(sessao, "LUZ CASA", "incluir", 1, 1)
    ajustar_fixo(sessao, "LUZ CASA", "incluir", recorrentes.VALOR_MAXIMO_CENTAVOS, 31)


def test_nome_sem_lancamento_e_vazio_sao_recusados(sessao):
    with pytest.raises(FixoNaoEncontrado):
        ajustar_fixo(sessao, "NADA AQUI", "excluir")
    with pytest.raises(FixoInvalido):
        ajustar_fixo(sessao, "!!!", "excluir")


# ---- rotas ----

def _cliente():
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    with fabrica() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        _tres_meses(s, "LUZ CASA")
        s.commit()
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/x"))
    app = criar_app(config, fabrica, hoje=lambda: HOJE, hosts_extras=["testserver"], exigir_acesso=False)
    return TestClient(app)


def test_rotas_leem_e_gravam_com_confirmacao():
    c = _cliente()
    estado = c.get("/api/categorias/ajustes").json()
    assert estado["categorias"] == list(categorias.CATEGORIAS) and estado["regras"] == []
    assert [f["nome"] for f in estado["fixos"]] == ["LUZ CASA"]

    r = c.post("/api/categorias/regra", json={"palavra": "Padoca", "categoria": "transporte", "confirmado": True})
    assert r.status_code == 200 and r.json()["regras"] == [{"palavra": "padoca", "categoria": "transporte"}]
    r = c.post("/api/categorias/regra/apagar", json={"palavra": "padoca", "confirmado": True})
    assert r.json()["regras"] == []

    r = c.post("/api/fixos/ajustar", json={"nome": "luz casa", "acao": "excluir", "confirmado": True})
    assert r.json()["fixos"] == [] and r.json()["ajustes_de_fixos"][0]["nome"] == "LUZ CASA"
    r = c.post("/api/fixos/desfazer", json={"nome": "LUZ CASA", "confirmado": True})
    assert [f["nome"] for f in r.json()["fixos"]] == ["LUZ CASA"] and r.json()["ajustes_de_fixos"] == []


@pytest.mark.parametrize(
    "caminho,corpo",
    [
        ("/api/categorias/regra", {"palavra": "padoca", "categoria": "transporte"}),
        ("/api/categorias/regra/apagar", {"palavra": "padoca"}),
        ("/api/fixos/ajustar", {"nome": "LUZ CASA", "acao": "excluir"}),
        ("/api/fixos/desfazer", {"nome": "LUZ CASA"}),
    ],
)
def test_sem_confirmacao_ou_com_campo_extra_nao_grava(caminho, corpo):
    c = _cliente()
    assert c.post(caminho, json=corpo).status_code == 422
    assert c.post(caminho, json={**corpo, "confirmado": False}).status_code == 422
    assert c.post(caminho, json={**corpo, "confirmado": True, "id": 1}).status_code == 422
    assert c.get("/api/categorias/ajustes").json()["regras"] == []
    assert c.get("/api/categorias/ajustes").json()["ajustes_de_fixos"] == []


def test_erros_de_negocio_voltam_como_json_e_nao_gravam():
    c = _cliente()
    r = c.post("/api/categorias/regra", json={"palavra": "duas palavras", "categoria": "transporte", "confirmado": True})
    assert r.status_code >= 400 and "erro" in r.json()
    r = c.post("/api/categorias/regra", json={"palavra": "padoca", "categoria": "inventada", "confirmado": True})
    assert r.status_code >= 400 and "erro" in r.json()
    r = c.post("/api/fixos/ajustar", json={"nome": "NADA", "acao": "excluir", "confirmado": True})
    assert r.status_code >= 400 and "erro" in r.json()
    r = c.post("/api/fixos/ajustar", json={"nome": "LUZ CASA", "acao": "incluir", "confirmado": True})
    assert r.status_code >= 400
    assert c.get("/api/categorias/ajustes").json()["regras"] == []


def test_gravar_sem_login_e_recusado():
    motor = criar_motor()
    criar_tabelas(motor)
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/x"))
    app = criar_app(config, criar_fabrica_sessao(motor), hoje=lambda: HOJE, hosts_extras=["testserver"], exigir_acesso=True)
    c = TestClient(app)
    assert c.get("/api/categorias/ajustes").status_code == 401
    assert c.post("/api/fixos/desfazer", json={"nome": "X", "confirmado": True}).status_code == 401


@pytest.mark.parametrize(
    "corpo",
    [
        {"nome": "LUZ CASA", "acao": "incluir", "valor_centavos": 0, "dia": 5},
        {"nome": "LUZ CASA", "acao": "incluir", "valor_centavos": recorrentes.VALOR_MAXIMO_CENTAVOS + 1, "dia": 5},
        {"nome": "LUZ CASA", "acao": "incluir", "valor_centavos": 100, "dia": 0},
        {"nome": "LUZ CASA", "acao": "incluir", "valor_centavos": 100, "dia": 32},
        {"nome": "", "acao": "excluir"},
        {"nome": "x" * 121, "acao": "excluir"},
        {"nome": "LUZ CASA", "acao": "apagar"},
    ],
)
def test_limites_do_corpo_das_rotas_de_fixos(corpo):
    c = _cliente()
    assert c.post("/api/fixos/ajustar", json={**corpo, "confirmado": True}).status_code == 422


def test_limites_validos_do_corpo_passam():
    c = _cliente()
    ok = {"nome": "LUZ CASA", "acao": "incluir", "confirmado": True}
    assert c.post("/api/fixos/ajustar", json={**ok, "valor_centavos": 1, "dia": 1}).status_code == 200
    assert c.post("/api/fixos/ajustar", json={**ok, "valor_centavos": recorrentes.VALOR_MAXIMO_CENTAVOS, "dia": 31}).status_code == 200
    assert c.post("/api/fixos/desfazer", json={"nome": "x" * 120, "confirmado": True}).status_code == 200


def test_limites_do_corpo_das_palavras():
    c = _cliente()
    base = {"categoria": "transporte", "confirmado": True}
    assert c.post("/api/categorias/regra", json={**base, "palavra": ""}).status_code == 422
    assert c.post("/api/categorias/regra", json={**base, "palavra": "x" * 61}).status_code == 422
    assert c.post("/api/categorias/regra", json={"palavra": "padoca", "categoria": "", "confirmado": True}).status_code == 422
    assert c.post("/api/categorias/regra/apagar", json={"palavra": "", "confirmado": True}).status_code == 422
    assert c.post("/api/categorias/regra/apagar", json={"palavra": "x" * 61, "confirmado": True}).status_code == 422
