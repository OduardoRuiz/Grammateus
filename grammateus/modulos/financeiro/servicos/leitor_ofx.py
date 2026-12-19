"""Leitor de extrato OFX (formato SGML do Itaú). Só lê: não anonimiza nem grava."""

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from grammateus.modulos.financeiro.esquemas import ExtratoLido, TransacaoLida

BLOCO_TRANSACAO = re.compile(r"<STMTTRN>(.*?)</STMTTRN>", re.DOTALL | re.IGNORECASE)
CAMPO = re.compile(r"<(\w+)>([^<\r\n]*)")


class OfxInvalido(Exception):
    """O arquivo não tem o formato esperado. A mensagem não cita valores do arquivo."""


def _campos(trecho: str) -> dict[str, str]:
    """Lê os pares <TAG>valor de um trecho do arquivo."""
    return {tag.upper(): valor.strip() for tag, valor in CAMPO.findall(trecho)}


def _ler_data(valor: str, numero: int) -> date:
    """Usa só os 8 primeiros dígitos (AAAAMMDD) e ignora hora e fuso."""
    if not re.match(r"\d{8}", valor):
        raise OfxInvalido(f"Transação {numero}: data inválida.")
    try:
        return date(int(valor[0:4]), int(valor[4:6]), int(valor[6:8]))
    except ValueError:
        raise OfxInvalido(f"Transação {numero}: data inválida.") from None


def _ler_centavos(valor: str, numero: int) -> int:
    """Converte '-1.234,50' ou '-1234.50' em centavos inteiros."""
    limpo = valor.strip()
    if "," in limpo:
        limpo = limpo.replace(".", "").replace(",", ".")
    try:
        return int((Decimal(limpo) * 100).to_integral_value())
    except InvalidOperation:
        raise OfxInvalido(f"Transação {numero}: valor inválido.") from None


BLOCO_SALDO = re.compile(r"<LEDGERBAL>(.*?)(?:</LEDGERBAL>|<AVAILBAL>|</STMTRS>|$)", re.DOTALL | re.IGNORECASE)


def _saldo_final(texto: str) -> tuple[int | None, date | None]:
    """O saldo do banco (LEDGERBAL) e a data dele. Se faltar ou estiver estranho, devolve (None, None): é opcional."""
    achado = BLOCO_SALDO.search(texto)
    if achado is None:
        return None, None
    campos = _campos(achado.group(1))
    if "BALAMT" not in campos or "DTASOF" not in campos:
        return None, None
    try:
        return _ler_centavos(campos["BALAMT"], 0), _ler_data(campos["DTASOF"], 0)
    except OfxInvalido:
        return None, None


def ler_ofx(texto: str) -> ExtratoLido:
    """Lê o OFX e devolve a conta bruta e os lançamentos (texto ainda original)."""
    conta = _campos(texto).get("ACCTID")
    if not conta:
        raise OfxInvalido("Arquivo sem número de conta (ACCTID).")
    transacoes: list[TransacaoLida] = []
    for numero, bloco in enumerate(BLOCO_TRANSACAO.findall(texto), start=1):
        campos = _campos(bloco)
        if "DTPOSTED" not in campos or "TRNAMT" not in campos:
            raise OfxInvalido(f"Transação {numero}: faltam data ou valor.")
        transacoes.append(
            TransacaoLida(
                data=_ler_data(campos["DTPOSTED"], numero),
                valor_centavos=_ler_centavos(campos["TRNAMT"], numero),
                memo=campos.get("MEMO", campos.get("NAME", "")),
                fitid=campos.get("FITID") or None,
            )
        )
    saldo, saldo_em = _saldo_final(texto)
    return ExtratoLido(conta_bruta=conta, transacoes=transacoes, saldo_final_centavos=saldo, saldo_final_em=saldo_em)
