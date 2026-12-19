"""Testes do painel (só leitura). Banco de demonstração em memória, tudo inventado."""

import hashlib
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.painel.app import _registro_so_leitura, criar_app
from scripts.popular_demo import popular

HOJE = date(2026, 12, 13)


def _montar(limite: str | None = "7000") -> tuple[TestClient, Configuracao]:
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    with fabrica() as sessao:
        popular(sessao, HOJE)
        sessao.commit()
    config = Configuracao(
        _env_file=None, pasta_dados=Path("C:/dados_falsos_agente"),
        limite_mensal=Decimal(limite) if limite else None,
    )  # fmt: skip
    app = criar_app(config, fabrica, hoje=lambda: HOJE, hosts_extras=["testserver"])
    return TestClient(app), config


@pytest.fixture(scope="module")
def cliente() -> TestClient:
    return _montar()[0]


# ---------- /api/mes ----------


def test_mes_padrao_e_o_de_hoje_com_mentor_e_fixos(cliente):
    r = cliente.get("/api/mes")
    assert r.status_code == 200
    d = r.json()
    assert (d["mes"], d["hoje"], d["e_mes_atual"]) == ("2026-12", "2026-12-13", True)
    assert d["mentor"]["disponivel"] is True and d["mentor"]["limite"]["centavos"] == 700000
    assert d["fixos"]["fixos"] != []


def test_traz_os_blocos_que_a_tela_usa(cliente):
    d = cliente.get("/api/mes?mes=2026-11").json()
    assert set(d) == {"hoje", "mes", "e_mes_atual", "resumo", "categorias", "comparacao",
                      "maiores_gastos", "com_quem", "por_dia", "limite_centavos", "extrato", "mentor", "fixos"}  # fmt: skip
    assert d["resumo"]["periodo"] == {"inicio": "2026-11-01", "fim": "2026-11-30"}
    assert d["categorias"]["periodo"] == d["resumo"]["periodo"]
    assert len(d["maiores_gastos"]["gastos"]) == 8 and len(d["com_quem"]["nomes"]) == 8


def test_mes_passado_nao_tem_mentor_nem_fixos(cliente):
    d = cliente.get("/api/mes?mes=2026-06").json()
    assert (d["e_mes_atual"], d["mentor"], d["fixos"]) == (False, None, None)


def test_mes_com_cartao_mostra_a_fatura_como_ja_detalhada(cliente):
    resumo = cliente.get("/api/mes?mes=2026-06").json()["resumo"]
    assert resumo["fatura_paga_do_cartao"]["centavos"] == 0
    assert resumo["fatura_paga_ja_detalhada"]["centavos"] > 0


def test_mes_sem_cartao_conta_a_fatura(cliente):
    resumo = cliente.get("/api/mes?mes=2026-01").json()["resumo"]
    assert resumo["fatura_paga_do_cartao"]["centavos"] > 0
    assert resumo["fatura_paga_ja_detalhada"]["centavos"] == 0


def test_mes_sem_dados_vem_zerado_sem_erro(cliente):
    d = cliente.get("/api/mes?mes=2020-01").json()
    assert d["resumo"]["saiu_total"]["centavos"] == 0
    assert d["categorias"]["categorias"] == [] and d["maiores_gastos"]["gastos"] == []


def test_sem_limite_o_mentor_diz_o_motivo():
    cliente, _ = _montar(limite=None)
    mentor = cliente.get("/api/mes").json()["mentor"]
    assert mentor["disponivel"] is False and "Ajustes" in mentor["motivo"]


@pytest.mark.parametrize("mes", ["2026-13", "2026-00", "26-12", "dezembro", "2026-1", "2026-12-01", "SEGREDO-123"])
def test_mes_invalido_da_422_sem_repetir_o_valor(cliente, mes):
    r = cliente.get("/api/mes", params={"mes": mes})
    assert r.status_code == 422
    assert r.json() == {"erro": "parâmetro inválido", "campos": ["mes"]}
    assert mes not in r.text


