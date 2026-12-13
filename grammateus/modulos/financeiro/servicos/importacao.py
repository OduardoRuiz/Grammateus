"""Importa um extrato OFX: anonimiza tudo ANTES de gravar e não duplica lançamentos."""

import hashlib
from collections import Counter
from collections.abc import Callable
from datetime import date

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import TransacaoLida
from grammateus.modulos.financeiro.modelos import TIPO_CONTA, ArquivoImportado, Conta, Transacao
from grammateus.modulos.financeiro.servicos.leitor_ofx import ler_ofx
from grammateus.modulos.financeiro.servicos.memo import separar_memo
from grammateus.nucleo.anonimizador import Anonimizador

CodigoChave = tuple[date, int, str, int]  # data, valor, descrição, ocorrência


class ContaNaoRegistrada(Exception):
    """A conta do arquivo não está no .env (ANON__CONTA_...). Nada foi gravado."""


class ArquivoJaImportado(Exception):
    """Este mesmo arquivo já foi importado antes."""


class RotuloDeOutroTipo(Exception):
    """O rótulo do .env já é usado por uma conta de outro tipo (conta x cartão)."""


class ConflitoNaImportacao(Exception):
    """O banco recusou uma linha repetida (UNIQUE). O chamador deve desfazer tudo."""


class ResultadoImportacao(BaseModel):
    """Resumo da importação: só rótulo e contagens, nada de valores."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conta: str
    lidas: int
    novas: int
    duplicadas: int


Separador = Callable[[str, int], tuple[str, str | None]]  # (descrição, valor) -> (operação, contraparte)


def _separar_do_extrato(descricao: str, _valor: int) -> tuple[str, str | None]:
    """No extrato do banco a operação e o nome vêm do próprio texto."""
    return separar_memo(descricao)


def preparar_linhas(
    lidas: list[TransacaoLida], anonimizador: Anonimizador, separar: Separador = _separar_do_extrato
) -> list[Transacao]:
    """Anonimiza cada descrição e numera linhas idênticas. Falha antes de tocar o banco."""
    vistas: Counter[tuple[date, int, str]] = Counter()
    linhas: list[Transacao] = []
    for lida in lidas:
        descricao = anonimizador.anonimizar(lida.memo)
        base = (lida.data, lida.valor_centavos, descricao)
        vistas[base] += 1
        operacao, contraparte = separar(descricao, lida.valor_centavos)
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


def _obter_conta(sessao: Session, rotulo: str, tipo: str) -> Conta:
    """Acha a conta pelo apelido ou cria. Recusa se o apelido já é de outro tipo."""
    conta = sessao.scalar(select(Conta).where(Conta.rotulo == rotulo))
    if conta is None:
        conta = Conta(rotulo=rotulo, tipo=tipo)
        sessao.add(conta)
        sessao.flush()
    elif conta.tipo != tipo:
        raise RotuloDeOutroTipo("O rótulo do arquivo já é usado por uma conta de outro tipo.")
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


def gravar_linhas(
    sessao: Session, rotulo: str, tipo: str, linhas: list[Transacao], sha: str, hoje: date
) -> ResultadoImportacao:
    """Grava só as linhas novas e registra o arquivo. Quem chama faz o commit."""
    conta = _obter_conta(sessao, rotulo, tipo)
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


def ja_importado(sessao: Session, sha: str) -> bool:
    """Este arquivo (pelo hash) já foi importado?"""
    return sessao.scalar(select(ArquivoImportado.id).where(ArquivoImportado.sha256 == sha)) is not None


def importar_ofx(
    sessao: Session, anonimizador: Anonimizador, conteudo: bytes, hoje: date
) -> ResultadoImportacao:
    """Importa o arquivo. Quem chama faz o commit (ou o rollback, se der erro)."""
    sha = hashlib.sha256(conteudo).hexdigest()
    if ja_importado(sessao, sha):
        raise ArquivoJaImportado("Este arquivo já foi importado.")
    extrato = ler_ofx(conteudo.decode("cp1252", errors="replace"))
    rotulo = anonimizador.identificar(extrato.conta_bruta, "conta")
    if rotulo is None:
        raise ContaNaoRegistrada("A conta do arquivo não está registrada no .env (ANON__CONTA_...).")
    linhas = preparar_linhas(extrato.transacoes, anonimizador)  # qualquer vazamento aborta aqui
    return gravar_linhas(sessao, rotulo, TIPO_CONTA, linhas, sha, hoje)
