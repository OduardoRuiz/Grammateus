"""Rotas de envio de arquivos pelo painel, em DUAS FASES: prévia e, só depois do clique, gravar.

- O original NUNCA vai para o disco: chega no corpo do pedido (`application/octet-stream`), é lido
  em memória (com limite), anonimizado (falha fechada) e descartado. O nome do arquivo nem chega ao
  servidor. O tipo é reconhecido pelo CONTEÚDO.
- Entre as fases o servidor guarda só o resultado JÁ ANONIMIZADO e o sha256, com token de uso único,
  validade curta e limite de itens. Apelido e tipo do contrato vêm de cabeçalhos validados.
- Erros e respostas trazem só contagens e mensagens fixas, nunca trechos do arquivo.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session, sessionmaker

from grammateus.modulos.contratos.servicos import ingestao, leitura
from grammateus.modulos.contratos.servicos.ingestao import PreparoContrato
from grammateus.modulos.financeiro.servicos import importacao
from grammateus.modulos.financeiro.servicos.importacao import (
    ArquivoJaImportado,
    ConflitoNaImportacao,
    ContaNaoRegistrada,
    PreparoExtrato,
    RotuloDeOutroTipo,
)
from grammateus.modulos.financeiro.servicos.importacao_cartao import CartaoNaoRegistrado, SubtotalNaoBate, preparar_fatura
from grammateus.modulos.financeiro.servicos.leitor_ofx import OfxInvalido
from grammateus.modulos.financeiro.servicos.leitor_xlsx import XlsxInvalido
from grammateus.nucleo.anonimizador import AnonimizacaoErro, Anonimizador
from grammateus.nucleo.embeddings import ClienteEmbeddings
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.nucleo.llm import ClienteLLM
from grammateus.nucleo.pendencias import Pendencias
from grammateus.nucleo.tipo_de_arquivo import detectar_tipo
from grammateus.painel.erros import AnonimizacaoIndisponivel, TextoBloqueado

LIMITE_BYTES = 20 * 1024 * 1024  # o mesmo teto dos importadores
CAMINHO_DA_PREVIA = "/api/upload/previa"
ERROS_DOS_ARQUIVOS = (
    OfxInvalido, XlsxInvalido, ContaNaoRegistrada, CartaoNaoRegistrado, SubtotalNaoBate,
    ArquivoJaImportado, RotuloDeOutroTipo, ConflitoNaImportacao,
)  # fmt: skip


class ArquivoGrande(ErroDeNegocio):
    """O arquivo passou do limite de tamanho."""

    status_http = 413


class ArquivoVazio(ErroDeNegocio):
    """O pedido veio sem arquivo."""


class TipoNaoReconhecido(ErroDeNegocio):
    """O conteúdo não parece nenhum dos tipos aceitos."""


class EnvioRecusado(ErroDeNegocio):
    """Um importador recusou o arquivo (a mensagem original não traz valores)."""


class IaNaoConfigurada(ErroDeNegocio):
    """Contrato precisa da IA (ficha e embeddings) e ela não está configurada."""

    status_http = 503


class ConfirmacaoDoEnvio(BaseModel):
    """Confirma (ou cancela) uma prévia. Sem `confirmado: true` não grava."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    token: str = Field(min_length=10, max_length=64)
    confirmado: Literal[True]


@dataclass
class Envio:
    """O que fica esperando o clique: só dados já anonimizados."""

    tipo: Literal["extrato", "contrato"]
    extrato: PreparoExtrato | None = None
    contrato: PreparoContrato | None = None


def _cabecalho(requisicao: Request, nome: str) -> str:
    """Valor de um cabeçalho vindo URL-codificado (cabeçalho só aceita ASCII)."""
    return unquote(requisicao.headers.get(nome, "")).strip()


async def _ler_corpo(requisicao: Request) -> bytes:
    """Lê o corpo com limite: recusa pelo Content-Length e confere de novo enquanto lê."""
    declarado = requisicao.headers.get("content-length", "")
    if declarado.isdigit() and int(declarado) > LIMITE_BYTES:
        raise ArquivoGrande("O arquivo passa de 20 MiB.")
    partes: list[bytes] = []
    total = 0
    async for parte in requisicao.stream():
        total += len(parte)
        if total > LIMITE_BYTES:
            raise ArquivoGrande("O arquivo passa de 20 MiB.")
        partes.append(parte)
    if total == 0:
        raise ArquivoVazio("Nenhum arquivo foi enviado.")
    return b"".join(partes)


