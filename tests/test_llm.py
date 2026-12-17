"""Testes do cliente da Mistral com transporte falso (nunca usa a rede)."""

import json
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.llm import (
    ClienteMistral,
    LLMIndisponivel,
    LLMNaoConfigurado,
    LLMRespostaInvalida,
    interpretar_resposta,
)

CHAVE = "chave-falsa-123"


def _cliente(tratador) -> tuple[ClienteMistral, list[httpx.Request]]:
    vistos: list[httpx.Request] = []

    def passo(requisicao: httpx.Request) -> httpx.Response:
        vistos.append(requisicao)
        return tratador(requisicao)

    http = httpx.Client(transport=httpx.MockTransport(passo))
    return ClienteMistral(SecretStr(CHAVE), "modelo-x", "https://api.exemplo/v1/", http), vistos


def _ok(corpo: dict):
    return lambda _: httpx.Response(200, json=corpo)


def test_manda_modelo_mensagens_ferramentas_e_chave():
    cliente, vistos = _cliente(_ok({"choices": [{"message": {"content": "oi"}}]}))
    resposta = cliente.conversar([{"role": "user", "content": "a"}], [{"type": "function"}])
    assert resposta.texto == "oi" and resposta.chamadas == []
    pedido = vistos[0]
    assert str(pedido.url) == "https://api.exemplo/v1/chat/completions"
    assert pedido.headers["authorization"] == f"Bearer {CHAVE}"
    corpo = json.loads(pedido.content)
    assert corpo["model"] == "modelo-x" and corpo["tool_choice"] == "auto" and corpo["tools"] == [{"type": "function"}]


def test_sem_ferramentas_nao_manda_o_campo():
    cliente, vistos = _cliente(_ok({"choices": [{"message": {"content": "oi"}}]}))
    cliente.conversar([], [])
    assert "tools" not in json.loads(vistos[0].content)


def test_le_chamadas_de_ferramenta():
    corpo = {
        "choices": [
            {
                "message": {
                    "content": "",
                    "tool_calls": [
                        {"id": "x1", "function": {"name": "total_do_mes", "arguments": '{"mes": "2026-12"}'}},
                        {"function": {"name": "gastos_fixos", "arguments": {}}},
                    ],
                }
            }
        ]
    }
    resposta = interpretar_resposta(corpo)
    assert resposta.texto is None
    assert [(c.id, c.nome, c.argumentos) for c in resposta.chamadas] == [
        ("x1", "total_do_mes", '{"mes": "2026-12"}'),
        ("chamada_1", "gastos_fixos", "{}"),
    ]


def test_conteudo_em_pedacos_e_juntado():
    corpo = {"choices": [{"message": {"content": [{"type": "text", "text": "a"}, {"type": "image", "x": 1}, {"type": "text", "text": "b"}]}}]}
    assert interpretar_resposta(corpo).texto == "ab"


@pytest.mark.parametrize("corpo", [{}, {"choices": []}, {"choices": [{}]}, [], {"choices": [{"message": {"tool_calls": [{"id": "1"}]}}]}])
def test_formato_invalido(corpo):
    with pytest.raises(LLMRespostaInvalida):
        interpretar_resposta(corpo)


def test_erro_http_nao_vaza_corpo_nem_chave():
    cliente, _ = _cliente(lambda _: httpx.Response(401, text=f"segredo {CHAVE}"))
    with pytest.raises(LLMIndisponivel) as e:
        cliente.conversar([], [])
    assert "401" in str(e.value) and "segredo" not in str(e.value) and CHAVE not in str(e.value)


def test_falha_de_rede_nao_vaza_detalhe():
    def cai(_):
        raise httpx.ConnectError("host-secreto.exemplo")

    cliente, _ = _cliente(cai)
    with pytest.raises(LLMIndisponivel) as e:
        cliente.conversar([], [])
    assert "ConnectError" in str(e.value) and "secreto" not in str(e.value)


def test_resposta_que_nao_e_json():
    cliente, _ = _cliente(lambda _: httpx.Response(200, text="<html>"))
    with pytest.raises(LLMRespostaInvalida):
        cliente.conversar([], [])


def test_da_configuracao_sem_chave_recusa():
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    with pytest.raises(LLMNaoConfigurado):
        ClienteMistral.da_configuracao(config)
    vazia = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), mistral_chave_api="  ")
    with pytest.raises(LLMNaoConfigurado):
        ClienteMistral.da_configuracao(vazia)


def test_da_configuracao_usa_modelo_e_url_do_env():
    config = Configuracao(
        _env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), mistral_chave_api="k", mistral_modelo="m1"
    )
    assert ClienteMistral.da_configuracao(config)._modelo == "m1"


def test_pedaco_so_conta_se_for_do_tipo_texto():
    corpo = {"choices": [{"message": {"content": [{"type": "image", "text": "x"}, {"type": "text", "text": "ok"}]}}]}
    assert interpretar_resposta(corpo).texto == "ok"


def test_argumentos_em_dicionario_mantem_acentos():
    corpo = {"choices": [{"message": {"tool_calls": [{"id": "1", "function": {"name": "f", "arguments": {"nome": "ação"}}}]}}]}
    assert interpretar_resposta(corpo).chamadas[0].argumentos == '{"nome": "ação"}'
