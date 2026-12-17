"""Testes das consultas de gastos. Banco em memória e dados FALSOS."""

from datetime import date

import pytest

from grammateus.modulos.financeiro.esquemas import Periodo
from grammateus.modulos.financeiro.modelos import Conta, Transacao
from grammateus.modulos.financeiro.servicos.consultas import (
    ConsultaVazia,
    LimiteInvalido,
    PeriodoInvalido,
    gastos_com,
    maiores_contrapartes,
    maiores_gastos,
    periodo_do_mes,
    resumo_do_periodo,
)
from grammateus.modulos.financeiro.servicos.formato import formatar_reais
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas

DEZEMBRO = Periodo(inicio=date(2026, 12, 1), fim=date(2026, 12, 31))


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        yield s


def _lanca(sessao, dia: date, centavos: int, operacao="OUTRA", contraparte=None, descricao="x"):
    sessao.add(
        Transacao(
            conta_id=1, data=dia, valor_centavos=centavos, descricao=descricao,
            operacao=operacao, contraparte=contraparte, ocorrencia=_lanca.n,
        )
    )  # fmt: skip
    _lanca.n += 1
    sessao.flush()


_lanca.n = 0


@pytest.fixture
def com_dados(sessao):
    d = lambda dia: date(2026, 12, dia)  # noqa: E731
    _lanca(sessao, d(1), -10000, "PIX TRANSF", "FLAVIO")  # primeiro dia do período
    _lanca(sessao, d(5), -2500, "PIX TRANSF", "FLAVIO")
    _lanca(sessao, d(8), -8000, "DA", "COMGAS")
    _lanca(sessao, d(10), -30000, "PIX QRS", "MERCADO BOM")
    _lanca(sessao, d(12), -1500, "PAY", "AÇAÍ DO ZÉ")
    _lanca(sessao, d(31), -500, "PAY", "MERCADO BOM")  # último dia do período
    _lanca(sessao, d(15), -50000, "FATURA PAGA", None)
    _lanca(sessao, d(20), 200000, "OUTRA", None)  # entrada
    _lanca(sessao, d(11), -700, "IOF", None)  # gasto sem nome
    _lanca(sessao, date(2026, 11, 30), -99999, "PIX TRANSF", "FLAVIO")  # fora (antes)
    _lanca(sessao, date(2027, 1, 1), -88888, "PIX TRANSF", "FLAVIO")  # fora (depois)


# ---------- formato e período ----------


@pytest.mark.parametrize(
    "centavos, texto",
    [(0, "R$ 0,00"), (5, "R$ 0,05"), (123456, "R$ 1.234,56"), (-7002, "-R$ 70,02"),
     (100000000, "R$ 1.000.000,00"), (100, "R$ 1,00")],
)  # fmt: skip
def test_formatar_reais(centavos, texto):
    assert formatar_reais(centavos) == texto


def test_periodo_do_mes():
    assert periodo_do_mes(2026, 12) == DEZEMBRO
    assert periodo_do_mes(2028, 2).fim == date(2028, 2, 29)  # bissexto
    assert periodo_do_mes(2026, 2).fim == date(2026, 2, 28)


@pytest.mark.parametrize("ano, mes", [(2026, 0), (2026, 13), (0, 1), (10000, 1)])
def test_periodo_do_mes_invalido(ano, mes):
    with pytest.raises(PeriodoInvalido):
        periodo_do_mes(ano, mes)


def test_periodo_recusa_fim_antes_do_inicio_e_aceita_um_dia():
    with pytest.raises(ValueError):
        Periodo(inicio=date(2026, 12, 2), fim=date(2026, 12, 1))
    assert Periodo(inicio=date(2026, 12, 1), fim=date(2026, 12, 1))


# ---------- resumo ----------


def test_resumo_separa_gastos_fatura_e_entradas(sessao, com_dados):
    r = resumo_do_periodo(sessao, DEZEMBRO)
    assert r.gastos_centavos == 10000 + 2500 + 8000 + 30000 + 1500 + 500 + 700
    assert r.fatura_paga_centavos == 50000
    assert r.saiu_total_centavos == r.gastos_centavos + 50000
    assert r.entradas_centavos == 200000


def test_resumo_sem_dados_e_zero(sessao):
    r = resumo_do_periodo(sessao, DEZEMBRO)
    assert (r.gastos_centavos, r.fatura_paga_centavos, r.saiu_total_centavos, r.entradas_centavos) == (0, 0, 0, 0)


