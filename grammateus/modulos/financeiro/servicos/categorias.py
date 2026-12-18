"""Categorias de despesa: regras por palavra-chave e troca manual.

Ordem de prioridade: 1) a categoria que EU escolhi para aquele nome; 2) as palavras que EU
cadastrei; 3) as regras abaixo (a primeira que casar vence); 4) 'sem categoria'. A lista de categorias é FECHADA: nem a
IA nem o painel inventam categoria nova. Para ajustar, edite CATEGORIAS e REGRAS.
"""

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import CategoriaTotal, Periodo
from grammateus.modulos.financeiro.modelos import Reclassificacao, RegraDoDono, Transacao
from grammateus.modulos.financeiro.servicos.consultas import (
    ConsultaVazia,
    gasto_comum,
    no_periodo,
    palavras_normalizadas,
)
from grammateus.nucleo.erros import ErroDeNegocio

SEM_CATEGORIA = "sem categoria"
MIN_PALAVRA = 3
MAX_PALAVRA = 40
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


class RegraInvalida(ErroDeNegocio):
    """A palavra-chave pedida não serve (vazia, mais de uma palavra, curta ou longa demais)."""


class NomeNaoEncontrado(ErroDeNegocio):
    """Nenhum lançamento tem esse nome."""


def _nome_do_lancamento(operacao: str, contraparte: str | None) -> str:
    """O nome que identifica o lançamento: a outra parte, ou a operação se não houver."""
    return contraparte or operacao


def classificar(
    operacao: str,
    contraparte: str | None,
    manuais: dict[str, str],
    regras_dono: dict[str, str] | None = None,
) -> str:
    """Categoria do lançamento: escolha manual, palavras do dono, regras da casa, 'sem categoria'."""
    nome = _nome_do_lancamento(operacao, contraparte)
    if nome in manuais:
        return manuais[nome]
    palavras = palavras_normalizadas(f"{operacao} {contraparte or ''}")
    for palavra in sorted(regras_dono or {}):  # ordem fixa: o resultado não depende do acaso
        if palavra in palavras:
            return (regras_dono or {})[palavra]
    for categoria, chaves in REGRAS:
        if chaves & palavras:
            return categoria
    return SEM_CATEGORIA


def carregar_manuais(sessao: Session) -> dict[str, str]:
    """Todas as categorias que eu escolhi à mão: nome -> categoria."""
    return dict(sessao.execute(select(Reclassificacao.nome, Reclassificacao.categoria)).all())


def carregar_regras_do_dono(sessao: Session) -> dict[str, str]:
    """As palavras que eu cadastrei: palavra -> categoria."""
    return dict(sessao.execute(select(RegraDoDono.palavra, RegraDoDono.categoria)).all())


def adicionar_regra(sessao: Session, palavra: str, categoria: str) -> str:
    """Cadastra (ou troca a categoria de) uma palavra-chave. GRAVA; quem chama faz o commit.

    Só UMA palavra, sem acento, de 3 a 40 letras ou números. Devolve a palavra normalizada.
    """
    if categoria not in CATEGORIAS:
        raise CategoriaInvalida("Categoria fora da lista permitida.")
    palavras = palavras_normalizadas(palavra)
    if len(palavras) != 1:
        raise RegraInvalida("Informe uma palavra só.")
    (limpa,) = palavras
    if not MIN_PALAVRA <= len(limpa) <= MAX_PALAVRA:
        raise RegraInvalida(f"A palavra precisa ter de {MIN_PALAVRA} a {MAX_PALAVRA} letras.")
    atual = sessao.scalar(select(RegraDoDono).where(RegraDoDono.palavra == limpa))
    if atual is None:
        sessao.add(RegraDoDono(palavra=limpa, categoria=categoria))
    else:
        atual.categoria = categoria
    sessao.flush()
    return limpa


