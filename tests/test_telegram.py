"""Testes do atalho do Telegram. API do Telegram e LLM FALSOS; nunca usa a rede."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from grammateus.canais.telegram import (
    AJUDA,
    FERRAMENTAS_AGREGADAS,
    MAX_RESPOSTA,
    Atualizacao,
    BotTelegram,
    ClienteTelegram,
    ErroTelegram,
    registro_agregado,
)
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.llm import LLMIndisponivel
from scripts.popular_demo import popular
from tests.llm_falso import LLMFalso, chamada, texto

HOJE = date(2026, 12, 13)
DONO = 4242
TOKEN = "123456:token-falso"


class TelegramFalso:
    """Troca o ClienteTelegram: guarda o que foi enviado."""

    def __init__(self) -> None:
        self.enviadas: list[tuple[int, str]] = []

    def enviar(self, conversa: int, texto_: str) -> None:
        self.enviadas.append((conversa, texto_))


def _msg(id_: int, quem: int = DONO, conversa: int | None = None, tipo: str = "private", texto_: str | None = "oi") -> Atualizacao:
    mensagem = {"chat": {"id": conversa if conversa is not None else quem, "type": tipo}, "from": {"id": quem}}
    if texto_ is not None:
        mensagem["text"] = texto_
    return Atualizacao.model_validate({"update_id": id_, "message": mensagem})


@pytest.fixture
def fabrica():
    motor = criar_motor()
    criar_tabelas(motor)
    f = criar_fabrica_sessao(motor)
    with f() as s:
        popular(s, HOJE)
        s.commit()
    return f


def _bot(llm, fabrica, telegram=None):
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    telegram = telegram or TelegramFalso()
    anon = Anonimizador({"CPF_EDUARDO": "111.444.777-35"})
    return BotTelegram(telegram, llm, anon, DONO, fabrica, config, hoje=lambda: HOJE), telegram


# ---------- só o dono ----------


def test_responde_ao_dono(fabrica):
    bot, tg = _bot(LLMFalso([texto("Qual mês?")]), fabrica)
    assert bot.processar(_msg(1, texto_="quanto gastei?")) is True
    assert tg.enviadas == [(DONO, "Qual mês?")]


@pytest.mark.parametrize(
    "atualizacao",
    [
        _msg(1, quem=999),  # outra pessoa
        _msg(2, quem=DONO, conversa=-100, tipo="group"),  # o dono, mas num grupo
        _msg(3, quem=DONO, conversa=-100),  # id de conversa diferente
        _msg(4, quem=DONO, tipo="supergroup"),
        Atualizacao.model_validate({"update_id": 5}),  # sem mensagem
        Atualizacao.model_validate({"update_id": 6, "message": {"chat": {"id": DONO, "type": "private"}, "text": "oi"}}),  # sem remetente
    ],
)
def test_ignora_quem_nao_e_o_dono_em_silencio(fabrica, atualizacao):
    llm = LLMFalso([])
    bot, tg = _bot(llm, fabrica)
    assert bot.processar(atualizacao) is False
    assert tg.enviadas == [] and llm.recebidas == []


def test_mensagem_sem_texto_e_comando(fabrica):
    bot, tg = _bot(LLMFalso([]), fabrica)
    bot.processar(_msg(1, texto_=None))
    bot.processar(_msg(2, texto_="/start"))
    bot.processar(_msg(3, texto_="   "))
    assert [t for _, t in tg.enviadas] == ["Só entendo texto.", AJUDA, "Só entendo texto."]


# ---------- só agregados ----------


def test_registro_so_tem_ferramentas_agregadas():
    nomes = {d["function"]["name"] for d in registro_agregado().descricoes()}
    assert nomes == set(FERRAMENTAS_AGREGADAS)
    for proibida in ("maiores_gastos", "gastos_com", "com_quem_mais_gastei", "gastos_fixos", "reclassificar_categoria", "gastos_por_dia",
                     "assinaturas", "parcelas_do_cartao"):
        assert proibida not in nomes


def test_pedir_lista_pelo_telegram_nao_executa_a_ferramenta(fabrica):
    llm = LLMFalso([chamada("maiores_gastos", '{"inicio":"2026-12-01","fim":"2026-12-31"}'), texto("Isso só no painel.")])
    bot, tg = _bot(llm, fabrica)
    bot.processar(_msg(1, texto_="liste meus maiores gastos"))
    assert "erro" in json.loads(llm.recebidas[1][-1]["content"]) and tg.enviadas[0][1] == "Isso só no painel."


def test_prompt_avisa_que_o_canal_nao_e_criptografado(fabrica):
    llm = LLMFalso([texto("ok")])
    bot, _ = _bot(llm, fabrica)
    bot.processar(_msg(1))
    assert "Telegram" in llm.recebidas[0][0]["content"] and "criptografado" in llm.recebidas[0][0]["content"]


def test_pergunta_e_anonimizada(fabrica):
    llm = LLMFalso([texto("ok")])
    bot, _ = _bot(llm, fabrica)
    bot.processar(_msg(1, texto_="meu cpf 11144477735"))
    assert "11144477735" not in json.dumps(llm.recebidas[0])


def test_resposta_longa_e_cortada(fabrica):
    bot, tg = _bot(LLMFalso([texto("a" * 5000)]), fabrica)
    bot.processar(_msg(1))
    assert len(tg.enviadas[0][1]) == MAX_RESPOSTA


def test_erro_do_llm_vira_aviso_sem_detalhe(fabrica):
    class Quebra:
        def conversar(self, m, f):
            raise LLMIndisponivel("detalhe-interno")

    bot, tg = _bot(Quebra(), fabrica)
    bot.processar(_msg(1))
    assert "detalhe" not in tg.enviadas[0][1] and "Não consegui" in tg.enviadas[0][1]


def test_historico_vai_na_proxima_pergunta_e_e_limitado(fabrica):
    llm = LLMFalso([texto(f"r{i}") for i in range(6)])
    bot, _ = _bot(llm, fabrica)
    for i in range(6):
        bot.processar(_msg(i, texto_=f"p{i}"))
    ultima = llm.recebidas[-1]
    assert len(ultima) == 1 + 6 + 1  # prompt + últimas 6 mensagens + pergunta
    assert ultima[1]["content"] == "p2"  # só as 6 últimas mensagens ficam (p2 r2 p3 r3 p4 r4)


# ---------- laço ----------


def test_laco_avanca_o_deslocamento_e_espera_apos_erro(fabrica):
    chamadas = []

    class Rede:
        def novidades(self, deslocamento):
            chamadas.append(deslocamento)
            if len(chamadas) == 1:
                return [_msg(10), _msg(11, quem=999)]
            if len(chamadas) == 2:
                raise ErroTelegram("falha")
            return []

        def enviar(self, conversa, texto_):
            pass

    bot, _ = _bot(LLMFalso([texto("ok")]), fabrica, telegram=Rede())
    esperas = []
    restantes = iter([True, True, True, False])
    bot.rodar(lambda: next(restantes), esperas.append)
    assert chamadas == [0, 12, 12] and esperas == [5.0]


def test_mensagem_que_quebra_nao_derruba_o_laco(fabrica):
    class Rede:
        n = 0

        def novidades(self, deslocamento):
            self.n += 1
            return [_msg(1)] if self.n == 1 else []

        def enviar(self, conversa, texto_):
            raise RuntimeError("falha ao enviar")

    bot, _ = _bot(LLMFalso([texto("ok")]), fabrica, telegram=Rede())
    restantes = iter([True, True, False])
    bot.rodar(lambda: next(restantes), lambda s: None)


# ---------- cliente HTTP ----------


def _cliente(tratador):
    vistos = []

    def passo(req):
        vistos.append(req)
        return tratador(req)

    return ClienteTelegram(SecretStr(TOKEN), httpx.Client(transport=httpx.MockTransport(passo))), vistos


def test_novidades_le_e_ignora_formatos_estranhos():
    corpo = {"ok": True, "result": [
        {"update_id": 5, "message": {"chat": {"id": 1, "type": "private"}, "from": {"id": 1}, "text": "oi"}},
        {"update_id": 6, "edited_message": {"x": 1}},
        {"sem_update_id": 1},
        "lixo",
    ]}
    cliente, vistos = _cliente(lambda _: httpx.Response(200, json=corpo))
    itens = cliente.novidades(5)
    assert [i.update_id for i in itens] == [5, 6] and itens[0].message.text == "oi" and itens[0].message.from_.id == 1
    assert vistos[0].url.path == f"/bot{TOKEN}/getUpdates" and json.loads(vistos[0].content)["offset"] == 5


def test_enviar_manda_texto():
    cliente, vistos = _cliente(lambda _: httpx.Response(200, json={"ok": True, "result": {}}))
    cliente.enviar(7, "olá")
    assert json.loads(vistos[0].content) == {"chat_id": 7, "text": "olá"} and vistos[0].url.path.endswith("/sendMessage")


@pytest.mark.parametrize(
    "resposta",
    [httpx.Response(401, json={"ok": False}), httpx.Response(200, json={"ok": False}), httpx.Response(200, text="nao json"), httpx.Response(200, json=[1])],
)
def test_erros_do_telegram_nao_vazam_token(resposta):
    cliente, _ = _cliente(lambda _: resposta)
    with pytest.raises(ErroTelegram) as e:
        cliente.enviar(1, "x")
    assert "token" not in str(e.value) and TOKEN not in str(e.value)


def test_falha_de_rede_nao_vaza_token():
    def cai(_):
        raise httpx.ConnectError(f"https://api.telegram.org/bot{TOKEN}/x")

    cliente, _ = _cliente(cai)
    with pytest.raises(ErroTelegram) as e:
        cliente.enviar(1, "x")
    assert TOKEN not in str(e.value) and "ConnectError" in str(e.value)


def test_novidades_com_resultado_que_nao_e_lista():
    cliente, _ = _cliente(lambda _: httpx.Response(200, json={"ok": True, "result": {"a": 1}}))
    with pytest.raises(ErroTelegram):
        cliente.novidades(0)


def test_negrito_do_markdown_e_tirado_da_resposta(fabrica):
    bot, tg = _bot(LLMFalso([texto("Resumo: **tudo certo** e **ok**")]), fabrica)
    bot.processar(_msg(1, texto_="quanto gastei?"))
    assert tg.enviadas == [(DONO, "Resumo: tudo certo e ok")]
