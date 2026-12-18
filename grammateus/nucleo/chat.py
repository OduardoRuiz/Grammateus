"""O chat: junta a conversa, o LLM e as ferramentas. Não conhece nenhum módulo.

Regras que valem aqui, TODAS conferidas no código (não só no prompt):
- a IA nunca manda 'hoje', ids ou caminhos: 'hoje' vem do Contexto;
- valores em reais na resposta têm que ter vindo de uma ferramenta nesta mesma rodada;
- a IA não pode dizer que consultou ou gravou algo sem ter chamado a ferramenta;
- se uma ferramenta devolve "citar" (ex.: cláusulas do contrato), a resposta tem que citar uma delas;
- ferramenta que grava nunca roda pela IA: vira um pedido de confirmação ao dono;
- o histórico guarda só o texto das perguntas e respostas, nunca os resultados das
  ferramentas, e é limitado às últimas mensagens;
- a pergunta do dono passa pelo anonimizador antes de ir ao LLM.
Se a resposta da IA for recusada, ela é avisada do motivo e tenta de novo; se continuar
errando, o dono recebe um aviso em vez de uma resposta inventada.
"""

import json
import logging
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.nucleo.ferramentas import ConfirmacaoNecessaria, RegistroFerramentas
from grammateus.nucleo.llm import ClienteLLM, RespostaLLM

registro_de_log = logging.getLogger(__name__)

MAX_HISTORICO = 10  # últimas mensagens que seguem para o LLM
MAX_RODADAS = 6  # idas e vindas com ferramentas numa só pergunta
MAX_CORRECOES = 2  # vezes que a IA pode ser mandada refazer uma resposta recusada
MAX_TEXTO = 2000
VALIDADE_PEDIDO_SEGUNDOS = 600
MAX_PEDIDOS_PENDENTES = 5

AVISO_SEM_RESPOSTA = (
    "Não consegui responder com segurança. Tente reformular a pergunta, por exemplo dizendo o mês ou o nome."
)
AVISO_SEM_CITACAO = "a resposta não cita nenhuma das cláusulas devolvidas pela ferramenta"
AVISO_PEDIDO_EXPIRADO = "Esse pedido de confirmação não existe mais (venceu ou já foi usado). Peça de novo."

PROMPT_DO_SISTEMA = """Você é o Grammateus, um assistente privado sobre as finanças do dono. \
Responda em português do Brasil, de forma curta e clara.
Hoje é {hoje} (data do sistema; nunca use outra).
REGRAS:
- Para qualquer número, data ou nome do extrato, CHAME uma ferramenta. Nunca invente nem calcule \
você mesmo: repita só os valores (já escritos em reais) que as ferramentas devolveram.
- Se faltar informação (qual mês? qual nome?) ou a intenção for incerta, PERGUNTE em vez de adivinhar.
- Se uma ferramenta der erro, explique em uma frase, sem inventar o resultado.
- Ferramentas que gravam só criam um pedido de confirmação ao dono; nunca diga que algo foi \
alterado.
- Não dê recomendação de investimento. Seu papel é analisar gastos; lembre, quando fizer sentido, \
que é apoio e não aconselhamento financeiro.
- Sobre contratos, use as ferramentas de contrato e CITE a cláusula de onde veio a informação; \
cálculos só valem com a ficha revisada pelo dono (se a ferramenta disser que não foi revisada, avise). \
Nunca invente cláusula nem valor. Lembre que isso não substitui conferir o contrato."""