def test_por_dia_fecha_com_o_saiu_do_mes_e_vem_em_ordem(cliente):
    for mes in ("2026-11", "2026-01", "2026-12"):
        d = cliente.get("/api/mes", params={"mes": mes}).json()
        dias = d["por_dia"]["dias"]
        datas = [x["data"] for x in dias]
        assert datas == sorted(datas) and all(x.startswith(mes) for x in datas)
        assert sum(x["total"]["centavos"] for x in dias) == d["resumo"]["saiu_total"]["centavos"]


def test_limite_do_env_vai_para_a_tela_e_some_sem_ele(cliente):
    assert cliente.get("/api/mes").json()["limite_centavos"] == 700000
    sem_limite, _ = _montar(limite=None)
    assert sem_limite.get("/api/mes").json()["limite_centavos"] is None


# ---------- /api/historico ----------


def test_historico_lista_os_13_meses_em_ordem(cliente):
    d = cliente.get("/api/historico").json()
    meses = [m["mes"] for m in d["meses"]]
    assert d["hoje"] == "2026-12-13"
    assert meses == sorted(meses) and meses[0] == "2025-12" and meses[-1] == "2026-12" and len(meses) == 13
    assert all(m["saiu_total"]["centavos"] > 0 and m["entradas"]["centavos"] > 0 for m in d["meses"])


def test_historico_inclui_o_mes_de_hoje_mesmo_sem_dados():
    motor = criar_motor()
    criar_tabelas(motor)
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    app = criar_app(config, criar_fabrica_sessao(motor), hoje=lambda: HOJE, hosts_extras=["testserver"])
    meses = TestClient(app).get("/api/historico").json()["meses"]
    assert [m["mes"] for m in meses] == ["2026-12"]


# ---------- só leitura ----------


@pytest.mark.parametrize("metodo", ["post", "put", "patch", "delete"])
@pytest.mark.parametrize("caminho", ["/api/mes", "/api/historico", "/"])
def test_so_aceita_leitura(cliente, metodo, caminho):
    assert cliente.request(metodo.upper(), caminho, json={}).status_code == 405


def test_a_ferramenta_que_grava_nao_existe_no_painel():
    nomes = [d["function"]["name"] for d in _registro_so_leitura().descricoes()]
    assert "reclassificar_categoria" not in nomes
    assert len(nomes) == 16
    assert {"saldo_da_conta", "quanto_ate_o_salario"} <= set(nomes)


def test_nao_ha_rota_de_ferramentas_nem_de_escrita(cliente):
    assert cliente.get("/api/ferramentas/reclassificar_categoria").status_code == 404
    assert cliente.get("/api/reclassificar").status_code == 405  # só existe por POST, com confirmação


def test_documentacao_automatica_desligada(cliente):
    for caminho in ("/docs", "/redoc", "/openapi.json"):
        assert cliente.get(caminho).status_code == 404


# ---------- segurança ----------


def test_host_desconhecido_e_recusado(cliente):
    r = cliente.get("/api/mes", headers={"Host": "site-malicioso.example.com"})
    assert r.status_code == 400
    assert "centavos" not in r.text


@pytest.mark.parametrize("host", ["localhost", "localhost:8000", "127.0.0.1:8000"])
def test_hosts_locais_sao_aceitos(cliente, host):
    assert cliente.get("/api/historico", headers={"Host": host}).status_code == 200


def test_nome_do_tailscale_do_env_e_aceito():
    motor = criar_motor()
    criar_tabelas(motor)
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), painel_hosts=" meu-pc.exemplo.ts.net , ")
    app = criar_app(config, criar_fabrica_sessao(motor), hoje=lambda: HOJE)
    c = TestClient(app, base_url="http://meu-pc.exemplo.ts.net")
    assert c.get("/api/historico").status_code == 200
    assert TestClient(app, base_url="http://outro.exemplo.ts.net").get("/api/historico").status_code == 400


@pytest.mark.parametrize("caminho", ["/", "/api/mes", "/api/historico", "/estaticos/painel.js", "/api/mes?mes=lixo"])
def test_cabecalhos_de_seguranca_em_todas_as_respostas(cliente, caminho):
    h = cliente.get(caminho).headers
    assert "default-src 'self'" in h["content-security-policy"]
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["x-content-type-options"] == "nosniff"
    assert h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer"
    assert h["cache-control"] == "no-store"


