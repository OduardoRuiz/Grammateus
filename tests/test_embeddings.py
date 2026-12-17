"""Testes dos embeddings da Mistral com transporte falso (nunca usa a rede)."""

import json

import httpx
import pytest
from pydantic import SecretStr

from grammateus.nucleo.embeddings import LOTE_MAXIMO, EmbeddingsMistral
from grammateus.nucleo.llm import LLMIndisponivel, LLMRespostaInvalida

CHAVE = "chave-falsa-456"


def _cliente(tratador):
    vistos = []

    def passo(req):
        vistos.append(req)
        return tratador(req)

    http = httpx.Client(transport=httpx.MockTransport(passo))
    return EmbeddingsMistral(SecretStr(CHAVE), "modelo-e", "https://api.exemplo/v1/", http), vistos


def _ecoa(req):
    entrada = json.loads(req.content)["input"]
    return httpx.Response(200, json={"data": [{"index": i, "embedding": [float(len(t))]} for i, t in enumerate(entrada)]})


def test_envia_modelo_texto_e_chave():
    cliente, vistos = _cliente(_ecoa)
    assert cliente.vetores(["ab", "cde"]) == [[2.0], [3.0]]
    pedido = vistos[0]
    assert str(pedido.url) == "https://api.exemplo/v1/embeddings" and pedido.headers["authorization"] == f"Bearer {CHAVE}"
    assert json.loads(pedido.content) == {"model": "modelo-e", "input": ["ab", "cde"]}


def test_divide_em_lotes_de_16_e_mantem_a_ordem():
    cliente, vistos = _cliente(_ecoa)
    textos = ["x" * (i + 1) for i in range(40)]
    assert LOTE_MAXIMO == 16
    assert cliente.vetores(textos) == [[float(i + 1)] for i in range(40)]
    assert [len(json.loads(v.content)["input"]) for v in vistos] == [16, 16, 8]


def test_sem_textos_nao_chama_a_api():
    cliente, vistos = _cliente(_ecoa)
    assert cliente.vetores([]) == [] and vistos == []


def test_reordena_pelo_index_da_resposta():
    corpo = {"data": [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]}
    cliente, _ = _cliente(lambda _: httpx.Response(200, json=corpo))
    assert cliente.vetores(["a", "b"]) == [[1.0], [2.0]]


@pytest.mark.parametrize("corpo", [{}, {"data": [{"index": 0}]}, {"data": []}, {"data": [{"index": 0, "embedding": [1.0]}]}, []])
def test_resposta_invalida(corpo):
    cliente, _ = _cliente(lambda _: httpx.Response(200, json=corpo))
    with pytest.raises(LLMRespostaInvalida):
        cliente.vetores(["a", "b"])


def test_resposta_que_nao_e_json():
    cliente, _ = _cliente(lambda _: httpx.Response(200, text="<html>"))
    with pytest.raises(LLMRespostaInvalida):
        cliente.vetores(["a"])


def test_erros_nao_vazam_corpo_nem_chave():
    cliente, _ = _cliente(lambda _: httpx.Response(429, text=f"segredo {CHAVE}"))
    with pytest.raises(LLMIndisponivel) as e:
        cliente.vetores(["a"])
    assert "429" in str(e.value) and "segredo" not in str(e.value) and CHAVE not in str(e.value)


def test_falha_de_rede_nao_vaza_detalhe():
    def cai(_):
        raise httpx.ConnectError("host-secreto")

    cliente, _ = _cliente(cai)
    with pytest.raises(LLMIndisponivel) as e:
        cliente.vetores(["a"])
    assert "ConnectError" in str(e.value) and "secreto" not in str(e.value)
