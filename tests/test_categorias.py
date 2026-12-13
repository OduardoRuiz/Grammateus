"""Testes das categorias de despesa. Banco em memória e dados FALSOS."""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from grammateus.modulos.financeiro.esquemas import Periodo
from grammateus.modulos.financeiro.modelos import Conta, Reclassificacao, Transacao
from grammateus.modulos.financeiro.servicos.categorias import (
    CATEGORIAS,
    REGRAS,
    SEM_CATEGORIA,
    CategoriaInvalida,
    NomeNaoEncontrado,
    carregar_manuais,
    classificar,
    gastos_por_categoria,
    reclassificar,
)
from grammateus.modulos.financeiro.servicos.consultas import ConsultaVazia
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas

DEZEMBRO = Periodo(inicio=date(2026, 12, 1), fim=date(2026, 12, 31))
_contador = [0]


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        yield s


def _lanca(sessao, centavos: int, operacao: str, nome: str | None = None, dia: date = date(2026, 12, 5)):
    """Lança uma saída (centavos positivos) ou entrada (negativos)."""
    _contador[0] += 1
    sessao.add(
        Transacao(
            conta_id=1, data=dia, valor_centavos=-centavos, descricao="x",
            operacao=operacao, contraparte=nome, ocorrencia=_contador[0],
        )
    )  # fmt: skip
    sessao.flush()


# ---------- regras ----------


@pytest.mark.parametrize(
    "operacao, nome, esperada",
    [
        ("PIX QRS", "MERCADO BOM", "mercado e alimentação"),
        ("PIX QRS", "AÇAÍ DO ZÉ", "mercado e alimentação"),
        ("PIX TRANSF", "MERCADO BOM", "mercado e alimentação"),  # nome vence a operação
        ("DA", "COMGAS", "contas da casa"),
        ("DA", "ELETROPAULO", "contas da casa"),
        ("REC BILHETE", None, "transporte"),
        ("PAY", "UBER", "transporte"),
        ("PAG BOLETO", "FARMACIA SOL", "saúde"),  # nome vence "boleto"
        ("PAY", "GAMES", "lazer e jogos"),
        ("SEGURO CARTAO", None, "seguros"),
        ("JUROS LIMITE", None, "juros e dívidas"),
        ("IOF", None, "juros e dívidas"),
        ("RENEGOCIACAO ITAU", None, "juros e dívidas"),
        ("LIQUIDA OPERACAO", None, "juros e dívidas"),
        ("FATURA PAGA", None, "fatura do cartão"),
        ("PAG BOLETO", "ACME", "boletos"),
        ("DEV PIX", "FLAVIO", "devoluções"),
        ("PIX TRANSF", "FLAVIO", "transferências"),
        ("PIX QRS", "LOJA XYZ", SEM_CATEGORIA),
        ("OUTRA", None, SEM_CATEGORIA),
        ("PIX QRS", "MERCADORIA", SEM_CATEGORIA),  # palavra inteira, não pedaço
        ("PAY", "LUZIA", SEM_CATEGORIA),  # 'luz' dentro de 'luzia' não conta
    ],
)
def test_regras(operacao, nome, esperada):
    assert classificar(operacao, nome, {}) == esperada


def test_toda_regra_usa_categoria_da_lista_e_toda_categoria_tem_regra():
    categorias_das_regras = [categoria for categoria, _ in REGRAS]
    assert set(categorias_das_regras) == set(CATEGORIAS)
    assert len(categorias_das_regras) == len(set(categorias_das_regras))
    assert SEM_CATEGORIA not in CATEGORIAS
    assert all(chaves and all(p == p.lower() and " " not in p for p in chaves) for _, chaves in REGRAS)


def test_escolha_manual_vale_mais_que_as_regras():
    assert classificar("PIX QRS", "MERCADO BOM", {"MERCADO BOM": "saúde"}) == "saúde"
    assert classificar("PIX QRS", "LOJA XYZ", {"LOJA XYZ": "transporte"}) == "transporte"


def test_escolha_manual_sem_contraparte_usa_a_operacao_como_nome():
    assert classificar("IOF", None, {"IOF": "seguros"}) == "seguros"


def test_escolha_manual_so_vale_para_o_mesmo_nome():
    assert classificar("PIX QRS", "MERCADO LUA", {"MERCADO BOM": "saúde"}) == "mercado e alimentação"
    assert classificar("PIX QRS", "MERCADO BOM", {"PIX QRS": "saúde"}) == "mercado e alimentação"


# ---------- gastos por categoria ----------


def test_gastos_por_categoria_soma_ordena_e_ignora_fatura_e_entradas(sessao):
    _lanca(sessao, 10000, "PIX QRS", "MERCADO BOM")
    _lanca(sessao, 2500, "PAY", "PADARIA SOL")
    _lanca(sessao, 8000, "DA", "COMGAS")
    _lanca(sessao, 700, "IOF")
    _lanca(sessao, 400, "PIX QRS", "LOJA XYZ")
    _lanca(sessao, 50000, "FATURA PAGA")  # fora
    _lanca(sessao, -9999, "DEV PIX", "FLAVIO")  # entrada, fora
    _lanca(sessao, 777, "PIX QRS", "MERCADO BOM", dia=date(2027, 1, 1))  # fora do período
    itens = gastos_por_categoria(sessao, DEZEMBRO)
    assert [(i.categoria, i.total_centavos, i.quantidade) for i in itens] == [
        ("mercado e alimentação", 12500, 2),
        ("contas da casa", 8000, 1),
        ("juros e dívidas", 700, 1),
        (SEM_CATEGORIA, 400, 1),
    ]  # fmt: skip


