"""Ferramentas do módulo financeiro que a IA pode chamar.

A IA fala por datas e nomes (nunca ids). O código consulta e calcula; cada valor da
resposta vem em centavos e já escrito em reais, para a IA só repetir, nunca somar.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from grammateus.modulos.financeiro.esquemas import GastoFixo, NomeTotal, Periodo
from grammateus.modulos.financeiro.servicos import consultas, orcamento, recorrentes
from grammateus.modulos.financeiro.servicos.formato import formatar_reais
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import Ferramenta, RegistroFerramentas

LIMITE_NA_FERRAMENTA = 20
AVISO_FATURA = (
    "A fatura paga do cartão aparece separada dos gastos, para não contar duas vezes "
    "as compras do cartão."
)


class ArgsTotalDoMes(BaseModel):
    """Argumentos de total_do_mes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mes: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Mês no formato AAAA-MM")


class ArgsMaioresGastos(Periodo):
    """Argumentos de maiores_gastos: período e quantos itens mostrar."""

    limite: int = Field(default=5, ge=1, le=LIMITE_NA_FERRAMENTA)


class ArgsGastosCom(Periodo):
    """Argumentos de gastos_com: nome procurado e período."""

    quem: str = Field(min_length=1, max_length=60, description="Nome da pessoa ou loja")


class ArgsComQuemMaisGastei(Periodo):
    """Argumentos de com_quem_mais_gastei: período e quantos nomes mostrar."""

    limite: int = Field(default=5, ge=1, le=LIMITE_NA_FERRAMENTA)


def _dinheiro(centavos: int) -> dict[str, Any]:
    """Valor em centavos e em texto pronto ('R$ 1.234,56')."""
    return {"centavos": centavos, "texto": formatar_reais(centavos)}


def _periodo(periodo: Periodo) -> dict[str, str]:
    return {"inicio": periodo.inicio.isoformat(), "fim": periodo.fim.isoformat()}


def _nome_total(item: NomeTotal) -> dict[str, Any]:
    return {"nome": item.nome, "total": _dinheiro(item.total_centavos), "quantidade": item.quantidade}


def _total_do_mes(contexto: Contexto, args: ArgsTotalDoMes) -> dict[str, Any]:
    """Gastos, fatura paga e entradas de um mês."""
    periodo = consultas.periodo_do_mes(int(args.mes[:4]), int(args.mes[5:]))
    resumo = consultas.resumo_do_periodo(contexto.sessao, periodo)
    return {
        "periodo": _periodo(periodo),
        "gastos": _dinheiro(resumo.gastos_centavos),
        "fatura_paga_do_cartao": _dinheiro(resumo.fatura_paga_centavos),
        "saiu_total": _dinheiro(resumo.saiu_total_centavos),
        "entradas": _dinheiro(resumo.entradas_centavos),
        "aviso": AVISO_FATURA,
    }


def _maiores_gastos(contexto: Contexto, args: ArgsMaioresGastos) -> dict[str, Any]:
    """Os maiores gastos individuais de um período."""
    linhas = consultas.maiores_gastos(contexto.sessao, args, args.limite)
    return {
        "periodo": _periodo(args),
        "gastos": [
            {
                "data": linha.data.isoformat(),
                "valor": _dinheiro(linha.valor_centavos),
                "operacao": linha.operacao,
                "contraparte": linha.contraparte,
                "descricao": linha.descricao,
            }
            for linha in linhas
        ],
        "aviso": AVISO_FATURA,
    }


def _gastos_com(contexto: Contexto, args: ArgsGastosCom) -> dict[str, Any]:
    """Quanto se gastou com uma pessoa ou loja num período."""
    resultado = consultas.gastos_com(contexto.sessao, args.quem, args)
    return {
        "periodo": _periodo(args),
        "total": _dinheiro(resultado.total_centavos),
        "quantidade": resultado.quantidade,
        "nomes_encontrados": [_nome_total(n) for n in resultado.nomes],
    }


def _com_quem_mais_gastei(contexto: Contexto, args: ArgsComQuemMaisGastei) -> dict[str, Any]:
    """Pessoas e lojas com quem mais se gastou num período."""
    nomes = consultas.maiores_contrapartes(contexto.sessao, args, args.limite)
    return {"periodo": _periodo(args), "nomes": [_nome_total(n) for n in nomes]}


