"""Saldo, conciliação, lançamentos manuais e extrato com saldo corrido. Banco em memória, dados FALSOS."""

from datetime import date, timedelta

import pytest

from grammateus.modulos.financeiro.modelos import (
    Conciliacao,
    Conta,
    LancamentoManual,
    SaldoDoBanco,
    Transacao,
)
from grammateus.modulos.financeiro.servicos import saldos
from grammateus.modulos.financeiro.servicos.saldos import (
    AberturaNaoDefinida,
    ConciliacaoMudou,
    ContaNaoEncontrada,
    LancamentoNaoEncontrado,
    PeriodoConciliado,
    SaldoInvalido,
    SemConciliacao,
)
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas

HOJE = date(2026, 12, 15)
ABERTURA = date(2026, 12, 1)
CONTA = "conta_itau"
_n = [0]


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo=CONTA, tipo="conta"))
        s.add(Conta(rotulo="cartao_itau", tipo="cartao"))
        s.flush()
        yield s


def _t(sessao, dia, centavos, descricao="X", conta_id=1):
    _n[0] += 1
    sessao.add(Transacao(conta_id=conta_id, data=dia, valor_centavos=centavos, descricao=descricao,
                         operacao="PIX QRS", ocorrencia=_n[0]))  # fmt: skip
    sessao.flush()


def _aberta(sessao, saldo=100000):
    saldos.definir_abertura(sessao, CONTA, ABERTURA, saldo, HOJE)


# ---------------- abertura e saldo ----------------


def test_sem_abertura_nao_ha_saldo(sessao):
    assert saldos.saldo_em(sessao, CONTA, HOJE) is None
    assert saldos.saldo_total_em(sessao, HOJE) is None
    assert saldos.situacao(sessao, saldos.contas_correntes(sessao)[0], HOJE).saldo_centavos is None


def test_so_a_conta_corrente_tem_saldo(sessao):
    assert [c.rotulo for c in saldos.contas_correntes(sessao)] == [CONTA]
    with pytest.raises(ContaNaoEncontrada):
        saldos.definir_abertura(sessao, "cartao_itau", ABERTURA, 0, HOJE)
    with pytest.raises(ContaNaoEncontrada) as e:
        saldos.saldo_em(sessao, "nao_existe", HOJE)
    assert e.value.status_http == 404


def test_saldo_e_abertura_mais_o_que_veio_depois(sessao):
    _aberta(sessao, 100000)
    _t(sessao, ABERTURA, -99999)  # no dia da abertura: já está dentro do saldo informado
    _t(sessao, ABERTURA - timedelta(days=3), -88888)  # antes: também
    _t(sessao, date(2026, 12, 2), -2500)
    _t(sessao, date(2026, 12, 3), 50000)
    _t(sessao, HOJE, -1000)  # no dia pedido: conta
    _t(sessao, HOJE + timedelta(days=1), -77777)  # depois: não conta
    _t(sessao, date(2026, 12, 2), -55555, conta_id=2)  # cartão: não mexe no saldo da conta
    assert saldos.saldo_em(sessao, CONTA, HOJE) == 100000 - 2500 + 50000 - 1000
    assert saldos.saldo_em(sessao, CONTA, ABERTURA) == 100000
    assert saldos.saldo_em(sessao, CONTA, ABERTURA - timedelta(days=1)) is None


def test_abertura_validacoes_e_troca(sessao):
    with pytest.raises(SaldoInvalido):
        saldos.definir_abertura(sessao, CONTA, HOJE + timedelta(days=1), 0, HOJE)
    saldos.definir_abertura(sessao, CONTA, HOJE, 0, HOJE)  # hoje vale
    for ruim in (-100_000_001, 100_000_001):
        with pytest.raises(SaldoInvalido):
            saldos.definir_abertura(sessao, CONTA, ABERTURA, ruim, HOJE)
    saldos.definir_abertura(sessao, CONTA, ABERTURA, -100_000_000, HOJE)  # no limite, negativo, vale
    saldos.definir_abertura(sessao, CONTA, ABERTURA, 100_000_000, HOJE)
    a = saldos.definir_abertura(sessao, CONTA, ABERTURA, 7, HOJE)  # troca: continua uma só
    assert (a.saldo_centavos, a.data) == (7, ABERTURA)
    assert saldos.saldo_em(sessao, CONTA, HOJE) == 7