def remover_regra(sessao: Session, palavra: str) -> None:
    """Apaga uma palavra cadastrada. GRAVA; apagar o que não existe não faz nada."""
    palavras = palavras_normalizadas(palavra)
    if len(palavras) != 1:
        raise RegraInvalida("Informe uma palavra só.")
    (limpa,) = palavras
    atual = sessao.scalar(select(RegraDoDono).where(RegraDoDono.palavra == limpa))
    if atual is not None:
        sessao.delete(atual)
        sessao.flush()


def totais_por_categoria(sessao: Session, periodo: Periodo) -> dict[str, tuple[int, int]]:
    """Categoria -> (total gasto, quantidade). Fatura do cartão fica de fora, como nos gastos."""
    manuais = carregar_manuais(sessao)
    regras_dono = carregar_regras_do_dono(sessao)
    consulta = (
        select(Transacao.operacao, Transacao.contraparte, func.sum(-Transacao.valor_centavos), func.count())
        .where(*no_periodo(periodo), *gasto_comum())
        .group_by(Transacao.operacao, Transacao.contraparte)
    )
    acumulado: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for operacao, contraparte, soma, quantidade in sessao.execute(consulta):
        item = acumulado[classificar(operacao, contraparte, manuais, regras_dono)]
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


# Palavras genéricas demais para virar regra (aparecem em muitos nomes sem dizer o tipo do gasto).
PALAVRAS_GENERICAS = frozenset({
    "pix", "transf", "transferencia", "compra", "compras", "pagamento", "debito", "credito", "ltda", "eireli",
    "comercio", "servicos", "servico", "brasil", "paulo", "cartao", "parc", "fatura", "paga", "saldo", "tarifa",
    "loja", "lojas", "online", "digital", "grupo", "empresa", "pagto", "agencia", "banco",
})  # fmt: skip
MIN_PALAVRA_SUGERIDA = 4
MAX_NOMES_NA_SUGESTAO = 5


@dataclass(frozen=True)
class SugestaoDeRegra:
    """Uma palavra que poderia virar regra, e os OUTROS nomes que ela passaria a mover de categoria."""

    palavra: str
    categoria: str
    nomes_afetados: tuple[str, ...]  # até MAX_NOMES_NA_SUGESTAO
    total_afetados: int


def sugerir_regra(sessao: Session, nomes_trocados: list[str], categoria: str) -> SugestaoDeRegra | None:
    """Depois de trocar a categoria de um nome, propõe uma palavra-chave para os nomes parecidos. Só LÊ.

    'Parecido' = outro nome que tem a mesma palavra. A palavra vem do nome trocado: a mais longa, com 4 letras ou
    mais, que não seja genérica nem já esteja cadastrada. Só propõe se mudar a categoria de algum outro nome que
    ainda não tem troca manual. Quem aplica a regra é o dono, com confirmação (`adicionar_regra`).
    """
    manuais = carregar_manuais(sessao)
    regras = carregar_regras_do_dono(sessao)
    candidatas: set[str] = set()
    for nome in nomes_trocados:
        candidatas |= {p for p in palavras_normalizadas(nome) if len(p) >= MIN_PALAVRA_SUGERIDA and p.isalpha()}
    candidatas -= PALAVRAS_GENERICAS | set(regras)
    linhas = sessao.execute(select(Transacao.operacao, Transacao.contraparte).distinct()).all()
    for palavra in sorted(candidatas, key=lambda p: (-len(p), p)):
        afetados = set()
        for operacao, contraparte in linhas:
            nome = _nome_do_lancamento(operacao, contraparte)
            if nome in nomes_trocados or nome in manuais or palavra not in palavras_normalizadas(nome):
                continue
            if classificar(operacao, contraparte, manuais, {**regras, palavra: categoria}) != classificar(
                operacao, contraparte, manuais, regras
            ):
                afetados.add(nome)
        if afetados:
            ordenados = tuple(sorted(afetados))
            return SugestaoDeRegra(palavra, categoria, ordenados[:MAX_NOMES_NA_SUGESTAO], len(ordenados))
    return None
