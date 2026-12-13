"""Testes da comparação com meses anteriores. Banco em memória e dados FALSOS.

Cenário (valores em centavos), hoje = 15/12/2026. Para cada mês anterior, a parte até o dia 15:
  set: MERCADO BOM 20000 (d3), COMGAS 8000 (d5), FATURA 40000 (d12), LOJA X 3000 (d20, fora do dia 15)
  out: MERCADO BOM 22000 (d4), COMGAS 8000 (d5), FATURA 50000 (d12)
  nov: MERCADO BOM 18000 (d4) + 5000 (d25, fora do dia 15), COMGAS 8000 (d5), FATURA 60000 (d12)
  dez (atual, até dia 15): MERCADO BOM 70000 (d3), COMGAS 8000 (d5), FATURA 60000 (d12)
"""

from datetime import date

import pytest

from grammateus.modulos.financeiro.modelos import Conta, Transacao
from grammateus.modulos.financeiro.servicos.categorias import reclassificar
from grammateus.modulos.financeiro.servicos.comparativos import (
    _acima_do_normal,
    comparar_mes,
    variacao_percentual,
)
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas

HOJE = date(2026, 12, 15)
_contador = [0]


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        yield s


def _lanca(sessao, mes: int, dia: int, centavos: int, operacao: str, nome: str | None = None):
    _contador[0] += 1
    sessao.add(
        Transacao(
            conta_id=1, data=date(2026, mes, dia), valor_centavos=-centavos, descricao="x",
            operacao=operacao, contraparte=nome, ocorrencia=_contador[0],
        )
    )  # fmt: skip
    sessao.flush()


@pytest.fixture
def cenario(sessao):
    _lanca(sessao, 9, 3, 20000, "PIX QRS", "MERCADO BOM")
    _lanca(sessao, 9, 5, 8000, "DA", "COMGAS")
    _lanca(sessao, 9, 12, 40000, "FATURA PAGA")
    _lanca(sessao, 9, 20, 3000, "PIX QRS", "LOJA X")
    _lanca(sessao, 10, 4, 22000, "PIX QRS", "MERCADO BOM")
    _lanca(sessao, 10, 5, 8000, "DA", "COMGAS")
    _lanca(sessao, 10, 12, 50000, "FATURA PAGA")
    _lanca(sessao, 11, 4, 18000, "PIX QRS", "MERCADO BOM")
    _lanca(sessao, 11, 25, 5000, "PIX QRS", "MERCADO BOM")
    _lanca(sessao, 11, 5, 8000, "DA", "COMGAS")
    _lanca(sessao, 11, 12, 60000, "FATURA PAGA")
    _lanca(sessao, 12, 3, 70000, "PIX QRS", "MERCADO BOM")
    _lanca(sessao, 12, 5, 8000, "DA", "COMGAS")
    _lanca(sessao, 12, 12, 60000, "FATURA PAGA")


def _cat(comparacao, nome):
    return next(c for c in comparacao.categorias if c.categoria == nome)


# ---------- variação e limiar ----------


@pytest.mark.parametrize(
    "atual, base, esperado",
    [(150, 100, 50), (50, 100, -50), (100, 100, 0), (1, 3, -67), (101, 200, -50), (201, 200, 1),
     (0, 100, -100), (500, 100, 400), (5, 0, None), (0, 0, None)],
)  # fmt: skip
def test_variacao_percentual(atual, base, esperado):
    assert variacao_percentual(atual, base) == esperado


@pytest.mark.parametrize(
    "atual, media, esperado",
    [
        (30000, 20000, True),  # exatamente 150% e +R$ 100
        (29999, 20000, False),  # um centavo abaixo de 150%
        (7000, 2000, True),  # +R$ 50 exatos, muito acima de 150%
        (6999, 2000, False),  # falta 1 centavo para o piso de R$ 50
        (15000, 10000, True),  # 150% e +R$ 50 exatos
        (14999, 10000, False),
        (5000, 0, False),  # sem média não há o que comparar
        (0, 0, False),
        (0, 10000, False),
    ],
)
def test_limiar_de_acima_do_normal(atual, media, esperado):
    assert _acima_do_normal(atual, media) is esperado


# ---------- mês em andamento ----------


def test_mes_em_andamento_compara_so_ate_o_mesmo_dia(sessao, cenario):
    c = comparar_mes(sessao, 2026, 12, HOJE)
    assert (c.mes.inicio, c.mes.fim) == (date(2026, 12, 1), date(2026, 12, 31))
    assert (c.atual.janela.inicio, c.atual.janela.fim) == (date(2026, 12, 1), date(2026, 12, 15))
    assert (c.atual.gastos_centavos, c.atual.fatura_centavos, c.atual.saiu_total_centavos) == (78000, 60000, 138000)
    assert [(a.janela.inicio.month, a.janela.fim.day, a.saiu_total_centavos) for a in c.anteriores] == [
        (11, 15, 86000), (10, 15, 80000), (9, 15, 68000),
    ]  # fmt: skip
    assert c.media_saiu_total_centavos == 78000
    assert c.variacao_percentual == 77


