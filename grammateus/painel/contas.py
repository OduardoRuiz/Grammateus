"""Rotas da aba Contas: saldo de abertura, conciliação com o banco, lançamentos manuais, extrato e salário.

Só o painel grava aqui (o Telegram e o chat só LEEM o saldo). Quem grava exige `confirmado: true`, JSON, mesma
origem e Pydantic com extra="forbid". O motivo de um lançamento manual passa pelo anonimizador (falha fechada).
A prévia da conciliação não grava nada. O saldo nunca aparece em log.
"""

from collections.abc import Callable
from datetime import date, timedelta
from typing import Annotated, Any, Literal

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import sessionmaker

from grammateus.modulos.financeiro.servicos import saldos, salario
from grammateus.modulos.financeiro.servicos.orcamento import LIMITE_MAXIMO_CENTAVOS
from grammateus.nucleo.anonimizador import AnonimizacaoErro, Anonimizador
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.painel.erros import AnonimizacaoIndisponivel, TextoBloqueado

MAX_DIGITADO = 200  # teto do navegador; o serviço corta de verdade em 60
Saldo = Annotated[int, Field(ge=-LIMITE_MAXIMO_CENTAVOS, le=LIMITE_MAXIMO_CENTAVOS)]


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Abertura(_Base):
    conta: str = Field(min_length=1, max_length=80)
    data: date
    saldo_centavos: Saldo
    confirmado: Literal[True]


class PreviaEntrada(_Base):
    conta: str = Field(min_length=1, max_length=80)
    data: date
    saldo_banco_centavos: Saldo


class Conciliar(_Base):
    conta: str = Field(min_length=1, max_length=80)
    data: date
    saldo_banco_centavos: Saldo
    saldo_calculado_centavos: Saldo
    confirmado: Literal[True]


class DesfazerConciliacao(_Base):
    conta: str = Field(min_length=1, max_length=80)
    confirmado: Literal[True]


class LancamentoNovo(_Base):
    conta: str = Field(min_length=1, max_length=80)
    data: date
    tipo: Literal["entrada", "retirada"]
    valor_centavos: int = Field(ge=1, le=LIMITE_MAXIMO_CENTAVOS)
    motivo: str = Field(min_length=1, max_length=MAX_DIGITADO)
    confirmado: Literal[True]


class LancamentoReferencia(_Base):
    id: int = Field(ge=1)
    confirmado: Literal[True]


class Salario(_Base):
    data: date | None
    valor_centavos: int | None = Field(default=None, ge=1, le=LIMITE_MAXIMO_CENTAVOS)
    confirmado: Literal[True]


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _situacao(s: saldos.SituacaoDaConta) -> dict[str, Any]:
    return {
        "conta": s.conta,
        "abertura_data": _iso(s.abertura_data),
        "abertura_centavos": s.abertura_centavos,
        "saldo_centavos": s.saldo_centavos,
        "ultima_data": _iso(s.ultima_data),
        "ultima_banco_centavos": s.ultima_banco_centavos,
        "ultima_diferenca_centavos": s.ultima_diferenca_centavos,
        "dias_sem_conciliar": s.dias_sem_conciliar,
        "dias_para_avisar": saldos.DIAS_PARA_AVISAR,
        "divergencia_centavos": s.divergencia_centavos,
        "ajustes_repetidos": s.ajustes_repetidos,
        "sugestao_data": _iso(s.sugestao_data),
        "sugestao_centavos": s.sugestao_centavos,
    }


def _previa(p: saldos.Previa) -> dict[str, Any]:
    return {
        "conta": p.conta,
        "data": p.data.isoformat(),
        "saldo_banco_centavos": p.saldo_banco_centavos,
        "saldo_calculado_centavos": p.saldo_calculado_centavos,
        "diferenca_centavos": p.diferenca_centavos,
        "desde": p.desde.isoformat(),
        "lancamentos_no_trecho": p.lancamentos_no_trecho,
        "entradas_no_trecho_centavos": p.entradas_no_trecho_centavos,
        "saidas_no_trecho_centavos": p.saidas_no_trecho_centavos,
    }


def _extrato(e: saldos.ExtratoDaConta) -> dict[str, Any]:
    return {
        "conta": e.conta,
        "inicio": e.inicio.isoformat(),
        "fim": e.fim.isoformat(),
        "saldo_inicial_centavos": e.saldo_inicial_centavos,
        "entradas_centavos": e.entradas_centavos,
        "saidas_centavos": e.saidas_centavos,
        "ajustes_centavos": e.ajustes_centavos,
        "saldo_final_centavos": e.saldo_final_centavos,
        "cortado": e.cortado,
        "linhas": [
            {
                "data": linha.data.isoformat(),
                "descricao": linha.descricao,
                "valor_centavos": linha.valor_centavos,
                "origem": linha.origem,
                "id_manual": linha.id_manual,
                "saldo_apos_centavos": linha.saldo_apos_centavos,
            }
            for linha in e.linhas
        ],
    }


