"""Importa um extrato OFX: anonimiza tudo ANTES de gravar e não duplica lançamentos."""

import hashlib
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import TransacaoLida
from grammateus.modulos.financeiro.modelos import TIPO_CONTA, ArquivoImportado, Conta, SaldoDoBanco, Transacao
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


def _guardar_saldo_do_banco(sessao: Session, conta: Conta, saldo: tuple[date, int] | None) -> None:
    """Guarda o saldo final que o arquivo informou (só data e número) para sugerir a conciliação."""
    if saldo is None:
        return
    existente = sessao.scalar(
        select(SaldoDoBanco).where(SaldoDoBanco.conta_id == conta.id, SaldoDoBanco.data == saldo[0])
    )
    if existente is None:
        sessao.add(SaldoDoBanco(conta_id=conta.id, data=saldo[0], saldo_centavos=saldo[1]))
    else:
        existente.saldo_centavos = saldo[1]


def gravar_linhas(
    sessao: Session,
    rotulo: str,
    tipo: str,
    linhas: list[Transacao],
    sha: str,
    hoje: date,
    saldo_do_banco: tuple[date, int] | None = None,
) -> ResultadoImportacao:
    """Grava só as linhas novas e registra o arquivo. Quem chama faz o commit."""
    conta = _obter_conta(sessao, rotulo, tipo)
    existentes = _chaves_existentes(sessao, conta, linhas)
    _guardar_saldo_do_banco(sessao, conta, saldo_do_banco)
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


@dataclass
class PreparoExtrato:
    """Um extrato ou fatura já lido e ANONIMIZADO, pronto para gravar. Não guarda o original, só o hash."""

    rotulo: str
    tipo: str
    linhas: list[Transacao]
    sha: str
    saldo_do_banco: tuple[date, int] | None = None  # (data, centavos) do LEDGERBAL, se o arquivo trouxe


class PreviaExtrato(BaseModel):
    """O que a tela mostra antes de gravar: contagens, período e totais do arquivo."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conta: str
    tipo: str
    lidas: int
    novas: int
    duplicadas: int
    inicio: date | None
    fim: date | None
    total_saidas_centavos: int
    total_entradas_centavos: int


def preparar_ofx(sessao: Session, anonimizador: Anonimizador, conteudo: bytes) -> PreparoExtrato:
    """Lê e anonimiza o OFX (nada é gravado). Recusa arquivo já importado e conta fora do .env."""
    sha = hashlib.sha256(conteudo).hexdigest()
    if ja_importado(sessao, sha):
        raise ArquivoJaImportado("Este arquivo já foi importado.")
    extrato = ler_ofx(conteudo.decode("cp1252", errors="replace"))
    rotulo = anonimizador.identificar(extrato.conta_bruta, "conta")
    if rotulo is None:
        raise ContaNaoRegistrada("A conta do arquivo não está registrada no .env (ANON__CONTA_...).")
    linhas = preparar_linhas(extrato.transacoes, anonimizador)  # qualquer vazamento aborta aqui
    saldo = None
    if extrato.saldo_final_centavos is not None and extrato.saldo_final_em is not None:
        saldo = (extrato.saldo_final_em, extrato.saldo_final_centavos)
    return PreparoExtrato(rotulo, TIPO_CONTA, linhas, sha, saldo)


def previa_extrato(sessao: Session, preparo: PreparoExtrato) -> PreviaExtrato:
    """Quantas linhas são novas e quantas já existem. Só LÊ o banco (não cria a conta nem grava nada)."""
    conta = sessao.scalar(select(Conta).where(Conta.rotulo == preparo.rotulo))
    if conta is not None and conta.tipo != preparo.tipo:
        raise RotuloDeOutroTipo("O rótulo do arquivo já é usado por uma conta de outro tipo.")
    existentes = _chaves_existentes(sessao, conta, preparo.linhas) if conta is not None else set()
    duplicadas = sum(
        1 for x in preparo.linhas if (x.data, x.valor_centavos, x.descricao, x.ocorrencia) in existentes
    )
    datas = [x.data for x in preparo.linhas]
    return PreviaExtrato(
        conta=preparo.rotulo,
        tipo=preparo.tipo,
        lidas=len(preparo.linhas),
        novas=len(preparo.linhas) - duplicadas,
        duplicadas=duplicadas,
        inicio=min(datas) if datas else None,
        fim=max(datas) if datas else None,
        total_saidas_centavos=-sum(x.valor_centavos for x in preparo.linhas if x.valor_centavos < 0),
        total_entradas_centavos=sum(x.valor_centavos for x in preparo.linhas if x.valor_centavos > 0),
    )


def gravar_preparo(sessao: Session, preparo: PreparoExtrato, hoje: date) -> ResultadoImportacao:
    """Grava o que a prévia mostrou. Quem chama faz o commit."""
    return gravar_linhas(sessao, preparo.rotulo, preparo.tipo, preparo.linhas, preparo.sha, hoje, preparo.saldo_do_banco)


def importar_ofx(
    sessao: Session, anonimizador: Anonimizador, conteudo: bytes, hoje: date
) -> ResultadoImportacao:
    """Importa o arquivo. Quem chama faz o commit (ou o rollback, se der erro)."""
    return gravar_preparo(sessao, preparar_ofx(sessao, anonimizador, conteudo), hoje)