def test_categorias_do_mes_em_andamento(sessao, cenario):
    c = comparar_mes(sessao, 2026, 12, HOJE)
    assert [x.categoria for x in c.categorias] == ["mercado e alimentação", "contas da casa"]
    mercado = _cat(c, "mercado e alimentação")
    assert (mercado.atual_centavos, mercado.media_anterior_centavos) == (70000, 20000)
    assert mercado.variacao_percentual == 250 and mercado.acima_do_normal is True
    casa = _cat(c, "contas da casa")
    assert (casa.atual_centavos, casa.media_anterior_centavos, casa.variacao_percentual) == (8000, 8000, 0)
    assert casa.acima_do_normal is False


def test_no_primeiro_dia_do_mes_compara_so_o_dia_um(sessao, cenario):
    _lanca(sessao, 12, 1, 1000, "PIX QRS", "LOJA X")
    _lanca(sessao, 11, 1, 400, "PIX QRS", "LOJA X")
    c = comparar_mes(sessao, 2026, 12, date(2026, 12, 1))
    assert (c.atual.janela.inicio, c.atual.janela.fim) == (date(2026, 12, 1), date(2026, 12, 1))
    assert c.atual.saiu_total_centavos == 1000  # o resto de dezembro está "no futuro"
    assert c.anteriores[0].janela.fim == date(2026, 11, 1)
    assert c.anteriores[0].saiu_total_centavos == 400


def test_no_ultimo_dia_do_mes_ainda_e_mes_em_andamento(sessao):
    _lanca(sessao, 1, 10, 100, "PIX QRS", "LOJA X")
    _lanca(sessao, 1, 30, 900, "PIX QRS", "LOJA X")  # depois do dia 28: fica de fora
    _lanca(sessao, 2, 28, 500, "PIX QRS", "LOJA X")
    c = comparar_mes(sessao, 2026, 2, date(2026, 2, 28))
    assert (c.atual.janela.fim, c.anteriores[0].janela.fim) == (date(2026, 2, 28), date(2026, 1, 28))
    assert c.media_saiu_total_centavos == 100


def test_janela_do_mes_curto_nao_passa_do_ultimo_dia(sessao):
    _lanca(sessao, 1, 10, 100, "PIX QRS", "LOJA X")
    _lanca(sessao, 2, 28, 500, "PIX QRS", "LOJA X")
    _lanca(sessao, 3, 31, 900, "PIX QRS", "LOJA X")
    c = comparar_mes(sessao, 2026, 3, date(2026, 3, 31))
    assert [(a.janela.inicio.month, a.janela.fim.day) for a in c.anteriores] == [(2, 28), (1, 31)]
    assert c.media_saiu_total_centavos == 300  # (500 + 100) / 2


# ---------- mês fechado ----------


def test_mes_passado_compara_o_mes_inteiro_e_ignora_mes_sem_dados(sessao, cenario):
    c = comparar_mes(sessao, 2026, 11, HOJE)
    assert c.atual.janela.fim == date(2026, 11, 30)
    assert c.atual.saiu_total_centavos == 31000 + 60000
    # agosto não tem lançamentos: fica de fora; sobram outubro e setembro, inteiros
    assert [(a.janela.inicio.month, a.saiu_total_centavos) for a in c.anteriores] == [(10, 80000), (9, 71000)]
    assert c.media_saiu_total_centavos == (80000 + 71000) // 2
    assert c.variacao_percentual == 21


def test_categoria_que_sumiu_aparece_com_zero_e_menos_cem_por_cento(sessao, cenario):
    c = comparar_mes(sessao, 2026, 11, HOJE)
    assert [x.categoria for x in c.categorias] == ["mercado e alimentação", "contas da casa", "sem categoria"]
    sem = _cat(c, "sem categoria")
    assert (sem.atual_centavos, sem.media_anterior_centavos, sem.variacao_percentual) == (0, 1500, -100)
    mercado = _cat(c, "mercado e alimentação")
    assert (mercado.atual_centavos, mercado.media_anterior_centavos, mercado.variacao_percentual) == (23000, 21000, 10)
    assert mercado.acima_do_normal is False


# ---------- sem histórico e outros ----------


def test_sem_historico_nao_compara_nem_marca_nada(sessao):
    _lanca(sessao, 12, 3, 70000, "PIX QRS", "MERCADO BOM")
    c = comparar_mes(sessao, 2026, 12, HOJE)
    assert (c.anteriores, c.media_saiu_total_centavos, c.variacao_percentual) == ([], None, None)
    [mercado] = c.categorias
    assert (mercado.atual_centavos, mercado.media_anterior_centavos) == (70000, 0)
    assert (mercado.variacao_percentual, mercado.acima_do_normal) == (None, False)


def test_banco_vazio(sessao):
    c = comparar_mes(sessao, 2026, 12, HOJE)
    assert (c.atual.saiu_total_centavos, c.categorias, c.media_saiu_total_centavos) == (0, [], None)


def test_mes_futuro_compara_o_mes_inteiro(sessao, cenario):
    c = comparar_mes(sessao, 2027, 1, HOJE)
    assert c.atual.saiu_total_centavos == 0
    assert c.atual.janela.fim == date(2027, 1, 31)
    assert [a.janela.inicio.month for a in c.anteriores] == [12, 11, 10]


def test_media_usa_a_categoria_escolhida_a_mao(sessao, cenario):
    reclassificar(sessao, "mercado bom", "saúde")
    c = comparar_mes(sessao, 2026, 12, HOJE)
    assert _cat(c, "saúde").media_anterior_centavos == 20000
    assert all(x.categoria != "mercado e alimentação" for x in c.categorias)