def test_nao_troca_a_abertura_com_conciliacao_ativa(sessao):
    _aberta(sessao)
    saldos.conciliar(sessao, CONTA, date(2026, 12, 5), 100000, 100000, HOJE)
    with pytest.raises(PeriodoConciliado):
        saldos.definir_abertura(sessao, CONTA, ABERTURA, 5, HOJE)
    saldos.desfazer_ultima(sessao, CONTA, HOJE)
    saldos.definir_abertura(sessao, CONTA, ABERTURA, 5, HOJE)  # desfeita: pode


def test_saldo_total_soma_as_contas_com_abertura(sessao):
    sessao.add(Conta(rotulo="conta_b", tipo="conta"))
    sessao.add(Conta(rotulo="conta_c", tipo="conta"))
    sessao.flush()
    _aberta(sessao, 1000)
    saldos.definir_abertura(sessao, "conta_b", ABERTURA, 250, HOJE)  # conta_c fica sem abertura
    assert saldos.saldo_total_em(sessao, HOJE) == 1250
    assert saldos.saldo_total_em(sessao, ABERTURA - timedelta(days=1)) is None


# ---------------- prévia e conciliação ----------------


def test_previa_mostra_calculado_diferenca_e_trecho(sessao):
    _aberta(sessao, 100000)
    _t(sessao, date(2026, 12, 2), -2500)
    _t(sessao, date(2026, 12, 3), 4000)
    p = saldos.previa_conciliacao(sessao, CONTA, date(2026, 12, 10), 101000, HOJE)
    assert (p.saldo_calculado_centavos, p.saldo_banco_centavos, p.diferenca_centavos) == (101500, 101000, -500)
    assert (p.desde, p.lancamentos_no_trecho, p.entradas_no_trecho_centavos, p.saidas_no_trecho_centavos) == (ABERTURA, 2, 4000, 2500)
    assert sessao.query(Conciliacao).count() == 0  # a prévia não grava


def test_previa_recusa_datas_e_valores_ruins(sessao):
    with pytest.raises(AberturaNaoDefinida):
        saldos.previa_conciliacao(sessao, CONTA, HOJE, 0, HOJE)
    _aberta(sessao)
    with pytest.raises(SaldoInvalido):
        saldos.previa_conciliacao(sessao, CONTA, HOJE + timedelta(days=1), 0, HOJE)
    for dia in (ABERTURA, ABERTURA - timedelta(days=1)):
        with pytest.raises(SaldoInvalido):
            saldos.previa_conciliacao(sessao, CONTA, dia, 0, HOJE)
    with pytest.raises(SaldoInvalido):
        saldos.previa_conciliacao(sessao, CONTA, HOJE, 100_000_001, HOJE)
    assert saldos.previa_conciliacao(sessao, CONTA, ABERTURA + timedelta(days=1), 0, HOJE).data == date(2026, 12, 2)
    assert saldos.previa_conciliacao(sessao, CONTA, HOJE, 0, HOJE).data == HOJE


def test_conciliar_com_diferenca_cria_o_ajuste_e_fecha_a_conta(sessao):
    _aberta(sessao, 100000)
    _t(sessao, date(2026, 12, 2), -2500)
    c = saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 96000, 97500, HOJE)
    assert (c.saldo_banco_centavos, c.saldo_calculado_centavos, c.diferenca_centavos, c.criada_em) == (96000, 97500, -1500, HOJE)
    (ajuste,) = sessao.query(LancamentoManual).all()
    assert (ajuste.valor_centavos, ajuste.data, ajuste.origem, ajuste.motivo, ajuste.conciliacao_id) == (
        -1500, date(2026, 12, 10), "ajuste", "Ajuste de conciliação", c.id,
    )  # fmt: skip
    assert saldos.saldo_em(sessao, CONTA, date(2026, 12, 10)) == 96000
    assert saldos.saldo_em(sessao, CONTA, HOJE) == 96000


def test_conciliar_que_bate_nao_cria_ajuste(sessao):
    _aberta(sessao, 100000)
    c = saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 100000, 100000, HOJE)
    assert c.diferenca_centavos == 0 and sessao.query(LancamentoManual).count() == 0


