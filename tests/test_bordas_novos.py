"""Limites exatos e detalhes dos módulos novos (reforço dos testes de mutação)."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from grammateus.canais import telegram
from grammateus.modulos.contratos import ferramentas as ferr
from grammateus.modulos.contratos.servicos import busca, fichas
from grammateus.modulos.contratos.servicos.ingestao import ApelidoInvalido, FichaInvalida, extrair_ficha, importar_contrato
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import ArgumentosInvalidos, RegistroFerramentas
from tests.contrato_falso import FICHA, TEXTO, EmbeddingsFalso, resposta_ficha
from tests.llm_falso import LLMFalso, texto

HOJE = date(2026, 7, 10)
ANON = {"CPF_EDUARDO": "111.444.777-35"}


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        yield s


def _importar(sessao, embedder, texto_contrato=TEXTO, tipo="plano"):
    return importar_contrato(
        sessao, Anonimizador(ANON), LLMFalso([resposta_ficha()]), embedder, texto_contrato.encode(), ".md", "plano_saude", tipo, HOJE
    )


# ---------- ficha pela IA ----------


def test_texto_sem_chave_de_abertura_diz_que_nao_veio_json():
    with pytest.raises(FichaInvalida, match="não devolveu um JSON"):
        extrair_ficha(LLMFalso([texto("só uma chave de fechamento } aqui")]), "t")


def test_json_seguido_de_ponto_final_ainda_e_lido():
    corpo = json.dumps(FICHA)
    assert extrair_ficha(LLMFalso([texto(f"Aqui está: {corpo}.")]), "t").vigencia_meses == 12


def test_esquema_vai_para_a_ia_com_acentos_sem_escape():
    llm = LLMFalso([resposta_ficha()])
    extrair_ficha(llm, "t")
    sistema = llm.recebidas[0][0]["content"]
    assert "vigência" in sistema and "\\u00" not in sistema


def test_tipo_com_40_caracteres_passa_e_com_41_nao(sessao):
    assert _importar(sessao, None, tipo="t" * 40).apelido == "plano_saude"
    with pytest.raises(ApelidoInvalido):
        importar_contrato(sessao, Anonimizador(ANON), LLMFalso([]), None, b"x" * 100, ".txt", "outro", "t" * 41, HOJE)


# ---------- busca ----------

MUITAS = "\n\n".join(f"Cláusula {i} - Assunto {i}\nTexto da cláusula número {i} com palavras diferentes{i}." for i in range(1, 11))


def test_busca_devolve_no_maximo_6_e_no_minimo_1(sessao):
    emb = EmbeddingsFalso()
    assert _importar(sessao, emb, MUITAS).trechos == 10
    assert len(busca.buscar(sessao, emb, "plano_saude", "cláusula", limite=100)) == 6
    assert len(busca.buscar(sessao, emb, "plano_saude", "cláusula", limite=0)) == 1
    assert len(busca.buscar(sessao, emb, "plano_saude", "cláusula", limite=-5)) == 1
    assert len(busca.buscar(sessao, emb, "plano_saude", "cláusula", limite=6)) == 6
    assert len(busca.buscar(sessao, emb, "plano_saude", "cláusula", limite=2)) == 2


# ---------- ferramentas: limites dos argumentos ----------


@pytest.fixture
def registro():
    r = RegistroFerramentas()
    ferr.registrar_ferramentas(r)
    return r


def _ctx(sessao, emb=None):
    return Contexto(sessao=sessao, hoje=HOJE, config=Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente")), embeddings=emb)


def _valido(registro, nome, args, ctx):
    """Passa na validação (pode falhar depois por regra de negócio; isso é outro erro)."""
    try:
        registro.executar(nome, args, ctx)
    except ArgumentosInvalidos:
        return False
    except Exception:  # noqa: BLE001 - regra de negócio (contrato inexistente etc.) quer dizer que validou
        return True
    return True


@pytest.mark.parametrize(("tamanho", "ok"), [(1, False), (2, True), (40, True), (41, False)])
def test_limite_do_apelido(sessao, registro, tamanho, ok):
    assert _valido(registro, "custo_cancelamento", {"contrato": "a" * tamanho}, _ctx(sessao)) is ok


@pytest.mark.parametrize(("tamanho", "ok"), [(1, False), (2, True), (120, True), (121, False)])
def test_limite_do_procedimento(sessao, registro, tamanho, ok):
    args = {"contrato": "plano_saude", "procedimento": "p" * tamanho}
    assert _valido(registro, "carencia_cumprida", args, _ctx(sessao)) is ok


@pytest.mark.parametrize(("tamanho", "ok"), [(2, False), (3, True), (300, True), (301, False)])
def test_limite_da_pergunta(sessao, registro, tamanho, ok):
    args = {"contrato": "plano_saude", "pergunta": "q" * tamanho}
    assert _valido(registro, "buscar_no_contrato", args, _ctx(sessao)) is ok


@pytest.mark.parametrize(("limite", "ok"), [(0, False), (1, True), (6, True), (7, False)])
def test_limite_de_trechos_pedidos(sessao, registro, limite, ok):
    args = {"contrato": "plano_saude", "pergunta": "pergunta qualquer", "limite": limite}
    assert _valido(registro, "buscar_no_contrato", args, _ctx(sessao)) is ok


def test_padrao_de_3_trechos_na_ferramenta():
    assert ferr.ArgsBuscarNoContrato(contrato="ab", pergunta="abc").limite == 3


def test_semelhanca_vem_arredondada_em_3_casas(sessao, registro):
    emb = EmbeddingsFalso()
    _importar(sessao, emb, MUITAS)
    fichas.aprovar_ficha(sessao, "plano_saude")
    r = registro.executar("buscar_no_contrato", {"contrato": "plano_saude", "pergunta": "Texto da cláusula número 3 diferentes3"}, _ctx(sessao, emb))
    decimais = [len(str(t["semelhanca"]).split(".")[1]) for t in r["trechos"] if "." in str(t["semelhanca"])]
    assert decimais and max(decimais) <= 3 and any(d == 3 for d in decimais)


# ---------- telegram ----------


def test_resposta_do_telegram_cabe_em_800_caracteres():
    assert telegram.MAX_RESPOSTA == 800


def test_long_polling_pede_25_segundos_e_o_cliente_http_espera_35():
    pedidos = []

    def passo(req):
        pedidos.append(json.loads(req.content))
        return httpx.Response(200, json={"ok": True, "result": []})

    cliente = telegram.ClienteTelegram(SecretStr("1:f"), httpx.Client(transport=httpx.MockTransport(passo)))
    cliente.novidades(0)
    assert pedidos[0]["timeout"] == 25 and pedidos[0]["allowed_updates"] == ["message"]
    assert telegram.ClienteTelegram(SecretStr("1:f"))._http.timeout.read == 35