AVISO_MENTOR = (
    "Estimativa de apoio ao controle de gastos, não é aconselhamento financeiro nem "
    "recomendação de investimento. Os gastos fixos são detectados automaticamente "
    "(mesmo nome nos 3 meses anteriores, com valor parecido); a fatura do cartão conta "
    "como fixa se apareceu nos 3 meses."
)


class ArgsSemParametros(BaseModel):
    """Ferramentas que não precisam de argumentos (o 'hoje' vem do sistema, não da IA)."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def _fixo(fixo: GastoFixo) -> dict[str, Any]:
    return {
        "nome": fixo.nome,
        "valor_esperado": _dinheiro(fixo.valor_esperado_centavos),
        "dia_tipico": fixo.dia_tipico,
        "pendente": fixo.pendente,
        "pago_no_mes": _dinheiro(fixo.pago_no_mes_centavos),
    }


def _quanto_posso_gastar(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Quanto ainda dá para gastar no mês, por dia, e a projeção do fim do mês."""
    s = orcamento.situacao_do_mes(contexto.sessao, contexto.config.limite_mensal_centavos, contexto.hoje)
    return {
        "hoje": s.hoje.isoformat(),
        "mes": _periodo(s.periodo),
        "limite": _dinheiro(s.limite_centavos),
        "gasto_ate_hoje": _dinheiro(s.gasto_ate_hoje_centavos),
        "fixos_pendentes": [_fixo(f) for f in s.fixos_pendentes],
        "fixos_pendentes_total": _dinheiro(s.fixos_pendentes_centavos),
        "restante": _dinheiro(s.restante_centavos),
        "dias_restantes_contando_hoje": s.dias_restantes,
        "por_dia": _dinheiro(s.por_dia_centavos),
        "projecao_fim_do_mes": _dinheiro(s.projecao_fim_do_mes_centavos),
        "projecao_acima_do_limite": s.projecao_acima_do_limite,
        "aviso": AVISO_MENTOR,
    }


def _gastos_fixos(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Os gastos fixos detectados no mês de hoje e quais ainda faltam pagar."""
    fixos = recorrentes.detectar_fixos(contexto.sessao, contexto.hoje)
    return {"hoje": contexto.hoje.isoformat(), "fixos": [_fixo(f) for f in fixos], "aviso": AVISO_MENTOR}


FERRAMENTAS = (
    Ferramenta(
        nome="total_do_mes",
        descricao=(
            "Total de gastos, fatura paga do cartão e entradas de um mês. "
            "Use para 'quanto gastei em outubro?'."
        ),
        argumentos=ArgsTotalDoMes,
        funcao=_total_do_mes,
    ),
    Ferramenta(
        nome="maiores_gastos",
        descricao="Os maiores gastos individuais de um período (datas AAAA-MM-DD, fim incluído).",
        argumentos=ArgsMaioresGastos,
        funcao=_maiores_gastos,
    ),
    Ferramenta(
        nome="gastos_com",
        descricao=(
            "Quanto foi gasto com uma pessoa ou loja num período. O nome casa por palavras "
            "inteiras, sem acento nem maiúsculas."
        ),
        argumentos=ArgsGastosCom,
        funcao=_gastos_com,
    ),
    Ferramenta(
        nome="com_quem_mais_gastei",
        descricao="Pessoas e lojas com quem mais se gastou num período, em ordem do maior para o menor.",
        argumentos=ArgsComQuemMaisGastei,
        funcao=_com_quem_mais_gastei,
    ),
    Ferramenta(
        nome="quanto_posso_gastar",
        descricao=(
            "Quanto ainda dá para gastar neste mês (restante e por dia) e a projeção do fim do mês, "
            "usando o limite definido, os gastos fixos pendentes e a data de hoje do sistema."
        ),
        argumentos=ArgsSemParametros,
        funcao=_quanto_posso_gastar,
    ),
    Ferramenta(
        nome="gastos_fixos",
        descricao="Lista os gastos fixos mensais detectados e quais ainda faltam pagar neste mês.",
        argumentos=ArgsSemParametros,
        funcao=_gastos_fixos,
    ),
)


def registrar_ferramentas(registro: RegistroFerramentas) -> None:
    """Registra as ferramentas financeiras no registro do chat."""
    for ferramenta in FERRAMENTAS:
        registro.registrar(ferramenta)