_PADRAO_VALOR = re.compile(r"-?R\$\s*\d[\d.]*,\d{2}")
_PADRAO_GRAVOU = re.compile(
    r"\b(reclassifiquei|alterei|troquei|mudei|gravei|salvei|atualizei|apaguei|exclu[ií]|registrei|agendei|cancelei)\b",
    re.IGNORECASE,
)
_PADRAO_CONSULTOU = re.compile(
    r"\b(consultei|verifiquei|conferi|calculei|busquei|pesquisei|analisei os dados)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Turno:
    """Uma mensagem do histórico: só o texto, nunca resultados de ferramentas."""

    papel: Literal["usuario", "assistente"]
    texto: str


@dataclass(frozen=True)
class AcaoPendente:
    """Uma ação que grava, esperando o OK do dono. O 'token' é gerado aqui (a IA nunca o vê)."""

    token: str
    nome: str
    resumo: str


@dataclass(frozen=True)
class RespostaChat:
    """O que o chat devolve ao dono: o texto e, se houver, uma ação pedindo confirmação."""

    texto: str
    pendente: AcaoPendente | None = None


@dataclass
class _Pedido:
    nome: str
    argumentos: dict[str, Any]
    criado_em: float


def _sem_espacos(texto: str) -> str:
    return re.sub(r"\s+", "", texto)


def _resumo(nome: str, argumentos: BaseModel) -> str:
    campos = "; ".join(f"{k}: {v}" for k, v in argumentos.model_dump().items())
    return f"{nome} ({campos})" if campos else nome


def motivo_da_recusa(
    texto: str, resultados: list[str], chamou_ferramenta: bool, citacoes: list[str] | None = None
) -> str | None:
    """Diz por que a resposta da IA não pode seguir, ou None se está ok."""
    conhecidos = _sem_espacos(" ".join(resultados))
    for valor in _PADRAO_VALOR.findall(texto):
        if _sem_espacos(valor) not in conhecidos:
            return "a resposta tem um valor em reais que nenhuma ferramenta devolveu nesta pergunta"
    if _PADRAO_GRAVOU.search(texto):
        return "você disse que alterou algo, mas ferramentas que gravam só criam um pedido de confirmação"
    if not chamou_ferramenta and _PADRAO_CONSULTOU.search(texto):
        return "você disse que consultou os dados, mas não chamou nenhuma ferramenta"
    if citacoes and not any(c.lower() in texto.lower() for c in citacoes):
        return AVISO_SEM_CITACAO
    return None


class Chat:
    """Conversa com o LLM usando as ferramentas do registro."""

    def __init__(
        self,
        llm: ClienteLLM,
        registro: RegistroFerramentas,
        anonimizador: Anonimizador | None = None,
        relogio: Callable[[], float] = time.monotonic,
        aviso_do_canal: str = "",
    ) -> None:
        self._aviso_do_canal = aviso_do_canal
        self._llm = llm
        self._registro = registro
        self._anonimizador = anonimizador
        self._relogio = relogio
        self._pedidos: dict[str, _Pedido] = {}

    # ---------- perguntas ----------

    def responder(self, pergunta: str, historico: list[Turno], contexto: Contexto) -> RespostaChat:
        """Responde a uma pergunta. Erros do LLM e do anonimizador sobem para quem chamou."""
        mensagens = self._mensagens_iniciais(pergunta, historico, contexto)
        resultados: list[str] = []
        citacoes: list[str] = []
        chamou = False
        correcoes = 0
        for _ in range(MAX_RODADAS):
            resposta = self._llm.conversar(mensagens, self._registro.descricoes())
            if resposta.chamadas:
                chamou = True
                pendente = self._rodar_chamadas(resposta, mensagens, resultados, citacoes, contexto)
                if pendente is not None:
                    return RespostaChat(f"Posso fazer isto: {pendente.resumo.rstrip('.')}. Você confirma?", pendente)
                continue
            motivo = self._conferir(resposta, resultados, chamou, citacoes)
            if motivo is None:
                return RespostaChat(resposta.texto or "")
            correcoes += 1
            if correcoes > MAX_CORRECOES:
                break
            mensagens.append({"role": "assistant", "content": resposta.texto or "(vazio)"})
            mensagens.append(
                {"role": "user", "content": f"[sistema] Resposta recusada: {motivo}. Refaça usando as ferramentas."}
            )
        return RespostaChat(AVISO_SEM_RESPOSTA)

    def _mensagens_iniciais(self, pergunta: str, historico: list[Turno], contexto: Contexto) -> list[dict[str, Any]]:
        """Prompt, últimas mensagens (só texto, já anonimizadas) e a pergunta."""
        mensagens: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": PROMPT_DO_SISTEMA.format(hoje=contexto.hoje.isoformat())
                + (f"\n{self._aviso_do_canal}" if self._aviso_do_canal else ""),
            }
        ]
        for turno in historico[-MAX_HISTORICO:]:
            papel = "user" if turno.papel == "usuario" else "assistant"
            mensagens.append({"role": papel, "content": self._limpar(turno.texto)})
        mensagens.append({"role": "user", "content": self._limpar(pergunta)})
        return mensagens

    def _limpar(self, texto: str) -> str:
        """Anonimiza (falhando fechado) e corta o tamanho."""
        texto = texto[:MAX_TEXTO]
        return self._anonimizador.anonimizar(texto) if self._anonimizador else texto

    @staticmethod
    def _conferir(resposta: RespostaLLM, resultados: list[str], chamou: bool, citacoes: list[str]) -> str | None:
        if not resposta.texto:
            return "a resposta veio vazia ou em formato inválido"
        return motivo_da_recusa(resposta.texto, resultados, chamou, citacoes)

    def _rodar_chamadas(
        self,
        resposta: RespostaLLM,
        mensagens: list[dict[str, Any]],
        resultados: list[str],
        citacoes: list[str],
        contexto: Contexto,
    ) -> AcaoPendente | None:
        """Roda as ferramentas pedidas. Se alguma grava, devolve o pedido de confirmação."""
        mensagens.append(
            {
                "role": "assistant",
                "content": resposta.texto or "",
                "tool_calls": [
                    {"id": c.id, "type": "function", "function": {"name": c.nome, "arguments": c.argumentos}}
                    for c in resposta.chamadas
                ],
            }
        )
        pendente: AcaoPendente | None = None
        for chamada in resposta.chamadas:
            try:
                resultado: dict[str, Any] = self._registro.executar(chamada.nome, chamada.argumentos, contexto)
                conteudo = json.dumps(resultado, ensure_ascii=False)
                resultados.append(conteudo)
                citacoes.extend(str(c) for c in resultado.get("citar", []) if c)
            except ConfirmacaoNecessaria as pedido:
                pendente = pendente or self._guardar_pedido(pedido)
                conteudo = json.dumps({"erro": "Ainda NÃO foi executado: aguarda a confirmação do dono."})
            except ErroDeNegocio as erro:
                conteudo = json.dumps({"erro": str(erro)}, ensure_ascii=False)
            except Exception as erro:  # noqa: BLE001 - ferramenta quebrou: avisa a IA sem detalhes
                registro_de_log.warning("ferramenta %s falhou (%s)", chamada.nome, type(erro).__name__)
                conteudo = json.dumps({"erro": "A ferramenta falhou. Tente de outro jeito ou avise o dono."})
            mensagens.append({"role": "tool", "tool_call_id": chamada.id, "name": chamada.nome, "content": conteudo})
        return pendente

    # ---------- ações que gravam ----------

    def _guardar_pedido(self, pedido: ConfirmacaoNecessaria) -> AcaoPendente:
        agora = self._relogio()
        self._pedidos = {t: p for t, p in self._pedidos.items() if agora - p.criado_em < VALIDADE_PEDIDO_SEGUNDOS}
        while len(self._pedidos) >= MAX_PEDIDOS_PENDENTES:
            self._pedidos.pop(next(iter(self._pedidos)))  # descarta o mais antigo
        token = secrets.token_urlsafe(16)
        self._pedidos[token] = _Pedido(pedido.nome, pedido.argumentos.model_dump(), agora)
        return AcaoPendente(token, pedido.nome, pedido.resumo or _resumo(pedido.nome, pedido.argumentos))

    def _retirar_pedido(self, token: str) -> _Pedido | None:
        """Tira o pedido da fila (uso único). Pedido vencido conta como inexistente."""
        pedido = self._pedidos.pop(token, None)
        if pedido is None or self._relogio() - pedido.criado_em >= VALIDADE_PEDIDO_SEGUNDOS:
            return None
        return pedido

    def confirmar(self, token: str, contexto: Contexto) -> RespostaChat:
        """O DONO confirmou: roda a ação que grava e dá o commit. O texto é do código, não da IA."""
        pedido = self._retirar_pedido(token)
        if pedido is None:
            return RespostaChat(AVISO_PEDIDO_EXPIRADO)
        try:
            resultado = self._registro.executar(pedido.nome, pedido.argumentos, contexto, confirmado=True)
            contexto.sessao.commit()
        except ErroDeNegocio as erro:
            contexto.sessao.rollback()
            return RespostaChat(f"Não executei: {erro}")
        except Exception:
            contexto.sessao.rollback()
            raise
        mensagem = resultado.get("mensagem")  # a ferramenta pode dizer o que fez, em palavras claras
        return RespostaChat(mensagem if isinstance(mensagem, str) and mensagem else f"Pronto, executei: {pedido.nome}.")

    def cancelar(self, token: str) -> RespostaChat:
        """O dono desistiu: o pedido some e nada é executado."""
        self._pedidos.pop(token, None)
        return RespostaChat("Tudo bem, não executei nada.")