def test_conciliar_recusa_se_o_calculado_mudou_desde_a_previa(sessao):
    _aberta(sessao, 100000)
    with pytest.raises(ConciliacaoMudou) as e:
        saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 100000, 99999, HOJE)
    assert e.value.status_http == 409
    assert sessao.query(Conciliacao).count() == 0 and sessao.query(LancamentoManual).count() == 0


def test_nao_concilia_antes_da_ultima_mas_pode_no_mesmo_dia_e_depois(sessao):
    _aberta(sessao, 100000)
    saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 90000, 100000, HOJE)
    with pytest.raises(PeriodoConciliado):
        saldos.previa_conciliacao(sessao, CONTA, date(2026, 12, 9), 90000, HOJE)
    p = saldos.previa_conciliacao(sessao, CONTA, date(2026, 12, 10), 90000, HOJE)  # mesmo dia: já bate
    assert p.diferenca_centavos == 0 and p.desde == date(2026, 12, 10)
    _t(sessao, date(2026, 12, 12), -1000)
    p = saldos.previa_conciliacao(sessao, CONTA, HOJE, 89000, HOJE)
    assert p.saldo_calculado_centavos == 89000 and (p.desde, p.lancamentos_no_trecho) == (date(2026, 12, 10), 1)


def test_desfazer_so_a_mais_recente_e_registra_no_historico(sessao):
    _aberta(sessao, 100000)
    c1 = saldos.conciliar(sessao, CONTA, date(2026, 12, 5), 99000, 100000, HOJE)
    c2 = saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 98000, 99000, HOJE)
    desfeita = saldos.desfazer_ultima(sessao, CONTA, HOJE + timedelta(days=1))
    assert desfeita.id == c2.id and desfeita.desfeita_em == HOJE + timedelta(days=1)
    assert saldos.ultima_conciliacao(sessao, 1).id == c1.id  # agora a anterior é a última
    assert [m.conciliacao_id for m in sessao.query(LancamentoManual)] == [c1.id]  # o ajuste da desfeita saiu
    assert saldos.saldo_em(sessao, CONTA, HOJE) == 99000
    historico = saldos.historico_de_conciliacoes(sessao, CONTA)
    assert [(h.id, h.desfeita_em is not None) for h in historico] == [(c2.id, True), (c1.id, False)]
    saldos.desfazer_ultima(sessao, CONTA, HOJE)
    assert saldos.ultima_conciliacao(sessao, 1) is None and sessao.query(LancamentoManual).count() == 0
    with pytest.raises(SemConciliacao):
        saldos.desfazer_ultima(sessao, CONTA, HOJE)


def test_historico_respeita_o_limite(sessao):
    _aberta(sessao)
    for i in range(3):
        saldos.conciliar(sessao, CONTA, date(2026, 12, 2 + i), 100000, 100000, HOJE)
    assert len(saldos.historico_de_conciliacoes(sessao, CONTA, 2)) == 2
    assert len(saldos.historico_de_conciliacoes(sessao, CONTA)) == 3


# ---------------- lançamentos manuais ----------------


def test_lancamento_manual_entrada_e_retirada(sessao):
    _aberta(sessao, 100000)
    e = saldos.lancar_manual(sessao, CONTA, date(2026, 12, 2), "entrada", 5000, "  troco   do   João ", HOJE)
    r = saldos.lancar_manual(sessao, CONTA, date(2026, 12, 3), "retirada", 1200, "saque", HOJE)
    assert (e.valor_centavos, e.motivo, e.origem) == (5000, "troco do João", "manual")
    assert (r.valor_centavos, r.origem) == (-1200, "manual")
    assert saldos.saldo_em(sessao, CONTA, HOJE) == 103800


@pytest.mark.parametrize(
    "tipo, valor, motivo, dia",
    [
        ("entrada", 0, "x", date(2026, 12, 2)),
        ("entrada", -5, "x", date(2026, 12, 2)),
        ("entrada", 100_000_001, "x", date(2026, 12, 2)),
        ("entrada", 100, "", date(2026, 12, 2)),
        ("entrada", 100, "   ", date(2026, 12, 2)),
        ("entrada", 100, "x" * 61, date(2026, 12, 2)),
        ("transferencia", 100, "x", date(2026, 12, 2)),
        ("entrada", 100, "x", HOJE + timedelta(days=1)),
    ],
)
def test_lancamento_manual_recusa(sessao, tipo, valor, motivo, dia):
    _aberta(sessao)
    with pytest.raises(SaldoInvalido):
        saldos.lancar_manual(sessao, CONTA, dia, tipo, valor, motivo, HOJE)
    assert sessao.query(LancamentoManual).count() == 0


