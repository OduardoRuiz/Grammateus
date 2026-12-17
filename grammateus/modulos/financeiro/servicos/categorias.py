"""Categorias de despesa: regras por palavra-chave e troca manual.

Ordem de prioridade: 1) a categoria que EU escolhi para aquele nome; 2) as regras abaixo
(a primeira que casar vence); 3) 'sem categoria'. A lista de categorias é FECHADA: nem a
IA nem o painel inventam categoria nova. Para ajustar, edite CATEGORIAS e REGRAS.
"""

from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import CategoriaTotal, Periodo
from grammateus.modulos.financeiro.modelos import Reclassificacao, Transacao
from grammateus.modulos.financeiro.servicos.consultas import (
    ConsultaVazia,
    gasto_comum,
    no_periodo,
    palavras_normalizadas,
)
from grammateus.nucleo.erros import ErroDeNegocio

SEM_CATEGORIA = "sem categoria"
CATEGORIAS = (
    "mercado e alimentação",
    "contas da casa",
    "transporte",
    "saúde",
    "seguros",
    "lazer e jogos",
    "juros e dívidas",
    "boletos",
    "transferências",
    "devoluções",
    "fatura do cartão",
)

# (categoria, palavras que, se aparecerem no nome ou na operação, escolhem a categoria).
# Primeiro as regras por NOME (loja/serviço); depois as por OPERAÇÃO do banco.
REGRAS: tuple[tuple[str, frozenset[str]], ...] = (
    ("mercado e alimentação", frozenset({
        "mercado", "supermercado", "padaria", "acougue", "hortifruti", "restaurante",
        "lanchonete", "pizzaria", "ifood", "cafe", "acai", "sorveteria",
    })),
    ("contas da casa", frozenset({
        "comgas", "eletropaulo", "sabesp", "enel", "luz", "agua", "gas", "internet", "condominio",
    })),
    ("transporte", frozenset({"uber", "posto", "combustivel", "estacionamento", "onibus", "metro", "bilhete"})),
    ("saúde", frozenset({"farmacia", "drogaria", "clinica", "hospital", "laboratorio", "dentista"})),
    ("lazer e jogos", frozenset({"games", "game", "cinema", "netflix", "spotify", "steam"})),
    ("seguros", frozenset({"seguro"})),
    ("juros e dívidas", frozenset({"juros", "iof", "renegociacao", "liquida"})),
    ("fatura do cartão", frozenset({"fatura"})),
    ("boletos", frozenset({"boleto"})),
    ("devoluções", frozenset({"dev"})),
    ("transferências", frozenset({"transf"})),
)  # fmt: skip


class CategoriaInvalida(ErroDeNegocio):
    """A categoria pedida não está na lista fechada."""


class NomeNaoEncontrado(ErroDeNegocio):
    """Nenhum lançamento tem esse nome."""


def _nome_do_lancamento(operacao: str, contraparte: str | None) -> str:
    """O nome que identifica o lançamento: a outra parte, ou a operação se não houver."""
    return contraparte or operacao


def classificar(operacao: str, contraparte: str | None, manuais: dict[str, str]) -> str:
    """Categoria do lançamento: escolha manual, depois regras, depois 'sem categoria'."""
    nome = _nome_do_lancamento(operacao, contraparte)
    if nome in manuais:
        return manuais[nome]
    palavras = palavras_normalizadas(f"{operacao} {contraparte or ''}")
    for categoria, chaves in REGRAS:
        if chaves & palavras:
            return categoria
    return SEM_CATEGORIA


def carregar_manuais(sessao: Session) -> dict[str, str]:
    """Todas as categorias que eu escolhi à mão: nome -> categoria."""
    return dict(sessao.execute(select(Reclassificacao.nome, Reclassificacao.categoria)).all())


def totais_por_categoria(sessao: Session, periodo: Periodo) -> dict[str, tuple[int, int]]:
    """Categoria -> (total gasto, quantidade). Fatura do cartão fica de fora, como nos gastos."""
    manuais = carregar_manuais(sessao)
    consulta = (
        select(Transacao.operacao, Transacao.contraparte, func.sum(-Transacao.valor_centavos), func.count())
        .where(*no_periodo(periodo), *gasto_comum())
        .group_by(Transacao.operacao, Transacao.contraparte)
    )
    acumulado: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for operacao, contraparte, soma, quantidade in sessao.execute(consulta):
        item = acumulado[classificar(operacao, contraparte, manuais)]
        item[0] += int(soma)
        item[1] += quantidade
    return {categoria: (total, qtd) for categoria, (total, qtd) in acumulado.items()}


def gastos_por_categoria(sessao: Session, periodo: Periodo) -> list[CategoriaTotal]:
    """Quanto se gastou em cada categoria, da maior para a menor."""
    itens = [
        CategoriaTotal(categoria=cat, total_centavos=total, quantidade=qtd)
        for cat, (total, qtd) in totais_por_categoria(sessao, periodo).items()
    ]
    return sorted(itens, key=lambda i: (-i.total_centavos, i.categoria))


def reclassificar(sessao: Session, nome: str, categoria: str) -> list[str]:
    """Guarda a categoria escolhida para todo lançamento com esse nome. GRAVA.

    O nome casa por palavras inteiras, sem acento nem maiúsculas ('mercado bom' acha
    'MERCADO BOM'). Quem chama faz o commit (as consultas seguintes já enxergam a troca). Devolve os nomes que foram alterados.
    """
    if categoria not in CATEGORIAS:
        raise CategoriaInvalida("Categoria fora da lista permitida.")
    procuradas = palavras_normalizadas(nome)
    if not procuradas:
        raise ConsultaVazia("Informe o nome a reclassificar.")
    existentes = sessao.scalars(
        select(func.coalesce(Transacao.contraparte, Transacao.operacao)).distinct()
    ).all()
    achados = sorted(n for n in existentes if palavras_normalizadas(n) == procuradas)
    if not achados:
        raise NomeNaoEncontrado("Nenhum lançamento tem esse nome.")
    for achado in achados:
        atual = sessao.scalar(select(Reclassificacao).where(Reclassificacao.nome == achado))
        if atual is None:
            sessao.add(Reclassificacao(nome=achado, categoria=categoria))
        else:
            atual.categoria = categoria
    return achados