def instalar_contas(
    app: FastAPI,
    fabrica: sessionmaker,
    hoje: Callable[[], date],
    anonimizador: Anonimizador | None,
    config: Configuracao,
) -> None:
    """Registra as rotas da aba Contas."""

    def seguro(texto: str) -> str:
        if anonimizador is None:
            raise AnonimizacaoIndisponivel("Defina os valores ANON__ no .env para gravar textos.")
        try:
            return anonimizador.anonimizar(texto)
        except AnonimizacaoErro:
            raise TextoBloqueado("O texto foi bloqueado pela anonimização e não foi gravado.") from None

    def ate_o_salario(sessao: Any) -> dict[str, Any]:
        data, esperado = salario.proximo_salario(sessao)
        base: dict[str, Any] = {"data": _iso(data), "valor_centavos": esperado}
        try:
            r = salario.quanto_ate_o_salario(sessao, hoje(), config.dia_fechamento_cartao)
        except ErroDeNegocio as erro:
            return {**base, "disponivel": False, "motivo": str(erro)}
        return {
            **base,
            "disponivel": True,
            "dias": r.dias,
            "saldo_centavos": r.saldo_centavos,
            "compromissos": [
                {"tipo": c.tipo, "nome": c.nome, "valor_centavos": c.valor_centavos} for c in r.compromissos
            ],
            "compromissos_centavos": r.compromissos_centavos,
            "disponivel_centavos": r.disponivel_centavos,
            "por_dia_centavos": r.por_dia_centavos,
        }

    def estado() -> dict[str, Any]:
        with fabrica() as sessao:
            contas = []
            for conta in saldos.contas_correntes(sessao):
                dados = _situacao(saldos.situacao(sessao, conta, hoje()))
                dados["historico"] = [
                    {
                        "data": c.data.isoformat(),
                        "saldo_banco_centavos": c.saldo_banco_centavos,
                        "diferenca_centavos": c.diferenca_centavos,
                        "desfeita": c.desfeita_em is not None,
                    }
                    for c in saldos.historico_de_conciliacoes(sessao, conta.rotulo)
                ]
                contas.append(dados)
            return {"hoje": hoje().isoformat(), "contas": contas, "salario": ate_o_salario(sessao)}

    def gravar(acao: Callable[[Any], None]) -> dict[str, Any]:
        with fabrica() as sessao:
            try:
                acao(sessao)
                sessao.commit()
            except ErroDeNegocio:
                sessao.rollback()
                raise
        return estado()

    @app.get("/api/contas")
    def ler() -> dict[str, Any]:
        return estado()

    @app.get("/api/contas/extrato")
    def extrato(conta: str, inicio: date | None = None, fim: date | None = None) -> dict[str, Any]:
        fim = fim or hoje()
        inicio = inicio or fim - timedelta(days=30)
        with fabrica() as sessao:
            return _extrato(saldos.extrato(sessao, conta, inicio, fim))

    @app.post("/api/contas/abertura")
    def abertura(entrada: Abertura) -> dict[str, Any]:
        return gravar(lambda s: saldos.definir_abertura(s, entrada.conta, entrada.data, entrada.saldo_centavos, hoje()))

    @app.post("/api/contas/conciliar/previa")
    def previa(entrada: PreviaEntrada) -> dict[str, Any]:
        with fabrica() as sessao:
            return _previa(
                saldos.previa_conciliacao(sessao, entrada.conta, entrada.data, entrada.saldo_banco_centavos, hoje())
            )

    @app.post("/api/contas/conciliar")
    def conciliar(entrada: Conciliar) -> dict[str, Any]:
        return gravar(
            lambda s: saldos.conciliar(
                s, entrada.conta, entrada.data, entrada.saldo_banco_centavos, entrada.saldo_calculado_centavos, hoje()
            )
        )

    @app.post("/api/contas/conciliar/desfazer")
    def desfazer(entrada: DesfazerConciliacao) -> dict[str, Any]:
        return gravar(lambda s: saldos.desfazer_ultima(s, entrada.conta, hoje()))

    @app.post("/api/contas/manual/novo")
    def manual_novo(entrada: LancamentoNovo) -> dict[str, Any]:
        motivo = seguro(entrada.motivo)
        return gravar(
            lambda s: saldos.lancar_manual(s, entrada.conta, entrada.data, entrada.tipo, entrada.valor_centavos, motivo, hoje())
        )

    @app.post("/api/contas/manual/apagar")
    def manual_apagar(entrada: LancamentoReferencia) -> dict[str, Any]:
        return gravar(lambda s: saldos.apagar_manual(s, entrada.id))

    @app.post("/api/contas/salario")
    def definir_o_salario(entrada: Salario) -> dict[str, Any]:
        return gravar(lambda s: salario.definir_salario(s, entrada.data, entrada.valor_centavos, hoje()))