def test_nenhuma_pagina_carrega_nada_de_fora(cliente):
    for caminho in ("/", "/estaticos/painel.js", "/estaticos/painel.css"):
        texto = cliente.get(caminho).text
        assert "http://" not in texto and "https://" not in texto


def test_js_nunca_usa_innerhtml(cliente):
    js = cliente.get("/estaticos/painel.js").text
    for perigoso in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert perigoso not in js


# ---------- a página ----------


def test_pagina_inicial_e_arquivos_estaticos(cliente):
    pagina = cliente.get("/")
    assert pagina.status_code == 200 and "Grammateus" in pagina.text
    assert pagina.headers["content-type"].startswith("text/html")
    assert cliente.get("/estaticos/painel.js").status_code == 200
    assert cliente.get("/estaticos/painel.css").status_code == 200
    assert cliente.get("/estaticos/nao_existe.js").status_code == 404


def test_echarts_e_servido_localmente_e_e_o_arquivo_registrado(cliente):
    leiame = (Path(__file__).parent.parent / "grammateus/painel/estaticos/vendor/LEIAME.txt").read_text("utf-8")
    r = cliente.get("/estaticos/vendor/echarts.min.js")
    assert r.status_code == 200 and "javascript" in r.headers["content-type"]
    assert len(r.content) > 500_000
    assert hashlib.sha256(r.content).hexdigest() in leiame  # não foi trocado nem corrompido
    assert "Apache-2.0" in leiame
    assert cliente.get("/estaticos/vendor/ECHARTS-LICENSE.txt").status_code == 200


def test_pagina_so_carrega_scripts_e_estilos_do_proprio_painel(cliente):
    html = cliente.get("/").text
    enderecos = re.findall(r'(?:src|href)="([^"]+)"', html)
    assert enderecos and all(e.startswith("/estaticos/") for e in enderecos)
    assert "<script>" not in html and "onclick" not in html  # nada de script embutido


def test_estaticos_nao_saem_da_pasta(cliente):
    assert cliente.get("/estaticos/../app.py").status_code in (400, 404)
    assert cliente.get("/estaticos/%2e%2e/app.py").status_code in (400, 404)


# ---------- erros do servidor não vazam ----------


def test_erro_interno_nao_devolve_detalhes(monkeypatch):
    cliente, _ = _montar()
    from grammateus.painel import app as modulo

    def explode(*_a, **_k):
        raise RuntimeError("segredo 111.444.777-35")

    monkeypatch.setattr(modulo, "_visao_do_mes", explode)
    sem_levantar = TestClient(cliente.app, raise_server_exceptions=False, base_url="http://localhost")
    r = sem_levantar.get("/api/mes")
    assert r.status_code == 500
    assert "111.444" not in r.text and "segredo" not in r.text


# ---------- abas por módulo ----------


def test_pagina_tem_uma_aba_e_uma_secao_para_cada_modulo(cliente):
    html = cliente.get("/").text
    abas = re.findall(r'data-aba="(\w+)"', html)
    secoes = re.findall(r'data-secao="(\w+)"', html)
    assert abas == secoes == ["financas", "chat", "projecao", "contas", "tarefas", "contratos", "ajustes"]
    assert "/estaticos/abas.js" in html and "Seu centro de controle" in html


def test_script_das_abas_conhece_os_mesmos_modulos(cliente):
    js = cliente.get("/estaticos/abas.js").text
    assert 'const ABAS = ["financas", "chat", "projecao", "contas", "tarefas", "contratos", "ajustes"];' in js
    assert "aba:mostrada" in js and "textContent" not in js  # sem montar HTML na mão


def test_aba_de_tarefas_tem_os_formularios_e_o_script_so_usa_textcontent(cliente):
    html = cliente.get("/").text
    for ident in ("tarefa-form", "tarefa-lista", "tarefa-historico", "lembrete-form", "lembrete-lista"):
        assert f'id="{ident}"' in html
    assert html.index("/estaticos/tarefas.js") < html.index("/estaticos/abas.js")  # escuta antes do 1º aviso de aba
    js = cliente.get("/estaticos/tarefas.js").text
    assert "innerHTML" not in js and "insertAdjacentHTML" not in js and "confirmado: true" in js
