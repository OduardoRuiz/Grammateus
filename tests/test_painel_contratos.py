"""Aba Contratos: lista as fichas e só aprova com confirmação. Dados FALSOS."""

from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from contrato_falso import FICHA
from grammateus.modulos.contratos.modelos import Contrato, Trecho
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.painel.app import criar_app


@pytest.fixture
def ambiente():
    import json

    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    with fabrica() as s:
        c = Contrato(apelido="plano_saude", tipo="plano de saúde", sha256="a" * 64, importado_em=date(2026, 12, 1),
                     ficha_json=json.dumps(FICHA), ficha_revisada=False)  # fmt: skip
        s.add(c)
        s.flush()
        s.add_all([Trecho(contrato_id=c.id, ordem=i, clausula=f"Cláusula {i}", texto="x") for i in range(3)])
        s.add(Contrato(apelido="outro", tipo="seguro", sha256="b" * 64, importado_em=date(2026, 12, 2),
                       ficha_json=json.dumps({**FICHA, "multa_tipo": "nenhuma", "multa_percentual": None}), ficha_revisada=True))  # fmt: skip
        s.commit()
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    app = criar_app(config, fabrica, hosts_extras=["testserver"])
    return TestClient(app), fabrica


def _aprovar(c, **corpo):
    return c.post("/api/contratos/aprovar", json=corpo)


def test_lista_contratos_com_ficha_estado_e_trechos(ambiente):
    c, _ = ambiente
    dados = c.get("/api/contratos").json()["contratos"]
    assert [x["apelido"] for x in dados] == ["outro", "plano_saude"]
    plano = dados[1]
    assert (plano["tipo"], plano["revisada"], plano["trechos"], plano["importado_em"]) == ("plano de saúde", False, 3, "2026-12-01")
    assert plano["ficha"]["multa_percentual"] == 20 and plano["ficha"]["carencias"][0] == {"procedimento": "parto", "dias": 300}
    assert dados[0]["revisada"] is True and dados[0]["trechos"] == 0


def test_lista_vazia():
    motor = criar_motor()
    criar_tabelas(motor)
    app = criar_app(Configuracao(_env_file=None, pasta_dados=Path("C:/x")), criar_fabrica_sessao(motor), hosts_extras=["testserver"])
    assert TestClient(app).get("/api/contratos").json() == {"contratos": []}


def test_aprovar_exige_confirmado_apelido_valido_e_sem_campos_extras(ambiente):
    c, fabrica = ambiente
    for corpo in (
        {"apelido": "plano_saude"},
        {"apelido": "plano_saude", "confirmado": False},
        {"apelido": "plano_saude", "confirmado": True, "x": 1},
        {"apelido": "../../etc", "confirmado": True},
        {"apelido": "A", "confirmado": True},
        {"confirmado": True},
    ):
        assert _aprovar(c, **corpo).status_code == 422, corpo
    with fabrica() as s:
        assert s.scalar(select(Contrato.ficha_revisada).where(Contrato.apelido == "plano_saude")) is False


def test_aprovar_marca_como_revisada_e_apelido_desconhecido_da_404(ambiente):
    c, fabrica = ambiente
    assert _aprovar(c, apelido="plano_saude", confirmado=True).json() == {"ok": True}
    with fabrica() as s:
        assert s.scalar(select(Contrato.ficha_revisada).where(Contrato.apelido == "plano_saude")) is True
    r = _aprovar(c, apelido="nao_existe", confirmado=True)
    assert r.status_code == 404 and "Não há contrato" in r.json()["erro"]


def test_aprovar_so_aceita_json_e_mesma_origem(ambiente):
    c, _ = ambiente
    assert c.post("/api/contratos/aprovar", content=b'{"apelido":"plano_saude","confirmado":true}').status_code == 403
    assert c.post("/api/contratos/aprovar", json={"apelido": "plano_saude", "confirmado": True}, headers={"Origin": "http://evil.example"}).status_code == 403


def test_exige_login_quando_ligado():
    motor = criar_motor()
    criar_tabelas(motor)
    app = criar_app(Configuracao(_env_file=None, pasta_dados=Path("C:/x")), criar_fabrica_sessao(motor), hosts_extras=["testserver"], exigir_acesso=True)
    c = TestClient(app)
    assert c.get("/api/contratos").status_code == 401
    assert c.post("/api/contratos/aprovar", json={"apelido": "plano_saude", "confirmado": True}).status_code == 401
