"""Testes do chat com LLM falso. Dados inventados; nunca chama a Mistral de verdade."""

import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import select

from grammateus.modulos.financeiro.ferramentas import registrar_ferramentas
from grammateus.modulos.financeiro.modelos import Reclassificacao, Transacao
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.chat import (
    AVISO_PEDIDO_EXPIRADO,
    AVISO_SEM_RESPOSTA,
    MAX_HISTORICO,
    MAX_RODADAS,
    Chat,
    Turno,
)
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import RegistroFerramentas
from grammateus.nucleo.llm import RespostaLLM
from scripts.popular_demo import popular
from tests.llm_falso import LLMFalso, chamada, texto

HOJE = date(2026, 12, 13)


@pytest.fixture
def contexto():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as sessao:
        popular(sessao, HOJE)
        sessao.commit()
        config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
        yield Contexto(sessao=sessao, hoje=HOJE, config=config)


@pytest.fixture
def registro() -> RegistroFerramentas:
    r = RegistroFerramentas()
    registrar_ferramentas(r)
    return r


def _chat(llm, registro, **kw) -> Chat:
    return Chat(llm, registro, **kw)


def _total_do_mes(contexto, registro) -> dict:
    return registro.executar("total_do_mes", {"mes": "2026-12"}, contexto)


# ---------- caminho feliz ----------


def test_pergunta_usa_ferramenta_e_repete_o_valor(contexto, registro):
    gastos = _total_do_mes(contexto, registro)["gastos"]["texto"]
    llm = LLMFalso([chamada("total_do_mes", '{"mes": "2026-12"}'), texto(f"Você gastou {gastos} em dezembro.")])
    resposta = _chat(llm, registro).responder("Quanto gastei em dezembro?", [], contexto)
    assert resposta.texto == f"Você gastou {gastos} em dezembro." and resposta.pendente is None
    # a segunda rodada levou a resposta da ferramenta ao LLM
    ultima = llm.recebidas[1][-1]
    assert ultima["role"] == "tool" and gastos in ultima["content"]


def test_prompt_traz_a_data_de_hoje_do_sistema(contexto, registro):
    llm = LLMFalso([texto("Qual mês?")])
    _chat(llm, registro).responder("quanto gastei?", [], contexto)
    sistema = llm.recebidas[0][0]
    assert sistema["role"] == "system" and "2026-12-13" in sistema["content"]


def test_ia_nao_consegue_mandar_hoje_nas_ferramentas(contexto, registro):
    llm = LLMFalso([chamada("quanto_posso_gastar", '{"hoje": "2020-01-01"}'), texto("Não deu.")])
    _chat(llm, registro).responder("quanto posso gastar?", [], contexto)
    retorno = json.loads(llm.recebidas[1][-1]["content"])
    assert "erro" in retorno and "2020" not in retorno["erro"]


def test_erro_de_negocio_volta_para_a_ia_explicar(contexto, registro):
    llm = LLMFalso([chamada("total_do_mes", '{"mes": "dezembro"}'), texto("Preciso do mês no formato AAAA-MM.")])
    resposta = _chat(llm, registro).responder("total?", [], contexto)
    assert "AAAA-MM" in resposta.texto
    assert "erro" in json.loads(llm.recebidas[1][-1]["content"])


def test_ferramenta_inexistente_volta_como_erro(contexto, registro):
    llm = LLMFalso([chamada("apagar_tudo"), texto("Não existe essa ferramenta.")])
    _chat(llm, registro).responder("apague", [], contexto)
    assert "erro" in json.loads(llm.recebidas[1][-1]["content"])


def test_ferramenta_que_quebra_nao_vaza_detalhe_nem_derruba(contexto, registro):
    from pydantic import BaseModel, ConfigDict

    from grammateus.nucleo.ferramentas import Ferramenta

    class Nada(BaseModel):
        model_config = ConfigDict(extra="forbid")

    def quebra(ctx, args):
        raise RuntimeError("segredo-no-erro")

    registro.registrar(Ferramenta(nome="quebra", descricao="d", argumentos=Nada, funcao=quebra))
    llm = LLMFalso([chamada("quebra"), texto("Falhou.")])
    _chat(llm, registro).responder("teste", [], contexto)
    assert "segredo" not in llm.recebidas[1][-1]["content"]


