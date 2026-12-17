"""Testes das rotas do chat e do botão de categoria. LLM falso, dados inventados."""

import json
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from grammateus.modulos.financeiro.ferramentas import registrar_ferramentas
from grammateus.modulos.financeiro.modelos import Reclassificacao, Transacao
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.chat import Chat
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.ferramentas import RegistroFerramentas
from grammateus.nucleo.llm import LLMIndisponivel, LLMRespostaInvalida
from grammateus.painel.app import criar_app
from scripts.popular_demo import popular
from tests.llm_falso import LLMFalso, chamada, texto

HOJE = date(2026, 12, 13)


def _montar(llm=None, anonimizador=None):
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    with fabrica() as sessao:
        popular(sessao, HOJE)
        sessao.commit()
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    chat = None
    if llm is not None:
        registro = RegistroFerramentas()
        registrar_ferramentas(registro)
        chat = Chat(llm, registro, anonimizador)
    app = criar_app(config, fabrica, hoje=lambda: HOJE, hosts_extras=["testserver"], chat=chat)
    return TestClient(app), fabrica


def _nome(fabrica) -> str:
    with fabrica() as sessao:
        return sessao.scalars(select(Transacao.contraparte).where(Transacao.contraparte.is_not(None))).first()


# ---------- chat ----------


def test_chat_sem_configuracao_responde_503():
    cliente, _ = _montar()
    assert cliente.get("/api/chat/status").json() == {"disponivel": False}
    r = cliente.post("/api/chat", json={"pergunta": "oi"})
    assert r.status_code == 503 and "chave" in r.json()["erro"]


def test_chat_responde():
    cliente, _ = _montar(LLMFalso([texto("Qual mês?")]))
    assert cliente.get("/api/chat/status").json() == {"disponivel": True}
    r = cliente.post("/api/chat", json={"pergunta": "quanto gastei?", "historico": [{"papel": "usuario", "texto": "oi"}]})
    assert r.status_code == 200 and r.json() == {"texto": "Qual mês?", "pendente": None}


@pytest.mark.parametrize(
    "corpo",
    [
        {},
        {"pergunta": ""},
        {"pergunta": "a" * 2001},
        {"pergunta": "oi", "extra": 1},
        {"pergunta": "oi", "historico": [{"papel": "sistema", "texto": "x"}]},
        {"pergunta": "oi", "historico": [{"papel": "usuario", "texto": "x"}] * 21},
        {"pergunta": "oi", "hoje": "2020-01-01"},  # a IA/cliente não manda 'hoje'
    ],
)
def test_chat_valida_a_entrada(corpo):
    cliente, _ = _montar(LLMFalso([texto("x")]))
    assert cliente.post("/api/chat", json=corpo).status_code == 422


def test_chat_erro_do_llm_vira_502_sem_detalhe():
    class Quebra:
        def conversar(self, m, f):
            raise LLMIndisponivel("O LLM respondeu com erro (código 500).")

    cliente, _ = _montar(Quebra())
    r = cliente.post("/api/chat", json={"pergunta": "oi"})
    assert r.status_code == 502 and "500" in r.json()["erro"]


def test_chat_resposta_invalida_vira_502():
    class Ruim:
        def conversar(self, m, f):
            raise LLMRespostaInvalida("A resposta do LLM veio vazia.")

    cliente, _ = _montar(Ruim())
    assert cliente.post("/api/chat", json={"pergunta": "oi"}).status_code == 502


def test_chat_pergunta_com_vazamento_e_bloqueada_ou_anonimizada():
    llm = LLMFalso([texto("Qual mês?")])
    cliente, _ = _montar(llm, Anonimizador({"CPF_EDUARDO": "111.444.777-35"}))
    r = cliente.post("/api/chat", json={"pergunta": "meu cpf 11144477735"})
    assert r.status_code == 200
    assert "11144477735" not in json.dumps(llm.recebidas[0]) and "[CPF EDUARDO]" in json.dumps(llm.recebidas[0])


def test_chat_pedido_de_gravar_so_executa_ao_confirmar():
    cliente, fabrica = _montar()
    nome = _nome(fabrica)
    llm = LLMFalso([chamada("reclassificar_categoria", json.dumps({"nome": nome, "categoria": "lazer e jogos"}))])
    cliente, fabrica = _montar(llm)
    r = cliente.post("/api/chat", json={"pergunta": f"mude {nome}"}).json()
    assert r["pendente"] and "reclassificar_categoria" in r["pendente"]["resumo"]
    with fabrica() as sessao:
        assert sessao.scalar(select(Reclassificacao)) is None
    ok = cliente.post("/api/chat/confirmar", json={"token": r["pendente"]["token"]}).json()
    assert ok["texto"].startswith("Pronto")
    with fabrica() as sessao:
        assert sessao.scalar(select(Reclassificacao)) is not None
    # segunda vez com o mesmo token não faz nada
    assert "não existe mais" in cliente.post("/api/chat/confirmar", json={"token": r["pendente"]["token"]}).json()["texto"]


def test_chat_cancelar():
    cliente, fabrica = _montar()
    nome = _nome(fabrica)
    llm = LLMFalso([chamada("reclassificar_categoria", json.dumps({"nome": nome, "categoria": "lazer e jogos"}))])
    cliente, fabrica = _montar(llm)
    r = cliente.post("/api/chat", json={"pergunta": "mude"}).json()
    assert "não executei" in cliente.post("/api/chat/cancelar", json={"token": r["pendente"]["token"]}).json()["texto"]
    assert "não existe mais" in cliente.post("/api/chat/confirmar", json={"token": r["pendente"]["token"]}).json()["texto"]