def test_resumo_estorno_da_fatura_entra_como_entrada_nao_como_gasto(sessao):
    _lanca(sessao, date(2026, 12, 2), 3000, "FATURA PAGA", None)
    r = resumo_do_periodo(sessao, DEZEMBRO)
    assert (r.gastos_centavos, r.fatura_paga_centavos, r.entradas_centavos) == (0, 0, 3000)


def test_resumo_inclui_primeiro_e_ultimo_dia_e_exclui_vizinhos(sessao):
    _lanca(sessao, date(2026, 11, 30), -100)
    _lanca(sessao, date(2026, 12, 1), -200)
    _lanca(sessao, date(2026, 12, 31), -400)
    _lanca(sessao, date(2027, 1, 1), -800)
    assert resumo_do_periodo(sessao, DEZEMBRO).gastos_centavos == 600


# ---------- maiores gastos ----------


def test_maiores_gastos_em_ordem_sem_fatura_e_sem_entrada(sessao, com_dados):
    linhas = maiores_gastos(sessao, DEZEMBRO, limite=3)
    assert [(g.valor_centavos, g.contraparte) for g in linhas] == [
        (30000, "MERCADO BOM"), (10000, "FLAVIO"), (8000, "COMGAS"),
    ]  # fmt: skip
    assert all(g.operacao != "FATURA PAGA" for g in maiores_gastos(sessao, DEZEMBRO, 50))


def test_maiores_gastos_empate_desempata_por_data(sessao):
    _lanca(sessao, date(2026, 12, 9), -100, descricao="b")
    _lanca(sessao, date(2026, 12, 3), -100, descricao="a")
    assert [g.descricao for g in maiores_gastos(sessao, DEZEMBRO)] == ["a", "b"]


def test_maiores_gastos_limite_padrao_e_limites_invalidos(sessao, com_dados):
    assert len(maiores_gastos(sessao, DEZEMBRO)) == 5
    assert len(maiores_gastos(sessao, DEZEMBRO, limite=1)) == 1
    for ruim in (0, -1, 51):
        with pytest.raises(LimiteInvalido):
            maiores_gastos(sessao, DEZEMBRO, limite=ruim)
    maiores_gastos(sessao, DEZEMBRO, limite=50)  # o máximo vale


# ---------- com quem mais gastei ----------


def test_maiores_contrapartes_soma_por_nome(sessao, com_dados):
    nomes = maiores_contrapartes(sessao, DEZEMBRO)
    assert [(n.nome, n.total_centavos, n.quantidade) for n in nomes] == [
        ("MERCADO BOM", 30500, 2), ("FLAVIO", 12500, 2), ("COMGAS", 8000, 1), ("AÇAÍ DO ZÉ", 1500, 1),
    ]  # fmt: skip


def test_maiores_contrapartes_limite_e_empate_alfabetico(sessao):
    _lanca(sessao, date(2026, 12, 2), -100, contraparte="BETO")
    _lanca(sessao, date(2026, 12, 2), -100, contraparte="ANA")
    _lanca(sessao, date(2026, 12, 2), -50, contraparte="CIDA")
    assert [n.nome for n in maiores_contrapartes(sessao, DEZEMBRO, limite=2)] == ["ANA", "BETO"]
    with pytest.raises(LimiteInvalido):
        maiores_contrapartes(sessao, DEZEMBRO, limite=0)


# ---------- gastos com alguém ----------


def test_gastos_com_nome_exato_ignora_maiusculas_e_periodo(sessao, com_dados):
    r = gastos_com(sessao, "flavio", DEZEMBRO)
    assert (r.total_centavos, r.quantidade) == (12500, 2)
    assert [n.nome for n in r.nomes] == ["FLAVIO"]


def test_gastos_com_casa_por_palavra_e_ignora_acento(sessao, com_dados):
    assert gastos_com(sessao, "mercado", DEZEMBRO).total_centavos == 30500
    assert gastos_com(sessao, "acai ze", DEZEMBRO).total_centavos == 1500
    assert gastos_com(sessao, "AÇAÍ", DEZEMBRO).total_centavos == 1500


def test_gastos_com_nao_casa_pedaco_de_palavra(sessao):
    _lanca(sessao, date(2026, 12, 2), -100, contraparte="ANALU")
    _lanca(sessao, date(2026, 12, 2), -200, contraparte="ANA PAULA")
    r = gastos_com(sessao, "ana", DEZEMBRO)
    assert [n.nome for n in r.nomes] == ["ANA PAULA"] and r.total_centavos == 200