def test_gastos_por_categoria_junta_nomes_diferentes_da_mesma_categoria(sessao):
    _lanca(sessao, 100, "PIX QRS", "MERCADO BOM")
    _lanca(sessao, 100, "PIX QRS", "MERCADO LUA")
    [item] = gastos_por_categoria(sessao, DEZEMBRO)
    assert (item.total_centavos, item.quantidade) == (200, 2)


def test_quantidade_conta_cada_lancamento_do_mesmo_nome(sessao):
    for _ in range(3):
        _lanca(sessao, 100, "PIX QRS", "MERCADO BOM")
    [item] = gastos_por_categoria(sessao, DEZEMBRO)
    assert (item.total_centavos, item.quantidade) == (300, 3)


def test_desempate_ignora_a_ordem_em_que_o_banco_devolve(sessao):
    _lanca(sessao, 100, "DA", "FARMACIA SOL")  # 'DA' vem antes de 'PIX QRS' no banco...
    _lanca(sessao, 100, "PIX QRS", "MERCADO BOM")  # ...mas 'mercado' vem antes de 'saúde'
    assert [i.categoria for i in gastos_por_categoria(sessao, DEZEMBRO)] == ["mercado e alimentação", "saúde"]


def test_desempate_por_nome_da_categoria(sessao):
    _lanca(sessao, 100, "PIX QRS", "MERCADO BOM")
    _lanca(sessao, 100, "DA", "COMGAS")
    assert [i.categoria for i in gastos_por_categoria(sessao, DEZEMBRO)] == ["contas da casa", "mercado e alimentação"]


def test_sem_dados_lista_vazia(sessao):
    assert gastos_por_categoria(sessao, DEZEMBRO) == []


# ---------- reclassificar ----------


def test_reclassificar_guarda_e_muda_os_totais(sessao):
    _lanca(sessao, 3000, "PIX QRS", "LOJA XYZ")
    alterados = reclassificar(sessao, "loja xyz", "saúde")
    assert alterados == ["LOJA XYZ"]
    assert carregar_manuais(sessao) == {"LOJA XYZ": "saúde"}
    [item] = gastos_por_categoria(sessao, DEZEMBRO)
    assert (item.categoria, item.total_centavos) == ("saúde", 3000)


def test_reclassificar_de_novo_troca_sem_duplicar(sessao):
    _lanca(sessao, 3000, "PIX QRS", "LOJA XYZ")
    reclassificar(sessao, "LOJA XYZ", "saúde")
    reclassificar(sessao, "LOJA XYZ", "transporte")
    assert carregar_manuais(sessao) == {"LOJA XYZ": "transporte"}
    assert len(sessao.scalars(select(Reclassificacao)).all()) == 1


def test_reclassificar_vale_para_lancamentos_de_qualquer_data(sessao):
    _lanca(sessao, 100, "PIX QRS", "LOJA XYZ", dia=date(2026, 1, 5))
    _lanca(sessao, 200, "PIX QRS", "LOJA XYZ", dia=date(2026, 12, 5))
    reclassificar(sessao, "LOJA XYZ", "saúde")
    assert gastos_por_categoria(sessao, DEZEMBRO)[0].categoria == "saúde"
    jan = Periodo(inicio=date(2026, 1, 1), fim=date(2026, 1, 31))
    assert gastos_por_categoria(sessao, jan)[0].categoria == "saúde"


def test_reclassificar_casa_por_palavras_sem_acento_e_pega_todos_os_iguais(sessao):
    _lanca(sessao, 100, "PIX QRS", "AÇAÍ DO ZÉ")
    _lanca(sessao, 100, "PIX QRS", "ACAI DO ZE")
    assert reclassificar(sessao, "acai do ze", "lazer e jogos") == ["ACAI DO ZE", "AÇAÍ DO ZÉ"]


def test_reclassificar_nao_casa_pedaco_do_nome(sessao):
    _lanca(sessao, 100, "PIX QRS", "MERCADO BOM")
    with pytest.raises(NomeNaoEncontrado):
        reclassificar(sessao, "mercado", "saúde")
    assert carregar_manuais(sessao) == {}


def test_reclassificar_sem_contraparte_usa_a_operacao(sessao):
    _lanca(sessao, 700, "IOF")
    assert reclassificar(sessao, "iof", "seguros") == ["IOF"]


def test_reclassificar_erros_nao_gravam_nada(sessao):
    _lanca(sessao, 100, "PIX QRS", "LOJA XYZ")
    with pytest.raises(CategoriaInvalida):
        reclassificar(sessao, "LOJA XYZ", "categoria inventada")
    with pytest.raises(CategoriaInvalida):
        reclassificar(sessao, "LOJA XYZ", SEM_CATEGORIA)
    with pytest.raises(ConsultaVazia):
        reclassificar(sessao, "   ", "saúde")
    with pytest.raises(NomeNaoEncontrado):
        reclassificar(sessao, "ninguem", "saúde")
    assert carregar_manuais(sessao) == {}


def test_banco_recusa_nome_repetido(sessao):
    sessao.add(Reclassificacao(nome="A", categoria="saúde"))
    sessao.flush()
    sessao.add(Reclassificacao(nome="A", categoria="seguros"))
    with pytest.raises(IntegrityError):
        sessao.flush()