# ---------- travas ----------


def test_valor_inventado_e_recusado_e_a_ia_tenta_de_novo(contexto, registro):
    gastos = _total_do_mes(contexto, registro)["gastos"]["texto"]
    llm = LLMFalso(
        [
            texto("Você gastou R$ 1,23 em dezembro."),  # inventado, sem ferramenta
            chamada("total_do_mes", '{"mes": "2026-12"}'),
            texto(f"Você gastou {gastos}."),
        ]
    )
    resposta = _chat(llm, registro).responder("quanto gastei?", [], contexto)
    assert resposta.texto == f"Você gastou {gastos}."
    assert "recusada" in llm.recebidas[1][-1]["content"]


def test_valor_que_nao_veio_da_ferramenta_e_recusado_mesmo_com_consulta(contexto, registro):
    llm = LLMFalso(
        [chamada("total_do_mes", '{"mes": "2026-12"}')] + [texto("Foram R$ 999.999,99.")] * 3
    )
    resposta = _chat(llm, registro).responder("quanto gastei?", [], contexto)
    assert resposta.texto == AVISO_SEM_RESPOSTA


def test_fingir_que_consultou_e_recusado(contexto, registro):
    llm = LLMFalso([texto("Consultei seus dados e está tudo bem."), texto("Qual mês você quer ver?")])
    resposta = _chat(llm, registro).responder("tudo bem com meus gastos?", [], contexto)
    assert resposta.texto == "Qual mês você quer ver?"


def test_dizer_que_gravou_e_recusado(contexto, registro):
    llm = LLMFalso([texto("Pronto, reclassifiquei."), texto("Preciso da sua confirmação.")])
    resposta = _chat(llm, registro).responder("mude a categoria", [], contexto)
    assert resposta.texto == "Preciso da sua confirmação."


def test_resposta_vazia_e_recusada(contexto, registro):
    llm = LLMFalso([RespostaLLM(), texto("Pode repetir a pergunta?")])
    assert _chat(llm, registro).responder("oi", [], contexto).texto == "Pode repetir a pergunta?"


def test_desiste_depois_de_muitas_recusas(contexto, registro):
    llm = LLMFalso([texto("Consultei tudo.")] * 5)
    resposta = _chat(llm, registro).responder("oi", [], contexto)
    assert resposta.texto == AVISO_SEM_RESPOSTA and len(llm.recebidas) == 3


def test_limite_de_rodadas_com_ferramentas(contexto, registro):
    llm = LLMFalso([chamada("gastos_fixos")] * (MAX_RODADAS + 3))
    resposta = _chat(llm, registro).responder("fixos?", [], contexto)
    assert resposta.texto == AVISO_SEM_RESPOSTA and len(llm.recebidas) == MAX_RODADAS


# ---------- histórico e anonimização ----------


def test_historico_limitado_e_so_com_texto(contexto, registro):
    historico = [Turno("usuario" if i % 2 == 0 else "assistente", f"mensagem {i}") for i in range(30)]
    llm = LLMFalso([texto("Qual mês?")])
    _chat(llm, registro).responder("e agora?", historico, contexto)
    enviadas = llm.recebidas[0]
    assert len(enviadas) == 1 + MAX_HISTORICO + 1  # prompt + histórico + pergunta
    assert enviadas[1]["content"] == "mensagem 20"
    assert all(m["role"] in {"system", "user", "assistant"} for m in enviadas)


def test_resultados_das_ferramentas_nao_ficam_no_historico(contexto, registro):
    gastos = _total_do_mes(contexto, registro)["gastos"]["texto"]
    llm = LLMFalso([chamada("total_do_mes", '{"mes": "2026-12"}'), texto(f"Foram {gastos}."), texto("Qual mês?")])
    chat = _chat(llm, registro)
    r1 = chat.responder("quanto gastei?", [], contexto)
    chat.responder("e no outro?", [Turno("usuario", "quanto gastei?"), Turno("assistente", r1.texto)], contexto)
    assert not any(m["role"] == "tool" or "tool_calls" in m for m in llm.recebidas[2])