def test_lancamento_manual_limites_que_valem(sessao):
    _aberta(sessao)
    saldos.lancar_manual(sessao, CONTA, HOJE, "entrada", 100_000_000, "x" * 60, HOJE)  # no teto, hoje, motivo de 60
    saldos.lancar_manual(sessao, CONTA, date(2026, 12, 2), "retirada", 1, "x", HOJE)  # 1 centavo


def test_lancamento_manual_precisa_de_abertura_e_de_dia_aberto(sessao):
    with pytest.raises(AberturaNaoDefinida):
        saldos.lancar_manual(sessao, CONTA, HOJE, "entrada", 100, "x", HOJE)
    _aberta(sessao)
    with pytest.raises(PeriodoConciliado):
        saldos.lancar_manual(sessao, CONTA, ABERTURA, "entrada", 100, "x", HOJE)  # dia da abertura já está fechado
    saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 100000, 100000, HOJE)
    with pytest.raises(PeriodoConciliado):
        saldos.lancar_manual(sessao, CONTA, date(2026, 12, 10), "entrada", 100, "x", HOJE)
    saldos.lancar_manual(sessao, CONTA, date(2026, 12, 11), "entrada", 100, "x", HOJE)  # o dia seguinte vale


def test_apagar_lancamento_manual(sessao):
    _aberta(sessao)
    m = saldos.lancar_manual(sessao, CONTA, date(2026, 12, 2), "entrada", 5000, "x", HOJE)
    saldos.apagar_manual(sessao, m.id)
    assert sessao.query(LancamentoManual).count() == 0 and saldos.saldo_em(sessao, CONTA, HOJE) == 100000
    with pytest.raises(LancamentoNaoEncontrado) as e:
        saldos.apagar_manual(sessao, m.id)
    assert e.value.status_http == 404


def test_apagar_recusa_ajuste_e_dia_fechado(sessao):
    _aberta(sessao)
    antigo = saldos.lancar_manual(sessao, CONTA, date(2026, 12, 2), "entrada", 5000, "x", HOJE)
    saldos.conciliar(sessao, CONTA, date(2026, 12, 5), 105500, 105000, HOJE)
    ajuste = sessao.query(LancamentoManual).filter_by(origem="ajuste").one()
    with pytest.raises(PeriodoConciliado):
        saldos.apagar_manual(sessao, ajuste.id)  # ajuste só sai desfazendo a conciliação
    with pytest.raises(PeriodoConciliado):
        saldos.apagar_manual(sessao, antigo.id)  # dentro do período fechado
    novo = saldos.lancar_manual(sessao, CONTA, date(2026, 12, 6), "retirada", 100, "x", HOJE)
    saldos.apagar_manual(sessao, novo.id)  # depois da conciliação: pode
    saldos.desfazer_ultima(sessao, CONTA, HOJE)
    saldos.apagar_manual(sessao, antigo.id)  # desfeita a conciliação, o dia reabre


# ---------------- situação e alertas ----------------


def _situacao(sessao):
    return saldos.situacao(sessao, saldos.contas_correntes(sessao)[0], HOJE)


def test_situacao_basica(sessao):
    assert _situacao(sessao).dias_sem_conciliar is None
    _aberta(sessao, 100000)
    s = _situacao(sessao)
    assert (s.abertura_data, s.abertura_centavos, s.saldo_centavos, s.ultima_data) == (ABERTURA, 100000, 100000, None)
    assert s.dias_sem_conciliar == 14 and s.divergencia_centavos == 0 and s.ajustes_repetidos is False
    saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 99000, 100000, HOJE)
    s = _situacao(sessao)
    assert (s.ultima_data, s.ultima_banco_centavos, s.ultima_diferenca_centavos, s.dias_sem_conciliar) == (date(2026, 12, 10), 99000, -1000, 5)


