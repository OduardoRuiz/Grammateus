"""A FATURA PAGA some do total nos meses em que as compras do cartão foram importadas. Dados FALSOS."""

from datetime import date

import pytest

from grammateus.modulos.financeiro.esquemas import Periodo
from grammateus.modulos.financeiro.modelos import TIPO_CARTAO, TIPO_CONTA, Conta, Transacao
from grammateus.modulos.financeiro.servicos.consultas import (
    mes_tem_cartao,
    periodo_do_mes,
    resumo_do_periodo,
)
from grammateus.modulos.financeiro.servicos.orcamento import situacao_do_mes
from grammateus.modulos.financeiro.servicos.recorrentes import detectar_fixos
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add_all([Conta(rotulo="conta_itau", tipo=TIPO_CONTA), Conta(rotulo="cartao_itau", tipo=TIPO_CARTAO)])
        s.flush()
        yield s


def _lanca(sessao, rotulo: str, dia: date, centavos: int, operacao: str, contraparte: str | None = None):
    conta = sessao.query(Conta).filter_by(rotulo=rotulo).one()
    n = sessao.query(Transacao).count()
    sessao.add(
        Transacao(
            conta_id=conta.id, data=dia, valor_centavos=centavos, descricao=f"linha {n}",
            operacao=operacao, contraparte=contraparte, ocorrencia=n + 1,
        )
    )  # fmt: skip
    sessao.flush()


def _fatura(sessao, dia: date, centavos: int = -50000):
    _lanca(sessao, "conta_itau", dia, centavos, "FATURA PAGA")


def _compra(sessao, dia: date, centavos: int = -10000, loja: str = "LOJA X"):
    _lanca(sessao, "cartao_itau", dia, centavos, "COMPRA CARTAO", loja)


def _resumo(sessao, ano: int, mes: int):
    return resumo_do_periodo(sessao, periodo_do_mes(ano, mes))


# ---------- no total do mês ----------


def test_sem_compras_do_cartao_a_fatura_continua_contando(sessao):
    _fatura(sessao, date(2026, 9, 14))
    _lanca(sessao, "conta_itau", date(2026, 9, 3), -2000, "PIX QRS", "MERCADO")
    r = _resumo(sessao, 2026, 9)
    assert (r.gastos_centavos, r.fatura_paga_centavos, r.saiu_total_centavos) == (2000, 50000, 52000)
    assert r.fatura_ja_detalhada_centavos == 0


def test_com_compras_do_cartao_a_fatura_sai_do_total(sessao):
    _fatura(sessao, date(2026, 9, 14))
    _compra(sessao, date(2026, 9, 1), -10000)
    _compra(sessao, date(2026, 8, 20), -5000)  # de outro mês: vai para agosto
    r = _resumo(sessao, 2026, 9)
    assert (r.gastos_centavos, r.fatura_paga_centavos, r.saiu_total_centavos) == (10000, 0, 10000)
    assert r.fatura_ja_detalhada_centavos == 50000


def test_decide_por_mes_cartao_em_setembro_nao_esconde_a_fatura_de_outubro(sessao):
    _compra(sessao, date(2026, 9, 20))
    _fatura(sessao, date(2026, 10, 14))
    r = _resumo(sessao, 2026, 10)
    assert (r.fatura_paga_centavos, r.fatura_ja_detalhada_centavos) == (50000, 0)


def test_limites_do_mes_ultimo_e_primeiro_dia(sessao):
    _compra(sessao, date(2026, 9, 30))  # último dia de setembro
    _fatura(sessao, date(2026, 9, 1))  # primeiro dia de setembro: esconde
    _fatura(sessao, date(2026, 10, 1))  # primeiro dia de outubro: não esconde
    _fatura(sessao, date(2026, 8, 31), -7000)  # último dia de agosto: não esconde
    assert _resumo(sessao, 2026, 9).fatura_ja_detalhada_centavos == 50000
    assert _resumo(sessao, 2026, 10).fatura_paga_centavos == 50000
    assert _resumo(sessao, 2026, 8).fatura_paga_centavos == 7000


def test_mesmo_mes_de_anos_diferentes_nao_se_confunde(sessao):
    _compra(sessao, date(2025, 9, 10))
    _fatura(sessao, date(2026, 9, 14))
    assert _resumo(sessao, 2026, 9).fatura_paga_centavos == 50000


def test_so_conta_compra_de_conta_do_tipo_cartao(sessao):
    _lanca(sessao, "conta_itau", date(2026, 9, 5), -1000, "COMPRA CARTAO", "LOJA X")  # na conta, não no cartão
    _fatura(sessao, date(2026, 9, 14))
    assert _resumo(sessao, 2026, 9).fatura_paga_centavos == 50000


def test_periodo_que_cruza_meses_decide_linha_a_linha(sessao):
    _fatura(sessao, date(2026, 8, 14), -30000)  # agosto sem cartão: conta
    _fatura(sessao, date(2026, 9, 14), -50000)  # setembro com cartão: esconde
    _compra(sessao, date(2026, 9, 2))
    r = resumo_do_periodo(sessao, Periodo(inicio=date(2026, 8, 10), fim=date(2026, 9, 20)))
    assert (r.fatura_paga_centavos, r.fatura_ja_detalhada_centavos) == (30000, 50000)