def instalar_upload(
    app: FastAPI,
    fabrica: sessionmaker,
    hoje: Callable[[], date],
    anonimizador: Anonimizador | None,
    llm: ClienteLLM | None,
    embedder: ClienteEmbeddings | None,
    relogio: Callable[[], float] = time.monotonic,
) -> None:
    """Registra as rotas de envio (prévia, confirmar, cancelar)."""
    pendencias: Pendencias[Envio] = Pendencias(relogio)

    def preparar(sessao: Session, conteudo: bytes, apelido: str, tipo_contrato: str) -> tuple[Envio, dict[str, Any]]:
        if anonimizador is None:
            raise AnonimizacaoIndisponivel("Defina os valores ANON__ no .env para importar arquivos.")
        tipo = detectar_tipo(conteudo)
        if tipo is None:
            raise TipoNaoReconhecido(
                "Não reconheci o arquivo. Envie um extrato OFX, a fatura do cartão (xlsx) ou um contrato (PDF, MD ou TXT)."
            )
        try:
            if tipo == "extrato_ofx":
                preparo = importacao.preparar_ofx(sessao, anonimizador, conteudo)
            elif tipo == "fatura_xlsx":
                preparo = preparar_fatura(sessao, anonimizador, conteudo)
            else:
                return _preparar_contrato(sessao, conteudo, tipo, apelido, tipo_contrato)
            previa = importacao.previa_extrato(sessao, preparo)
        except ERROS_DOS_ARQUIVOS as erro:
            raise EnvioRecusado(str(erro)) from None
        except AnonimizacaoErro:
            raise TextoBloqueado("O arquivo foi bloqueado pela anonimização e nada foi gravado.") from None
        resumo = {**previa.model_dump(mode="json"), "tipo": "extrato", "tipo_conta": previa.tipo}
        return Envio("extrato", extrato=preparo), resumo

    def _preparar_contrato(
        sessao: Session, conteudo: bytes, tipo: str, apelido: str, tipo_contrato: str
    ) -> tuple[Envio, dict[str, Any]]:
        if llm is None:
            raise IaNaoConfigurada("Contratos precisam da IA (ficha e busca): falta a chave da API no .env.")
        extensao = ".pdf" if tipo == "contrato_pdf" else ".txt"
        try:
            preparo = ingestao.preparar_contrato(sessao, anonimizador, conteudo, extensao, apelido, tipo_contrato)  # type: ignore[arg-type]
        except AnonimizacaoErro:
            raise TextoBloqueado("O arquivo foi bloqueado pela anonimização e nada foi gravado.") from None
        resumo = {
            "tipo": "contrato",
            "apelido": preparo.apelido,
            "tipo_contrato": preparo.tipo,
            "paginas": leitura.paginas_do_pdf(conteudo) if tipo == "contrato_pdf" else None,
            "trechos": len(preparo.trechos),
            "vai_para_a_ia": True,  # o texto anonimizado vai para a Mistral (ficha e embeddings) ao confirmar
            "embeddings": embedder is not None,
        }
        return Envio("contrato", contrato=preparo), resumo

    def _previa_sincrona(conteudo: bytes, apelido: str, tipo_contrato: str) -> dict[str, Any]:
        with fabrica() as sessao:  # só lê: nada é commitado
            envio, resumo = preparar(sessao, conteudo, apelido, tipo_contrato)
        return {"token": pendencias.guardar(envio), "validade_segundos": 600, "resumo": resumo}

    def _gravar_sincrono(envio: Envio) -> dict[str, Any]:
        with fabrica() as sessao:
            try:
                if envio.extrato is not None:
                    r = importacao.gravar_preparo(sessao, envio.extrato, hoje())
                    resultado = {"tipo": "extrato", "conta": r.conta, "lidas": r.lidas, "novas": r.novas, "duplicadas": r.duplicadas}
                else:
                    c = ingestao.gravar_contrato(sessao, envio.contrato, llm, embedder, hoje())  # type: ignore[arg-type]
                    resultado = {
                        "tipo": "contrato", "apelido": c.apelido, "trechos": c.trechos,
                        "com_embeddings": c.com_embeddings, "ficha_revisada": False,
                    }  # fmt: skip
                sessao.commit()
            except ERROS_DOS_ARQUIVOS as erro:
                sessao.rollback()
                raise EnvioRecusado(str(erro)) from None
            except Exception:
                sessao.rollback()
                raise
        return resultado

    @app.post(CAMINHO_DA_PREVIA)
    async def previa(requisicao: Request) -> dict[str, Any]:
        conteudo = await _ler_corpo(requisicao)
        apelido = _cabecalho(requisicao, "x-grammateus-apelido")
        tipo_contrato = _cabecalho(requisicao, "x-grammateus-tipo")
        return await run_in_threadpool(_previa_sincrona, conteudo, apelido, tipo_contrato)

    @app.post("/api/upload/confirmar")
    async def confirmar(entrada: ConfirmacaoDoEnvio) -> dict[str, Any]:
        envio = pendencias.retirar(entrada.token)  # uso único: se der erro, envia de novo
        return await run_in_threadpool(_gravar_sincrono, envio)

    @app.post("/api/upload/cancelar")
    async def cancelar(entrada: ConfirmacaoDoEnvio) -> dict[str, bool]:
        pendencias.descartar(entrada.token)
        return {"ok": True}