def test_divergencia_quando_o_passado_conciliado_muda(sessao):
    _aberta(sessao, 100000)
    saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 100000, 100000, HOJE)
    _t(sessao, date(2026, 12, 4), -3000)  # um extrato importado depois, com data antiga
    assert _situacao(sessao).divergencia_centavos == -3000
    saldos.desfazer_ultima(sessao, CONTA, HOJE)
    assert _situacao(sessao).divergencia_centavos == 0


def test_ajustes_repetidos_so_com_duas_diferencas_nas_tres_ultimas(sessao):
    _aberta(sessao, 100000)
    saldos.conciliar(sessao, CONTA, date(2026, 12, 3), 100000, 100000, HOJE)  # bateu
    saldos.conciliar(sessao, CONTA, date(2026, 12, 4), 99000, 100000, HOJE)  # diferença 1
    assert _situacao(sessao).ajustes_repetidos is False
    saldos.conciliar(sessao, CONTA, date(2026, 12, 5), 98000, 99000, HOJE)  # diferença 2
    assert _situacao(sessao).ajustes_repetidos is True
    for dia in (6, 7, 8):  # três que batem empurram as diferenças para fora da janela de três
        saldos.conciliar(sessao, CONTA, date(2026, 12, dia), 98000, 98000, HOJE)
    assert _situacao(sessao).ajustes_repetidos is False


def test_sugestao_do_saldo_que_o_ofx_trouxe(sessao):
    _aberta(sessao)
    sessao.add_all([
        SaldoDoBanco(conta_id=1, data=ABERTURA, saldo_centavos=1),  # no dia da abertura: não serve
        SaldoDoBanco(conta_id=1, data=date(2026, 12, 8), saldo_centavos=222),
        SaldoDoBanco(conta_id=1, data=date(2026, 12, 12), saldo_centavos=333),
        SaldoDoBanco(conta_id=1, data=HOJE + timedelta(days=1), saldo_centavos=444),  # futuro: não serve
    ])  # fmt: skip
    sessao.flush()
    s = _situacao(sessao)
    assert (s.sugestao_data, s.sugestao_centavos) == (date(2026, 12, 12), 333)  # o mais novo
    saldos.conciliar(sessao, CONTA, date(2026, 12, 12), 100000, 100000, HOJE)
    assert _situacao(sessao).sugestao_data is None  # já conciliado até ali


def test_situacoes_lista_todas_as_contas_correntes(sessao):
    sessao.add(Conta(rotulo="conta_b", tipo="conta"))
    sessao.flush()
    assert [s.conta for s in saldos.situacoes(sessao, HOJE)] == ["conta_b", CONTA]  # em ordem de apelido


# ---------------- extrato com saldo corrido ----------------


def test_extrato_com_saldo_corrido_e_fluxo_de_caixa(sessao):
    _aberta(sessao, 100000)
    _t(sessao, ABERTURA, -999)  # dentro da abertura
    _t(sessao, date(2026, 12, 3), -2000, "MERCADO")
    _t(sessao, date(2026, 12, 3), 5000, "PIX RECEBIDO")
    saldos.lancar_manual(sessao, CONTA, date(2026, 12, 3), "retirada", 1000, "saque", HOJE)
    _t(sessao, date(2026, 12, 6), -500, "CAFE")
    e = saldos.extrato(sessao, CONTA, date(2026, 12, 3), date(2026, 12, 6))
    assert (e.saldo_inicial_centavos, e.entradas_centavos, e.saidas_centavos, e.saldo_final_centavos) == (100000, 5000, 3500, 101500)
    assert [(ln.descricao, ln.origem, ln.saldo_apos_centavos) for ln in e.linhas] == [
        ("MERCADO", "extrato", 98000), ("PIX RECEBIDO", "extrato", 103000), ("saque", "manual", 102000), ("CAFE", "extrato", 101500),
    ]  # fmt: skip
    assert e.linhas[2].id_manual is not None and e.linhas[0].id_manual is None and e.cortado is False