def test_gastos_com_exige_todas_as_palavras(sessao):
    _lanca(sessao, date(2026, 12, 2), -100, contraparte="MERCADO BOM")
    _lanca(sessao, date(2026, 12, 2), -300, contraparte="MERCADO LUA")
    assert gastos_com(sessao, "mercado bom", DEZEMBRO).total_centavos == 100
    assert gastos_com(sessao, "bom mercado", DEZEMBRO).total_centavos == 100  # ordem não importa
    assert gastos_com(sessao, "mercado", DEZEMBRO).total_centavos == 400


def test_gastos_com_lista_cada_nome_encontrado(sessao):
    _lanca(sessao, date(2026, 12, 2), -100, contraparte="MERCADO BOM")
    _lanca(sessao, date(2026, 12, 2), -300, contraparte="MERCADO LUA")
    r = gastos_com(sessao, "mercado", DEZEMBRO)
    assert [(n.nome, n.total_centavos) for n in r.nomes] == [("MERCADO LUA", 300), ("MERCADO BOM", 100)]
    assert r.quantidade == 2


def test_gastos_com_corta_a_lista_em_dez_nomes_mas_soma_todos(sessao):
    for i in range(12):
        _lanca(sessao, date(2026, 12, 2), -100, contraparte=f"LOJA {i}")
    r = gastos_com(sessao, "loja", DEZEMBRO)
    assert len(r.nomes) == 10
    assert (r.total_centavos, r.quantidade) == (1200, 12)


def test_gastos_com_sem_resultado_devolve_zero(sessao, com_dados):
    r = gastos_com(sessao, "ninguem", DEZEMBRO)
    assert (r.total_centavos, r.quantidade, r.nomes) == (0, 0, [])


def test_gastos_com_numeros_no_nome_contam(sessao):
    _lanca(sessao, date(2026, 12, 2), -100, contraparte="FARMACIA 24H")
    _lanca(sessao, date(2026, 12, 2), -300, contraparte="FARMACIA 12H")
    assert gastos_com(sessao, "farmacia 24h", DEZEMBRO).total_centavos == 100
    assert gastos_com(sessao, "24", DEZEMBRO).total_centavos == 0  # '24' não é palavra de '24H'


def test_ordenar_desempata_por_nome_independente_da_ordem_de_entrada():
    from grammateus.modulos.financeiro.esquemas import NomeTotal
    from grammateus.modulos.financeiro.servicos.consultas import _ordenar

    nomes = [NomeTotal(nome=n, total_centavos=100, quantidade=1) for n in ("CIDA", "ANA", "BETO")]
    assert [n.nome for n in _ordenar(nomes)] == ["ANA", "BETO", "CIDA"]


def test_gastos_com_nao_conta_entrada_nem_fatura(sessao):
    _lanca(sessao, date(2026, 12, 2), 5000, "PIX TRANSF", "FLAVIO")
    _lanca(sessao, date(2026, 12, 2), -7000, "FATURA PAGA", "FLAVIO")
    assert gastos_com(sessao, "flavio", DEZEMBRO).total_centavos == 0


@pytest.mark.parametrize("quem", ["", "   ", "!!!", "...-"])
def test_gastos_com_consulta_vazia_recusa(sessao, quem):
    with pytest.raises(ConsultaVazia):
        gastos_com(sessao, quem, DEZEMBRO)


# ---------- lançamentos de valor zero e padrões ----------


def test_lancamento_de_valor_zero_nao_conta_como_gasto_nem_como_entrada(sessao):
    from grammateus.modulos.financeiro.servicos.consultas import gastos_por_dia

    _lanca(sessao, date(2026, 12, 3), 0, "OUTRA", "LOJA ZERO")
    _lanca(sessao, date(2026, 12, 4), -1000, "OUTRA", "LOJA BOA")
    assert gastos_com(sessao, "loja", DEZEMBRO).quantidade == 1  # só a de valor negativo
    assert [(d.data, d.total_centavos) for d in gastos_por_dia(sessao, DEZEMBRO)] == [(date(2026, 12, 4), 1000)]
    assert [n.nome for n in maiores_contrapartes(sessao, DEZEMBRO)] == ["LOJA BOA"]


def test_maiores_contrapartes_mostra_5_por_padrao(sessao):
    for i in range(8):
        _lanca(sessao, date(2026, 12, 2), -1000 - i, "OUTRA", f"LOJA {chr(65 + i)}")
    assert len(maiores_contrapartes(sessao, DEZEMBRO)) == 5
