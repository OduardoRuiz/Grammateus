"""Importa um contrato: texto -> anonimiza -> trechos -> ficha (pela IA) -> embeddings -> banco.

Falha fechada: se algo der errado, nada é gravado (quem chama não dá o commit). O original
nunca é guardado nem apagado aqui. Só o texto ANONIMIZADO vai para a IA e para o banco.
A ficha extraída pela IA nasce NÃO revisada: o dono confere à mão antes de qualquer cálculo.
"""

import hashlib
import json
import re
from array import array
from dataclasses import dataclass
from datetime import date

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from grammateus.modulos.contratos.esquemas import Ficha, ResultadoImportacaoContrato
from grammateus.modulos.contratos.modelos import Contrato, Trecho
from grammateus.modulos.contratos.servicos.leitura import ler_contrato
from grammateus.modulos.contratos.servicos.trechos import TrechoNovo, dividir
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.embeddings import ClienteEmbeddings
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.nucleo.llm import ClienteLLM

PADRAO_APELIDO = re.compile(r"^[a-z0-9_]{2,40}$")
MAX_TEXTO_PARA_FICHA = 60_000
PROMPT_FICHA = """Você extrai a FICHA de um contrato (texto já anonimizado). Responda SÓ com um objeto JSON, \
sem comentários, que siga este esquema:
{esquema}
Regras: valores em centavos inteiros; datas AAAA-MM-DD; use null quando o contrato não disser; \
NUNCA invente. Carência em dias (30 dias = 30; 6 meses = 180). Se não souber um campo, use null \
(ou a lista vazia)."""


class ApelidoInvalido(ErroDeNegocio):
    """O apelido deve ter 2 a 40 letras minúsculas, números ou _."""


class ContratoJaImportado(ErroDeNegocio):
    """Este mesmo arquivo já foi importado (mesmo sha256) ou o apelido já existe."""


class FichaInvalida(ErroDeNegocio):
    """A IA não devolveu uma ficha utilizável."""


def empacotar_vetor(vetor: list[float]) -> bytes:
    """Guarda um vetor como floats de 32 bits (compacto, cabe no SQLite)."""
    return array("f", vetor).tobytes()


def desempacotar_vetor(dados: bytes) -> list[float]:
    """Operação inversa de empacotar_vetor."""
    vetor = array("f")
    vetor.frombytes(dados)
    return list(vetor)


def _json_da_resposta(texto: str) -> dict:
    inicio, fim = texto.find("{"), texto.rfind("}")
    if inicio < 0 or fim <= inicio:
        raise FichaInvalida("A IA não devolveu um JSON.")
    try:
        dados = json.loads(texto[inicio : fim + 1])
    except json.JSONDecodeError:
        raise FichaInvalida("A IA devolveu um JSON quebrado.") from None
    if not isinstance(dados, dict):
        raise FichaInvalida("A IA não devolveu um objeto JSON.")
    return dados


def extrair_ficha(llm: ClienteLLM, texto_anonimizado: str) -> Ficha:
    """Pede a ficha à IA e valida com Pydantic (extra=forbid). Erros só citam os campos, não os valores."""
    esquema = json.dumps(Ficha.model_json_schema(), ensure_ascii=False)
    resposta = llm.conversar(
        [
            {"role": "system", "content": PROMPT_FICHA.format(esquema=esquema)},
            {"role": "user", "content": texto_anonimizado[:MAX_TEXTO_PARA_FICHA]},
        ],
        [],
    )
    if not resposta.texto:
        raise FichaInvalida("A IA não devolveu a ficha.")
    try:
        return Ficha.model_validate(_json_da_resposta(resposta.texto))
    except ValidationError as erro:
        campos = sorted({".".join(str(p) for p in e["loc"]) or "(objeto)" for e in erro.errors()})
        raise FichaInvalida("A ficha da IA tem campos inválidos: " + ", ".join(campos) + ".") from None


@dataclass
class PreparoContrato:
    """Contrato lido e ANONIMIZADO, pronto para a ficha e o banco. Não guarda o original, só o hash."""

    apelido: str
    tipo: str
    sha: str
    texto: str
    trechos: list[TrechoNovo]


def preparar_contrato(
    sessao: Session, anonimizador: Anonimizador, conteudo: bytes, extensao: str, apelido: str, tipo: str
) -> PreparoContrato:
    """Valida, lê e anonimiza (nada vai para a IA nem para o banco). Falha antes de tudo se algo estiver errado."""
    if not PADRAO_APELIDO.match(apelido):
        raise ApelidoInvalido("O apelido deve ter 2 a 40 letras minúsculas, números ou _.")
    if not tipo.strip() or len(tipo) > 40:
        raise ApelidoInvalido("Informe o tipo do contrato (até 40 caracteres).")
    hash_original = hashlib.sha256(conteudo).hexdigest()
    if sessao.scalar(select(Contrato.id).where((Contrato.sha256 == hash_original) | (Contrato.apelido == apelido))):
        raise ContratoJaImportado("Este arquivo já foi importado, ou o apelido já está em uso.")
    texto = anonimizador.anonimizar(ler_contrato(conteudo, extensao))
    trechos = dividir(texto)
    if not trechos:
        raise FichaInvalida("Não sobrou texto para guardar.")
    return PreparoContrato(apelido, tipo.strip(), hash_original, texto, trechos)


def gravar_contrato(
    sessao: Session, preparo: PreparoContrato, llm: ClienteLLM, embedder: ClienteEmbeddings | None, hoje: date
) -> ResultadoImportacaoContrato:
    """Pede a ficha e os embeddings (só o texto anonimizado sai) e grava. Não dá commit."""
    ficha = extrair_ficha(llm, preparo.texto)
    vetores = embedder.vetores([t.texto for t in preparo.trechos]) if embedder else None
    if vetores is not None and len(vetores) != len(preparo.trechos):
        raise FichaInvalida("Os embeddings vieram em quantidade errada.")
    contrato = Contrato(
        apelido=preparo.apelido, tipo=preparo.tipo, sha256=preparo.sha, importado_em=hoje,
        ficha_json=ficha.model_dump_json(), ficha_revisada=False,
    )  # fmt: skip
    sessao.add(contrato)
    sessao.flush()
    for ordem, trecho in enumerate(preparo.trechos):
        vetor = empacotar_vetor(vetores[ordem]) if vetores else None
        sessao.add(Trecho(contrato_id=contrato.id, ordem=ordem, clausula=trecho.clausula, texto=trecho.texto, embedding=vetor))
    return ResultadoImportacaoContrato(apelido=preparo.apelido, trechos=len(preparo.trechos), com_embeddings=vetores is not None)


def importar_contrato(
    sessao: Session,
    anonimizador: Anonimizador,
    llm: ClienteLLM,
    embedder: ClienteEmbeddings | None,
    conteudo: bytes,
    extensao: str,
    apelido: str,
    tipo: str,
    hoje: date,
) -> ResultadoImportacaoContrato:
    """Importa o contrato. Não dá commit: quem chama decide (e desfaz tudo se algo falhar)."""
    preparo = preparar_contrato(sessao, anonimizador, conteudo, extensao, apelido, tipo)
    return gravar_contrato(sessao, preparo, llm, embedder, hoje)