def test_extrato_comeca_depois_da_abertura_e_recusa_periodos_ruins(sessao):
    with pytest.raises(AberturaNaoDefinida):
        saldos.extrato(sessao, CONTA, ABERTURA, HOJE)
    _aberta(sessao, 100000)
    e = saldos.extrato(sessao, CONTA, ABERTURA - timedelta(days=10), HOJE)
    assert e.inicio == ABERTURA + timedelta(days=1) and e.saldo_inicial_centavos == 100000
    with pytest.raises(SaldoInvalido):
        saldos.extrato(sessao, CONTA, HOJE, HOJE - timedelta(days=1))  # fim antes do início
    with pytest.raises(SaldoInvalido):
        saldos.extrato(sessao, CONTA, ABERTURA - timedelta(days=9), ABERTURA)  # tudo antes da abertura
    saldos.extrato(sessao, CONTA, HOJE - timedelta(days=366), HOJE)  # 366 dias vale
    with pytest.raises(SaldoInvalido):
        saldos.extrato(sessao, CONTA, HOJE - timedelta(days=367), HOJE)


def test_extrato_corta_nas_ultimas_500_linhas(sessao):
    _aberta(sessao, 0)
    for i in range(501):
        _t(sessao, date(2026, 12, 2), -1, f"L{i}")
    e = saldos.extrato(sessao, CONTA, date(2026, 12, 2), HOJE)
    assert e.cortado is True and len(e.linhas) == 500 and e.saldo_final_centavos == -501
    _t(sessao, date(2026, 12, 3), 1, "ULTIMA")
    assert saldos.extrato(sessao, CONTA, date(2026, 12, 2), HOJE).linhas[-1].descricao == "ULTIMA"
    sessao.query(Transacao).filter(Transacao.descricao == "L0").delete()
    sessao.flush()
    assert saldos.extrato(sessao, CONTA, date(2026, 12, 2), HOJE).cortado is True  # 500 + a última = 501


# ---------------- bordas (mutação) ----------------


def test_lancamento_no_dia_da_abertura_nao_conta_nem_se_apaga(sessao):
    _aberta(sessao, 100000)
    m = saldos.lancar_manual(sessao, CONTA, date(2026, 12, 2), "entrada", 5000, "x", HOJE)
    saldos.definir_abertura(sessao, CONTA, date(2026, 12, 2), 100000, HOJE)  # a abertura passa a ser no dia do lançamento
    assert saldos.saldo_em(sessao, CONTA, HOJE) == 100000  # já está dentro do saldo informado
    assert saldos.saldo_em(sessao, CONTA, date(2026, 12, 2)) == 100000
    with pytest.raises(PeriodoConciliado):
        saldos.apagar_manual(sessao, m.id)  # o dia da abertura está fechado
    assert saldos.saldo_total_em(sessao, date(2026, 12, 2)) == 100000  # no dia exato da abertura já há saldo


def test_previa_conta_o_lancamento_do_proprio_dia_da_conciliacao(sessao):
    _aberta(sessao, 100000)
    _t(sessao, date(2026, 12, 10), -300)
    _t(sessao, date(2026, 12, 11), -900)
    p = saldos.previa_conciliacao(sessao, CONTA, date(2026, 12, 10), 0, HOJE)
    assert (p.lancamentos_no_trecho, p.saidas_no_trecho_centavos, p.saldo_calculado_centavos) == (1, 300, 99700)


def test_situacao_no_proprio_dia_da_abertura(sessao):
    saldos.definir_abertura(sessao, CONTA, HOJE, 4200, HOJE)
    assert _situacao(sessao).saldo_centavos == 4200


def test_ajustes_repetidos_olha_so_as_tres_ultimas(sessao):
    _aberta(sessao, 100000)
    saldos.conciliar(sessao, CONTA, date(2026, 12, 3), 99000, 100000, HOJE)  # diferença (4ª mais recente)
    saldos.conciliar(sessao, CONTA, date(2026, 12, 4), 99000, 99000, HOJE)  # bate
    saldos.conciliar(sessao, CONTA, date(2026, 12, 5), 99000, 99000, HOJE)  # bate
    saldos.conciliar(sessao, CONTA, date(2026, 12, 6), 98000, 99000, HOJE)  # diferença
    assert _situacao(sessao).ajustes_repetidos is False  # a primeira diferença já saiu da janela de três
    saldos.conciliar(sessao, CONTA, date(2026, 12, 7), 97000, 98000, HOJE)  # outra diferença: agora há 2 nas últimas 3
    assert _situacao(sessao).ajustes_repetidos is True


