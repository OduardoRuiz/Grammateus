"""Metas por categoria: serviço, rotas e aviso pelo Telegram. Dados FALSOS."""

from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from grammateus.modulos.avisos.servicos import avisos
from grammateus.modulos.financeiro.modelos import Conta, Transacao
from grammateus.modulos.financeiro.servicos import metas
from grammateus.modulos.financeiro.servicos.categorias import CategoriaInvalida
from grammateus.modulos.financeiro.servicos.metas import MetaInvalida, SituacaoMeta, definir_meta, situacao_das_metas
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import ConfigAvisos, Configuracao
from grammateus.painel.app import criar_app

HOJE = date(2026, 12, 15)
MERCADO = "mercado e alimentação"
_n = [0]


def _cfg(**mudar) -> ConfigAvisos:
    base = dict(limite=True, resumo_semanal=False, contratos=False, extrato=False, percentuais=(80, 100),
                dias_contratos=(60, 30), dias_extrato=7, silencio_inicio=22, silencio_fim=7)  # fmt: skip
    return ConfigAvisos(**{**base, **mudar})


def _gasto(sessao, centavos, nome="MERCADO BOM", dia=date(2026, 12, 5)):
    _n[0] += 1
    sessao.add(Transacao(conta_id=1, data=dia, valor_centavos=-centavos, descricao="x",
                         operacao="PIX", contraparte=nome, ocorrencia=_n[0]))
    sessao.flush()


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        yield s


def test_definir_atualiza_apaga_e_situacao_soma_o_mes(sessao):
    assert situacao_das_metas(sessao, HOJE) == []
    definir_meta(sessao, MERCADO, 100000)
    definir_meta(sessao, MERCADO, 50000)  # atualiza, não duplica
    definir_meta(sessao, "transporte", 20000)
    _gasto(sessao, 12000)
    _gasto(sessao, 99999, dia=date(2026, 11, 30))  # outro mês não conta
    assert situacao_das_metas(sessao, HOJE) == [
        SituacaoMeta(MERCADO, 50000, 12000),
        SituacaoMeta("transporte", 20000, 0),
    ]
    definir_meta(sessao, MERCADO, None)
    definir_meta(sessao, MERCADO, None)  # apagar o que não existe não levanta
    assert metas.carregar_metas(sessao) == {"transporte": 20000}


def test_percentual_arredonda_para_baixo():
    assert SituacaoMeta(MERCADO, 300, 100).percentual == 33
    assert SituacaoMeta(MERCADO, 100, 100).percentual == 100
    assert SituacaoMeta(MERCADO, 100, 150).percentual == 150


@pytest.mark.parametrize("valor", [0, -5, LIMITE_MAXIMO_CENTAVOS + 1])
def test_valor_fora_da_faixa_e_recusado(sessao, valor):
    with pytest.raises(MetaInvalida):
        definir_meta(sessao, MERCADO, valor)
    assert metas.carregar_metas(sessao) == {}


def test_limites_exatos_valem(sessao):
    definir_meta(sessao, MERCADO, 1)
    definir_meta(sessao, MERCADO, LIMITE_MAXIMO_CENTAVOS)
    assert metas.carregar_metas(sessao) == {MERCADO: LIMITE_MAXIMO_CENTAVOS}


def test_categoria_invalida_e_fatura_do_cartao_sao_recusadas(sessao):
    with pytest.raises(CategoriaInvalida):
        definir_meta(sessao, "inventada", 1000)
    with pytest.raises(CategoriaInvalida):
        definir_meta(sessao, "inventada", None)
    with pytest.raises(MetaInvalida):
        definir_meta(sessao, "fatura do cartão", 1000)
    assert metas.carregar_metas(sessao) == {}


# ---- avisos ----

def test_aviso_so_ao_cruzar_so_a_marca_mais_alta_e_uma_vez_por_mes(sessao):
    definir_meta(sessao, MERCADO, 10000)
    _gasto(sessao, 7999)
    assert avisos.avisos_das_metas(sessao, _cfg(), HOJE) == []  # 79%: ainda não
    _gasto(sessao, 1)  # 80%
    (a,) = avisos.avisos_das_metas(sessao, _cfg(), HOJE)
    assert a.marca == f"meta:{MERCADO}:80:2026-12" and a.chaves == (a.marca,)
    assert "80%" in a.texto and MERCADO in a.texto and "R$ 80,00" in a.texto and "R$ 100,00" in a.texto
    _gasto(sessao, 5000)  # 130%: marca 100, e a 80 conta como já avisada
    (a,) = avisos.avisos_das_metas(sessao, _cfg(), HOJE)
    assert a.marca == f"meta:{MERCADO}:100:2026-12"
    assert a.chaves == (f"meta:{MERCADO}:80:2026-12", f"meta:{MERCADO}:100:2026-12")
    assert "130%" in a.texto