def test_chat_token_invalido_e_recusado_na_validacao():
    cliente, _ = _montar(LLMFalso([]))
    assert cliente.post("/api/chat/confirmar", json={"token": "curto"}).status_code == 422


def test_rotas_do_chat_recusam_host_estranho():
    cliente, _ = _montar(LLMFalso([texto("x")]))
    r = cliente.post("/api/chat", json={"pergunta": "oi"}, headers={"Host": "site-malicioso.example.com"})
    assert r.status_code == 400


# ---------- botão de categoria ----------


def test_lista_de_categorias():
    cliente, _ = _montar()
    cats = cliente.get("/api/categorias").json()["categorias"]
    assert "lazer e jogos" in cats and "sem categoria" not in cats


def test_reclassificar_grava_com_confirmacao():
    cliente, fabrica = _montar()
    nome = _nome(fabrica)
    r = cliente.post("/api/reclassificar", json={"nome": nome, "categoria": "lazer e jogos", "confirmado": True})
    assert r.status_code == 200 and r.json()["categoria"] == "lazer e jogos"
    with fabrica() as sessao:
        assert sessao.scalar(select(Reclassificacao.categoria)) == "lazer e jogos"


@pytest.mark.parametrize("confirmado", [False, "sim", None])
def test_reclassificar_sem_confirmacao_nao_grava(confirmado):
    cliente, fabrica = _montar()
    corpo = {"nome": _nome(fabrica), "categoria": "lazer e jogos"}
    if confirmado is not None:
        corpo["confirmado"] = confirmado
    assert cliente.post("/api/reclassificar", json=corpo).status_code == 422
    with fabrica() as sessao:
        assert sessao.scalar(select(Reclassificacao)) is None


def test_reclassificar_categoria_fora_da_lista():
    cliente, fabrica = _montar()
    r = cliente.post("/api/reclassificar", json={"nome": _nome(fabrica), "categoria": "inventada", "confirmado": True})
    assert r.status_code == 422
    with fabrica() as sessao:
        assert sessao.scalar(select(Reclassificacao)) is None


def test_reclassificar_nome_inexistente():
    cliente, _ = _montar()
    r = cliente.post("/api/reclassificar", json={"nome": "ninguem assim", "categoria": "lazer e jogos", "confirmado": True})
    assert r.status_code == 404


def test_reclassificar_muda_o_painel():
    cliente, fabrica = _montar()
    antes = cliente.get("/api/mes").json()
    nome = antes["com_quem"]["nomes"][0]["nome"]
    cliente.post("/api/reclassificar", json={"nome": nome, "categoria": "saúde", "confirmado": True})
    depois = cliente.get("/api/mes").json()
    assert depois["categorias"] != antes["categorias"]
    assert any(c["categoria"] == "saúde" for c in depois["categorias"]["categorias"])


# ---------- limites exatos da validação (números escritos por extenso) ----------


def test_pergunta_aceita_de_1_a_2000_caracteres():
    cliente, _ = _montar(LLMFalso([texto("a"), texto("b")]))
    assert cliente.post("/api/chat", json={"pergunta": "a"}).status_code == 200
    assert cliente.post("/api/chat", json={"pergunta": "a" * 2000}).status_code == 200


def test_historico_aceita_ate_20_mensagens_de_2000_caracteres():
    cliente, _ = _montar(LLMFalso([texto("a")]))
    historico = [{"papel": "usuario", "texto": "x" * 2000}] * 20
    assert cliente.post("/api/chat", json={"pergunta": "oi", "historico": historico}).status_code == 200
    assert cliente.post("/api/chat", json={"pergunta": "oi", "historico": historico + historico[:1]}).status_code == 422
    assert cliente.post("/api/chat", json={"pergunta": "oi", "historico": [{"papel": "usuario", "texto": "x" * 2001}]}).status_code == 422


def test_token_aceita_de_10_a_64_caracteres():
    cliente, _ = _montar(LLMFalso([]))
    for tamanho, esperado in [(9, 422), (10, 200), (64, 200), (65, 422)]:
        assert cliente.post("/api/chat/cancelar", json={"token": "t" * tamanho}).status_code == esperado


def test_reclassificar_limites_de_nome_e_categoria():
    cliente, _ = _montar()
    base = {"categoria": "lazer e jogos", "confirmado": True}
    assert cliente.post("/api/reclassificar", json={**base, "nome": ""}).status_code == 422
    assert cliente.post("/api/reclassificar", json={**base, "nome": "n" * 121}).status_code == 422
    assert cliente.post("/api/reclassificar", json={**base, "nome": "n" * 120}).status_code == 404  # válido, mas não existe
    assert cliente.post("/api/reclassificar", json={**base, "nome": "n"}).status_code == 404
    assert cliente.post("/api/reclassificar", json={"nome": "n", "categoria": "", "confirmado": True}).status_code == 422
    assert cliente.post("/api/reclassificar", json={"nome": "n", "categoria": "c" * 61, "confirmado": True}).status_code == 422
    assert cliente.post("/api/reclassificar", json={"nome": "n", "categoria": "c" * 60, "confirmado": True}).status_code == 422  # fora da lista


def test_vazamento_na_anonimizacao_responde_422_sem_enviar():
    from grammateus.nucleo.anonimizador import VazamentoDetectado

    class Sempre(Anonimizador):
        def verificar_sem_vazamento(self, texto_):
            raise VazamentoDetectado("falhou")

    llm = LLMFalso([])
    cliente, _ = _montar(llm, Sempre({"CPF_EDUARDO": "111.444.777-35"}))
    r = cliente.post("/api/chat", json={"pergunta": "qualquer"})
    assert r.status_code == 422 and "anonimização" in r.json()["erro"] and llm.recebidas == []
