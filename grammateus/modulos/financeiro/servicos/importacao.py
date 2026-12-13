"""Importa um extrato OFX: anonimiza tudo ANTES de gravar e não duplica lançamentos."""

import hashlib
from collections import Counter
from datetime import date

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import ExtratoLido
from grammateus.modulos.financeiro.modelos import ArquivoImportado, Conta, Transacao
from grammateus.modulos.financeiro.servicos.leitor_ofx import ler_ofx
from grammateus.modulos.financeiro.servicos.memo import separar_memo
from grammateus.nucleo.anonimizador import Anonimizador

CodigoChave = tuple[date, int, str, int]  # data, valor, descrição, ocorrência


class ContaNaoRegistrada(Exception):
    """A conta do arquivo não está no .env (ANON__CONTA_...). Nada foi gravado."""


class ArquivoJaImportado(Exception):
    """Este mesmo arquivo já foi importado antes."""


class ConflitoNaImportacao(Exception):
    """O banco recusou uma linha repetida (UNIQUE). O chamador deve desfazer tudo."""


class ResultadoImportacao(BaseModel):
    """Resumo da importação: só rótulo e contagens, nada de valores."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conta: str
    lidas: int
    novas: int
    duplicadas: int


def _preparar(extrato: ExtratoLido, anonimizador: Anonimizador) -> list[Transacao]:
    """Anonimiza cada descrição e numera linhas idênticas. Falha antes de tocar o banco."""
    vistas: Counter[tuple[date, int, str]] = Counter()
    linhas: list[Transacao] = []
    for lida in extrato.transacoes:
        descricao = anonimizador.anonimizar(lida.memo)
        base = (lida.data, lida.valor_centavos, descricao)
        vistas[base] += 1
        operacao, contraparte = separar_memo(descricao)
        linhas.append(
            Transacao(
                data=lida.data,
                valor_centavos=lida.valor_centavos,
                descricao=descricao,
                operacao=operacao,
                contraparte=contraparte,
                fitid=lida.fitid,
                ocorrencia=vistas[base],
            )
        )
    return linhas


def _obter_conta(sessao: Session, rotulo: str) -> Conta:
    """Acha a conta pelo apelido ou cria."""
    conta = sessao.scalar(select(Conta).where(Conta.rotulo == rotulo))
    if conta is None:
        conta = Conta(rotulo=rotulo)
        sessao.add(conta)
        sessao.flush()
    return conta


def _chaves_existentes(sessao: Session, conta: Conta, linhas: list[Transacao]) -> set[CodigoChave]:
    """Chaves das linhas que já estão no banco, no período do arquivo."""
    if not linhas:
        return set()
    datas = [linha.data for linha in linhas]
    consulta = select(
        Transacao.data, Transacao.valor_centavos, Transacao.descricao, Transacao.ocorrencia
    ).where(
        Transacao.conta_id == conta.id,
        Transacao.data >= min(datas),
        Transacao.data <= max(datas),
    )
    return {tuple(linha) for linha in sessao.execute(consulta)}


def importar_ofx(
    sessao: Session, anonimizador: Anonimizador, conteudo: bytes, hoje: date
) -> ResultadoImportacao:
    """Importa o arquivo. Quem chama faz o commit (ou o rollback, se der erro)."""
    sha = hashlib.sha256(conteudo).hexdigest()
    if sessao.scalar(select(ArquivoImportado.id).where(ArquivoImportado.sha256 == sha)):
        raise ArquivoJaImportado("Este arquivo já foi importado.")
    extrato = ler_ofx(conteudo.decode("cp1252", errors="replace"))
    rotulo = anonimizador.identificar(extrato.conta_bruta, "conta")
    if rotulo is None:
        raise ContaNaoRegistrada("A conta do arquivo não está registrada no .env (ANON__CONTA_...).")
    linhas = _preparar(extrato, anonimizador)  # qualquer vazamento aborta aqui

    conta = _obter_conta(sessao, rotulo)
    existentes = _chaves_existentes(sessao, conta, linhas)
    novas = [
        linha
        for linha in linhas
        if (linha.data, linha.valor_centavos, linha.descricao, linha.ocorrencia) not in existentes
    ]
    for linha in novas:
        linha.conta_id = conta.id
        sessao.add(linha)
    try:
        sessao.flush()
        sessao.add(
            ArquivoImportado(
                sha256=sha,
                conta_id=conta.id,
                importado_em=hoje,
                transacoes_lidas=len(linhas),
                transacoes_novas=len(novas),
            )
        )
        sessao.flush()
    except IntegrityError as erro:
        raise ConflitoNaImportacao("O banco recusou uma linha repetida.") from erro
    return ResultadoImportacao(
        conta=rotulo, lidas=len(linhas), novas=len(novas), duplicadas=len(linhas) - len(novas)
    )