def test_compra_depois_da_janela_do_periodo_ainda_esconde_a_fatura_do_mes(sessao):
    _fatura(sessao, date(2026, 9, 5))
    _compra(sessao, date(2026, 9, 25))  # fora da janela 1 a 10, mas no mesmo mês
    r = resumo_do_periodo(sessao, Periodo(inicio=date(2026, 9, 1), fim=date(2026, 9, 10)))
    assert (r.fatura_paga_centavos, r.fatura_ja_detalhada_centavos) == (0, 50000)


def test_so_a_fatura_sai_o_resto_do_mes_continua(sessao):
    _compra(sessao, date(2026, 9, 2), -3000)
    _lanca(sessao, "conta_itau", date(2026, 9, 3), -4000, "PIX QRS", "MERCADO")
    _fatura(sessao, date(2026, 9, 14))
    assert _resumo(sessao, 2026, 9).saiu_total_centavos == 7000


# ---------- entradas ----------


def test_estorno_do_cartao_nao_e_entrada_mas_devolucao_de_pix_e(sessao):
    _lanca(sessao, "cartao_itau", date(2026, 9, 5), 968, "DEV CARTAO", "ESTORNO LOJA")
    _lanca(sessao, "conta_itau", date(2026, 9, 6), 1500, "DEV PIX", "FLAVIO")
    _lanca(sessao, "conta_itau", date(2026, 9, 7), 100000, "OUTRA")
    assert _resumo(sessao, 2026, 9).entradas_centavos == 101500


# ---------- mes_tem_cartao ----------


def test_mes_tem_cartao(sessao):
    _compra(sessao, date(2026, 9, 10))
    _lanca(sessao, "conta_itau", date(2026, 10, 10), -100, "OUTRA")
    assert [mes_tem_cartao(sessao, 2026, m) for m in (8, 9, 10)] == [False, True, False]


def test_mes_tem_cartao_conta_o_primeiro_e_o_ultimo_dia(sessao):
    _compra(sessao, date(2026, 9, 1))
    _compra(sessao, date(2026, 11, 30))
    assert [mes_tem_cartao(sessao, 2026, m) for m in (8, 9, 10, 11, 12)] == [False, True, False, True, False]


# ---------- mentor: gastos fixos e quanto posso gastar ----------

HOJE = date(2026, 12, 15)


def _faturas(sessao, meses: tuple[int, ...], centavos: int = -50000):
    for mes in meses:
        _fatura(sessao, date(2026, mes, 10), centavos)


def test_fatura_e_fixo_quando_nao_ha_detalhe_do_cartao(sessao):
    _faturas(sessao, (9, 10, 11))
    assert [f.nome for f in detectar_fixos(sessao, HOJE)] == ["FATURA PAGA"]


def test_fatura_nao_e_fixo_se_os_3_meses_tem_detalhe_do_cartao(sessao):
    _faturas(sessao, (9, 10, 11))
    for mes in (9, 10, 11):
        _compra(sessao, date(2026, mes, 2))
    assert [f.nome for f in detectar_fixos(sessao, HOJE)] == ["LOJA X"]  # a loja repetida é fixa; a fatura não


def test_fatura_com_detalhe_so_em_parte_dos_meses_nao_e_fixo(sessao):
    _faturas(sessao, (9, 10, 11))
    _compra(sessao, date(2026, 10, 2))  # outubro escondido: restam só 2 meses de fatura
    assert detectar_fixos(sessao, HOJE) == []


def test_fatura_nao_e_fixo_pendente_se_o_mes_atual_ja_tem_o_cartao(sessao):
    _faturas(sessao, (9, 10, 11))  # sem detalhe nesses meses: era fixo...
    _compra(sessao, date(2026, 12, 2))  # ...mas dezembro já tem as compras do cartão
    assert detectar_fixos(sessao, HOJE) == []


def test_outros_fixos_continuam_quando_o_mes_atual_tem_cartao(sessao):
    _faturas(sessao, (9, 10, 11))
    for mes in (9, 10, 11):
        _lanca(sessao, "conta_itau", date(2026, mes, 7), -9000, "PIX QRS", "COMGAS")
    _compra(sessao, date(2026, 12, 2))
    assert [f.nome for f in detectar_fixos(sessao, HOJE)] == ["COMGAS"]


def test_compra_recorrente_do_cartao_vira_fixo(sessao):
    for mes in (9, 10, 11):
        _compra(sessao, date(2026, mes, 5), -3190, "SPOTIFY")
    [fixo] = detectar_fixos(sessao, HOJE)
    assert (fixo.nome, fixo.valor_esperado_centavos, fixo.pendente) == ("SPOTIFY", 3190, True)


def test_mentor_nao_soma_a_fatura_pendente_por_cima_das_compras_do_cartao(sessao):
    _faturas(sessao, (9, 10, 11))
    _compra(sessao, date(2026, 12, 2), -20000)
    s = situacao_do_mes(sessao, 400000, HOJE)
    assert (s.gasto_ate_hoje_centavos, s.fixos_pendentes_centavos, s.restante_centavos) == (20000, 0, 380000)
