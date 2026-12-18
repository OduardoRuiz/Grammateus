"""Importa a fatura do cartão (xlsx): confere o subtotal, anonimiza e não duplica lançamentos."""

import hashlib
import re
import unicodedata
from datetime import date

from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import TransacaoLida
from grammateus.modulos.financeiro.modelos import TIPO_CARTAO
from grammateus.modulos.financeiro.servicos.importacao import (
    ArquivoJaImportado,
    PreparoExtrato,
    ResultadoImportacao,
    gravar_preparo,
    ja_importado,
    preparar_linhas,
)
from grammateus.modulos.financeiro.servicos.leitor_xlsx import ler_fatura_xlsx
from grammateus.modulos.financeiro.servicos.memo import OPERACAO_COMPRA_CARTAO, OPERACAO_ESTORNO_CARTAO
from grammateus.nucleo.anonimizador import Anonimizador



class CartaoNaoRegistrado(Exception):
    """O final do cartão da fatura não está no .env (ANON__CARTAO_...). Nada foi gravado."""


class SubtotalNaoBate(Exception):
    """A soma dos lançamentos lidos difere do Subtotal da fatura: alguma linha se perdeu."""


def _eh_pagamento_da_fatura(lida: TransacaoLida) -> bool:
    """'Pagamento Com Saldo' etc.: crédito de pagamento antigo, não é gasto nem estorno."""
    texto = unicodedata.normalize("NFKD", lida.memo.casefold())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return lida.valor_centavos > 0 and texto.startswith("pagamento")


SUFIXO_DE_PARCELA = re.compile(r"\s+PARC \d{2}/\d{2}$")


def _separar_compra(descricao: str, valor_centavos: int) -> tuple[str, str | None]:
    """Compra: a loja é a contraparte. Valor positivo é estorno (devolução)."""
    operacao = OPERACAO_ESTORNO_CARTAO if valor_centavos > 0 else OPERACAO_COMPRA_CARTAO
    loja = SUFIXO_DE_PARCELA.sub("", descricao.upper())  # a loja não leva o 'PARC 03/10'
    return operacao, loja  # o leitor já juntou os espaços repetidos


def preparar_fatura(sessao: Session, anonimizador: Anonimizador, conteudo: bytes) -> PreparoExtrato:
    """Lê e anonimiza a fatura (nada é gravado). Confere a soma com o Subtotal impresso."""
    sha = hashlib.sha256(conteudo).hexdigest()
    if ja_importado(sessao, sha):
        raise ArquivoJaImportado("Este arquivo já foi importado.")
    fatura = ler_fatura_xlsx(conteudo)
    rotulo = anonimizador.identificar(fatura.cartao_bruto, "cartao")
    if rotulo is None:
        raise CartaoNaoRegistrado("O cartão da fatura não está registrado no .env (ANON__CARTAO_...).")
    gastos = [lida for lida in fatura.transacoes if not _eh_pagamento_da_fatura(lida)]
    if fatura.subtotal_centavos is not None and sum(g.valor_centavos for g in gastos) != fatura.subtotal_centavos:
        raise SubtotalNaoBate("A soma dos lançamentos não bate com o Subtotal da fatura. Nada foi gravado.")
    linhas = preparar_linhas(gastos, anonimizador, _separar_compra)  # qualquer vazamento aborta aqui
    return PreparoExtrato(rotulo, TIPO_CARTAO, linhas, sha)


def importar_fatura(
    sessao: Session, anonimizador: Anonimizador, conteudo: bytes, hoje: date
) -> ResultadoImportacao:
    """Importa a fatura. Quem chama faz o commit (ou o rollback, se der erro)."""
    return gravar_preparo(sessao, preparar_fatura(sessao, anonimizador, conteudo), hoje)