def test_sugestao_vale_no_proprio_dia_de_hoje(sessao):
    _aberta(sessao)
    sessao.add(SaldoDoBanco(conta_id=1, data=HOJE, saldo_centavos=555))
    sessao.flush()
    assert _situacao(sessao).sugestao_data == HOJE


def test_historico_devolve_no_maximo_dez_por_padrao(sessao):
    _aberta(sessao)
    for i in range(11):
        saldos.conciliar(sessao, CONTA, date(2026, 12, 2) + timedelta(days=i), 100000, 100000, HOJE)
    assert len(saldos.historico_de_conciliacoes(sessao, CONTA)) == 10


def test_extrato_de_um_dia_so_e_o_clamp_da_abertura(sessao):
    _aberta(sessao, 100000)
    _t(sessao, date(2026, 12, 2), -300)  # o dia anterior ao início: entra no saldo inicial
    _t(sessao, date(2026, 12, 3), -100)
    saldos.lancar_manual(sessao, CONTA, date(2026, 12, 3), "entrada", 50, "x", HOJE)
    e = saldos.extrato(sessao, CONTA, date(2026, 12, 3), date(2026, 12, 3))  # início == fim vale
    assert (e.saldo_inicial_centavos, len(e.linhas), e.saldo_final_centavos) == (99700, 2, 99650)
    e = saldos.extrato(sessao, CONTA, ABERTURA - timedelta(days=5), date(2026, 12, 2))  # depois do clamp, início == fim
    assert (e.inicio, e.fim, len(e.linhas)) == (date(2026, 12, 2), date(2026, 12, 2), 1)


def test_extrato_inclui_o_lancamento_manual_do_ultimo_dia_e_ordena_por_id_nao_por_texto(sessao):
    _aberta(sessao, 100000)
    saldos.lancar_manual(sessao, CONTA, date(2026, 12, 5), "retirada", 100, "manual no fim", HOJE)
    _t(sessao, date(2026, 12, 4), -10, "ZZZ primeiro")
    _t(sessao, date(2026, 12, 4), -20, "AAA depois")
    e = saldos.extrato(sessao, CONTA, date(2026, 12, 2), date(2026, 12, 5))
    assert [ln.descricao for ln in e.linhas] == ["ZZZ primeiro", "AAA depois", "manual no fim"]


def test_extrato_conta_entrada_de_um_centavo_e_so_corta_acima_de_500(sessao):
    _aberta(sessao, 0)
    _t(sessao, date(2026, 12, 2), 1)
    _t(sessao, date(2026, 12, 2), -1)
    e = saldos.extrato(sessao, CONTA, date(2026, 12, 2), HOJE)
    assert (e.entradas_centavos, e.saidas_centavos) == (1, 1)
    for _ in range(498):
        _t(sessao, date(2026, 12, 3), 0)
    e = saldos.extrato(sessao, CONTA, date(2026, 12, 2), HOJE)
    assert len(e.linhas) == 500 and e.cortado is False  # exatamente 500: nada cortado
    assert (e.entradas_centavos, e.saidas_centavos) == (1, 1)  # lançamento de valor zero não conta como entrada nem saída


def test_extrato_separa_o_ajuste_do_fluxo_de_caixa(sessao):
    _aberta(sessao, 100000)
    _t(sessao, date(2026, 12, 2), -2000)
    saldos.conciliar(sessao, CONTA, date(2026, 12, 5), 97000, 98000, HOJE)  # ajuste de -1000
    saldos.lancar_manual(sessao, CONTA, date(2026, 12, 6), "entrada", 300, "x", HOJE)
    e = saldos.extrato(sessao, CONTA, date(2026, 12, 2), HOJE)
    assert (e.entradas_centavos, e.saidas_centavos, e.ajustes_centavos) == (300, 2000, -1000)
    assert e.saldo_inicial_centavos + e.entradas_centavos - e.saidas_centavos + e.ajustes_centavos == e.saldo_final_centavos == 97300
    positivo = saldos.conciliar(sessao, CONTA, date(2026, 12, 7), 98000, 97300, HOJE)  # ajuste de +700
    assert positivo.diferenca_centavos == 700
    e = saldos.extrato(sessao, CONTA, date(2026, 12, 2), HOJE)
    assert (e.entradas_centavos, e.ajustes_centavos) == (300, -300)
