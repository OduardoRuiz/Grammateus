"""Limite mensal pelo painel: serviço e rotas. Dados FALSOS."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from grammateus.modulos.financeiro.servicos import orcamento
from grammateus.modulos.financeiro.servicos.orcamento import LimiteInvalido
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.painel.app import criar_app


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        yield s


def test_painel_vale_mais_que_o_env_e_none_volta_ao_env(sessao):
    assert orcamento.limite_em_uso(sessao, None) is None
    assert orcamento.limite_em_uso(sessao, 300000) == 300000
    orcamento.definir_limite(sessao, 450000)
    assert orcamento.limite_em_uso(sessao, 300000) == 450000
    orcamento.definir_limite(sessao, 500000)  # atualiza, não duplica
    assert orcamento.limite_do_painel(sessao) == 500000
    orcamento.definir_limite(sessao, None)
    assert orcamento.limite_do_painel(sessao) is None and orcamento.limite_em_uso(sessao, 300000) == 300000
    orcamento.definir_limite(sessao, None)  # apagar o que não existe não levanta


@pytest.mark.parametrize("valor", [0, -1, orcamento.LIMITE_MAXIMO_CENTAVOS + 1])
def test_limite_fora_da_faixa_e_recusado(sessao, valor):
    with pytest.raises(LimiteInvalido):
        orcamento.definir_limite(sessao, valor)
    assert orcamento.limite_do_painel(sessao) is None


def test_limites_exatos_valem(sessao):
    orcamento.definir_limite(sessao, 1)
    assert orcamento.limite_do_painel(sessao) == 1
    orcamento.definir_limite(sessao, orcamento.LIMITE_MAXIMO_CENTAVOS)
    assert orcamento.limite_do_painel(sessao) == orcamento.LIMITE_MAXIMO_CENTAVOS


def _app(limite_env=None, acesso=False):
    motor = criar_motor()
    criar_tabelas(motor)
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/x"), limite_mensal=limite_env)
    app = criar_app(config, criar_fabrica_sessao(motor), hoje=lambda: date(2026, 12, 15), hosts_extras=["testserver"], exigir_acesso=acesso)
    return TestClient(app)


def _definir(c, **corpo):
    return c.post("/api/ajustes/limite", json=corpo)


def test_estado_inicial_env_painel_e_nada():
    assert _app().get("/api/ajustes").json() == {"limite_centavos": None, "origem": None}
    assert _app(Decimal("3000")).get("/api/ajustes").json() == {"limite_centavos": 300000, "origem": "env"}


def test_definir_e_remover_pelo_painel_muda_o_mentor_sem_reiniciar():
    c = _app(Decimal("3000"))
    assert _definir(c, limite_centavos=450050, confirmado=True).json() == {"limite_centavos": 450050, "origem": "painel"}
    assert c.get("/api/mes").json()["limite_centavos"] == 450050
    assert _definir(c, limite_centavos=None, confirmado=True).json() == {"limite_centavos": 300000, "origem": "env"}
    assert c.get("/api/mes").json()["limite_centavos"] == 300000


def test_validacao_das_rotas():
    c = _app()
    for corpo in (
        {"limite_centavos": 100},
        {"limite_centavos": 100, "confirmado": False},
        {"limite_centavos": 100, "confirmado": True, "x": 1},
        {"limite_centavos": 0, "confirmado": True},
        {"limite_centavos": -5, "confirmado": True},
        {"limite_centavos": orcamento.LIMITE_MAXIMO_CENTAVOS + 1, "confirmado": True},
        {"limite_centavos": "abc", "confirmado": True},
        {"limite_centavos": 10.5, "confirmado": True},
    ):
        assert _definir(c, **corpo).status_code == 422, corpo
    assert c.get("/api/ajustes").json()["origem"] is None


def test_rota_so_json_mesma_origem_e_com_login():
    c = _app()
    assert c.post("/api/ajustes/limite", content=b'{"limite_centavos":1,"confirmado":true}').status_code == 403
    assert c.post("/api/ajustes/limite", json={"limite_centavos": 1, "confirmado": True}, headers={"Origin": "http://evil.example"}).status_code == 403
    fechado = _app(acesso=True)
    assert fechado.get("/api/ajustes").status_code == 401
    assert _definir(fechado, limite_centavos=1, confirmado=True).status_code == 401


def test_um_centavo_e_o_minimo_aceito_pela_rota():
    assert _definir(_app(), limite_centavos=1, confirmado=True).json()["limite_centavos"] == 1