def test_pergunta_e_historico_sao_anonimizados_antes_de_sair(contexto, registro):
    anon = Anonimizador({"CPF_EDUARDO": "111.444.777-35"})
    llm = LLMFalso([texto("Qual mês?")])
    _chat(llm, registro, anonimizador=anon).responder(
        "meu cpf é 111.444.777-35", [Turno("usuario", "cpf 11144477735")], contexto
    )
    enviado = json.dumps(llm.recebidas[0], ensure_ascii=False)
    assert "11144477735" not in enviado and "111.444.777" not in enviado and "[CPF EDUARDO]" in enviado


def test_texto_muito_longo_e_cortado(contexto, registro):
    llm = LLMFalso([texto("Qual mês?")])
    _chat(llm, registro).responder("a" * 50000, [], contexto)
    assert len(llm.recebidas[0][-1]["content"]) <= 2000


# ---------- ações que gravam ----------


def _nome_existente(contexto) -> str:
    return contexto.sessao.scalars(select(Transacao.contraparte).where(Transacao.contraparte.is_not(None))).first()


def _pedido(contexto, registro, relogio=None):
    nome = _nome_existente(contexto)
    args = json.dumps({"nome": nome, "categoria": "lazer e jogos"})
    llm = LLMFalso([chamada("reclassificar_categoria", args)])
    kw = {"relogio": relogio} if relogio else {}
    chat = _chat(llm, registro, **kw)
    return chat, chat.responder(f"mude {nome} para lazer", [], contexto), nome


def test_ia_nao_grava_ela_pede_confirmacao(contexto, registro):
    chat, resposta, nome = _pedido(contexto, registro)
    assert resposta.pendente is not None and "reclassificar_categoria" in resposta.texto
    assert contexto.sessao.scalar(select(Reclassificacao)) is None  # nada gravado ainda


def test_confirmar_grava_e_da_commit(contexto, registro):
    chat, resposta, nome = _pedido(contexto, registro)
    final = chat.confirmar(resposta.pendente.token, contexto)
    assert final.texto.startswith("Pronto") and contexto.sessao.scalar(select(Reclassificacao)) is not None


def test_pedido_so_vale_uma_vez(contexto, registro):
    chat, resposta, _ = _pedido(contexto, registro)
    chat.confirmar(resposta.pendente.token, contexto)
    assert chat.confirmar(resposta.pendente.token, contexto).texto == AVISO_PEDIDO_EXPIRADO


def test_token_desconhecido_nao_executa(contexto, registro):
    chat, _, _ = _pedido(contexto, registro)
    assert chat.confirmar("inventado", contexto).texto == AVISO_PEDIDO_EXPIRADO
    assert contexto.sessao.scalar(select(Reclassificacao)) is None


def test_pedido_vence_com_o_tempo(contexto, registro):
    agora = [0.0]
    chat, resposta, _ = _pedido(contexto, registro, relogio=lambda: agora[0])
    agora[0] = 601.0
    assert chat.confirmar(resposta.pendente.token, contexto).texto == AVISO_PEDIDO_EXPIRADO
    assert contexto.sessao.scalar(select(Reclassificacao)) is None


def test_cancelar_descarta_o_pedido(contexto, registro):
    chat, resposta, _ = _pedido(contexto, registro)
    assert "não executei" in chat.cancelar(resposta.pendente.token).texto
    assert chat.confirmar(resposta.pendente.token, contexto).texto == AVISO_PEDIDO_EXPIRADO


def test_confirmar_com_erro_de_negocio_nao_grava(contexto, registro):
    chat, resposta, _ = _pedido(contexto, registro)
    # o nome some do banco entre o pedido e a confirmação
    contexto.sessao.query(Transacao).delete()
    final = chat.confirmar(resposta.pendente.token, contexto)
    assert final.texto.startswith("Não executei")


def test_fila_de_pedidos_e_limitada(contexto, registro):
    chat, primeira, nome = _pedido(contexto, registro)
    for _ in range(6):
        args = json.dumps({"nome": nome, "categoria": "lazer e jogos"})
        chat._llm = LLMFalso([chamada("reclassificar_categoria", args)])
        chat.responder("de novo", [], contexto)
    assert chat.confirmar(primeira.pendente.token, contexto).texto == AVISO_PEDIDO_EXPIRADO