def test_aviso_de_meta_respeita_a_chave_do_limite_e_nao_avisa_sem_meta(sessao):
    _gasto(sessao, 5000)
    assert avisos.avisos_das_metas(sessao, _cfg(), HOJE) == []
    definir_meta(sessao, MERCADO, 1000)
    assert avisos.avisos_das_metas(sessao, _cfg(limite=False), HOJE) == []
    assert len(avisos.avisos_das_metas(sessao, _cfg(), HOJE)) == 1


def test_enviar_avisos_manda_a_meta_uma_vez_e_de_novo_no_mes_seguinte(sessao):
    definir_meta(sessao, MERCADO, 10000)
    _gasto(sessao, 9000)
    enviados: list[str] = []
    agora = datetime(2026, 12, 15, 10, 0)
    assert avisos.enviar_avisos(sessao, _cfg(), None, agora, enviados.append) == 1
    assert avisos.enviar_avisos(sessao, _cfg(), None, agora, enviados.append) == 0
    assert len(enviados) == 1 and "90%" in enviados[0]
    _gasto(sessao, 9000, dia=date(2027, 1, 5))
    assert avisos.enviar_avisos(sessao, _cfg(), None, datetime(2027, 1, 6, 10, 0), enviados.append) == 1


def test_nenhum_nome_de_terceiro_vai_no_aviso(sessao):
    definir_meta(sessao, MERCADO, 1000)
    _gasto(sessao, 5000, nome="MERCADO DO FULANO")
    (a,) = avisos.avisos_das_metas(sessao, _cfg(), HOJE)
    assert "FULANO" not in a.texto.upper()


# ---- rotas ----

def _cliente():
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    with fabrica() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        _gasto(s, 3000)
        s.commit()
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/x"))
    app = criar_app(config, fabrica, hoje=lambda: HOJE, hosts_extras=["testserver"], exigir_acesso=False)
    return TestClient(app)


def test_rotas_leem_gravam_e_apagam():
    c = _cliente()
    assert c.get("/api/metas").json() == {"metas": []}
    r = c.post("/api/metas", json={"categoria": MERCADO, "limite_centavos": 10000, "confirmado": True})
    assert r.status_code == 200
    assert r.json() == {"metas": [{"categoria": MERCADO, "meta_centavos": 10000, "gasto_centavos": 3000, "percentual": 30}]}
    r = c.post("/api/metas", json={"categoria": MERCADO, "limite_centavos": None, "confirmado": True})
    assert r.json() == {"metas": []}


@pytest.mark.parametrize(
    "corpo",
    [
        {"categoria": MERCADO, "limite_centavos": 100},
        {"categoria": MERCADO, "limite_centavos": 100, "confirmado": False},
        {"categoria": MERCADO, "limite_centavos": 100, "confirmado": True, "id": 1},
        {"categoria": MERCADO, "limite_centavos": 0, "confirmado": True},
        {"categoria": MERCADO, "limite_centavos": LIMITE_MAXIMO_CENTAVOS + 1, "confirmado": True},
        {"categoria": "", "limite_centavos": 100, "confirmado": True},
        {"categoria": "x" * 41, "limite_centavos": 100, "confirmado": True},
    ],
)
def test_pedidos_invalidos_nao_gravam(corpo):
    c = _cliente()
    assert c.post("/api/metas", json=corpo).status_code == 422
    assert c.get("/api/metas").json() == {"metas": []}


def test_erros_de_negocio_voltam_como_json():
    c = _cliente()
    for categoria in ("inventada", "fatura do cartão"):
        r = c.post("/api/metas", json={"categoria": categoria, "limite_centavos": 100, "confirmado": True})
        assert r.status_code >= 400 and "erro" in r.json()
    assert c.get("/api/metas").json() == {"metas": []}


def test_limites_validos_do_corpo_passam():
    c = _cliente()
    for v in (1, LIMITE_MAXIMO_CENTAVOS):
        assert c.post("/api/metas", json={"categoria": MERCADO, "limite_centavos": v, "confirmado": True}).status_code == 200
    assert c.post("/api/metas", json={"categoria": "x" * 40, "limite_centavos": None, "confirmado": True}).status_code >= 400


def test_sem_login_e_recusado():
    motor = criar_motor()
    criar_tabelas(motor)
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/x"))
    app = criar_app(config, criar_fabrica_sessao(motor), hoje=lambda: HOJE, hosts_extras=["testserver"], exigir_acesso=True)
    c = TestClient(app)
    assert c.get("/api/metas").status_code == 401
    assert c.post("/api/metas", json={"categoria": MERCADO, "limite_centavos": 1, "confirmado": True}).status_code == 401
