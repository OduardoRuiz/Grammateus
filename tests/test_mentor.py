"""Mentor: boletos, parcelas do cartão, assinaturas, projeção com fixos e limite, avisos e sugestão de regra. FALSOS."""

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fatura_falsa import fatura_exemplo
from sqlalchemy import select

from grammateus.modulos.avisos.servicos import avisos
from grammateus.modulos.financeiro.ferramentas import registrar_ferramentas
from grammateus.modulos.financeiro.modelos import Boleto, Conta, GastoPlanejado, Transacao
from grammateus.modulos.financeiro.servicos import assinaturas, boletos, categorias, parcelas, projecao, recorrentes
from grammateus.modulos.financeiro.servicos.boletos import BoletoInvalido, BoletoNaoEncontrado
from grammateus.modulos.financeiro.servicos.importacao_cartao import importar_fatura
from grammateus.modulos.financeiro.servicos.leitor_xlsx import ler_fatura_xlsx, sufixo_de_parcela
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import ConfigAvisos, Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import RegistroFerramentas
from grammateus.painel.app import criar_app

HOJE = date(2026, 12, 15)
_n = [0]
OK = {"confirmado": True}
SETEMBRO_01 = 46266  # 2026-09-01 (número do Excel)


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau", tipo="conta"))
        s.add(Conta(rotulo="cartao_itau", tipo="cartao"))
        s.flush()
        yield s


def _lanc(sessao, centavos, dia, nome="ALUGUEL", operacao="PIX QRS", conta=1, descricao="x"):
    _n[0] += 1
    sessao.add(Transacao(conta_id=conta, data=dia, valor_centavos=-centavos, descricao=descricao,
                         operacao=operacao, contraparte=nome, ocorrencia=_n[0]))  # fmt: skip
    sessao.flush()


# ---------------- leitura da parcela na fatura ----------------


@pytest.mark.parametrize(
    "texto, esperado",
    [("03 de 10", " PARC 03/10"), ("3/10", " PARC 03/10"), ("10 DE 10", " PARC 10/10"), ("01 de 02", " PARC 01/02"),
     ("1 de 1", ""), ("11 de 10", ""), ("0 de 5", ""), ("", ""), (None, ""), ("à vista", "")],
)  # fmt: skip
def test_sufixo_de_parcela(texto, esperado):
    assert sufixo_de_parcela(texto) == esperado


def test_leitor_junta_a_parcela_a_descricao_so_quando_ha_coluna():
    com = ler_fatura_xlsx(fatura_exemplo([(SETEMBRO_01, "Loja X", 10.0, "02 de 06"), (SETEMBRO_01, "Loja Y", 5.0)]))
    assert [t.memo for t in com.transacoes] == ["Loja X PARC 02/06", "Loja Y"]
    sem = ler_fatura_xlsx(fatura_exemplo([(SETEMBRO_01, "Loja X", 10.0)]))
    assert [t.memo for t in sem.transacoes] == ["Loja X"]


@pytest.fixture
def anon() -> Anonimizador:
    return Anonimizador({"conta_itau": "98765-4", "cartao_itau": "7777", "nome_eduardo": "Beltrano Souza"})


def test_importacao_guarda_parcela_na_descricao_mas_nao_na_loja(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Loja Boa", 50.0, "03 de 10")]), HOJE)
    (t,) = sessao.scalars(select(Transacao).where(Transacao.descricao.like("%PARC%"))).all()
    assert t.descricao == "Loja Boa PARC 03/10" and t.contraparte == "LOJA BOA"


def test_parcelas_do_mesmo_valor_em_faturas_diferentes_nao_viram_duplicata(sessao, anon):
    importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Loja Boa", 50.0, "03 de 10")]), HOJE)
    r = importar_fatura(sessao, anon, fatura_exemplo([(SETEMBRO_01, "Loja Boa", 50.0, "04 de 10")]), HOJE)
    assert r.novas == 1 and sessao.scalar(select(__import__("sqlalchemy").func.count()).select_from(Transacao)) == 2


# ---------------- parcelas em andamento ----------------


def _parcela(sessao, loja, centavos, atual, total, dia=date(2026, 9, 1), conta=2):
    _lanc(sessao, centavos, dia, nome=loja, operacao="COMPRA CARTAO", conta=conta,
          descricao=f"{loja} PARC {atual:02d}/{total:02d}")  # fmt: skip


def test_usa_a_maior_parcela_vista_e_calcula_as_restantes(sessao):
    for atual in (3, 4, 5):
        _parcela(sessao, "LOJA A", 10000, atual, 10)
    (p,) = parcelas.em_andamento(sessao)
    assert (p.loja, p.valor_centavos, p.ultima_vista, p.total, p.restantes) == ("LOJA A", 10000, 5, 10, 5)


def test_compra_quitada_estorno_e_conta_corrente_ficam_de_fora(sessao):
    _parcela(sessao, "QUITADA", 5000, 10, 10)
    _parcela(sessao, "CORRENTE", 5000, 1, 5, conta=1)
    _lanc(sessao, -5000, date(2026, 9, 2), nome="ESTORNO", conta=2, descricao="ESTORNO PARC 01/05")
    _lanc(sessao, 5000, date(2026, 9, 2), nome="SEM PARCELA", conta=2, descricao="SEM PARCELA")
    assert parcelas.em_andamento(sessao) == []


def test_compras_diferentes_da_mesma_loja_nao_se_misturam_e_ordem_por_peso(sessao):
    _parcela(sessao, "LOJA A", 1000, 1, 3)  # 2 restantes: 2000
    _parcela(sessao, "LOJA A", 1000, 1, 12)  # outra compra: 11 restantes: 11000
    _parcela(sessao, "LOJA B", 5000, 1, 3)  # 10000
    lista = parcelas.em_andamento(sessao)
    assert [(p.loja, p.total) for p in lista] == [("LOJA A", 12), ("LOJA B", 3), ("LOJA A", 3)]


def test_peso_por_mes_soma_so_enquanto_ha_parcela():
    a = parcelas.Parcelamento("A", 1000, 1, 3)  # 2 restantes
    b = parcelas.Parcelamento("B", 500, 1, 5)  # 4 restantes
    assert parcelas.peso_por_mes([a, b], 6) == [1500, 1500, 500, 500, 0, 0]
    assert parcelas.peso_por_mes([b], 2) == [500, 500]
    assert parcelas.peso_por_mes([], 3) == [0, 0, 0]


def test_parcela_de_valor_zero_nao_conta(sessao):
    _lanc(sessao, 0, date(2026, 9, 1), nome="ZERO", operacao="COMPRA CARTAO", conta=2, descricao="ZERO PARC 01/05")
    assert parcelas.em_andamento(sessao) == []


# ---------------- boletos (serviço) ----------------


def test_cadastra_boleto_e_normaliza_a_descricao(sessao):
    b = boletos.cadastrar(sessao, "  Escola   X ", 35000, date(2026, 12, 20), HOJE)
    assert (b.descricao, b.valor_centavos, b.vencimento, b.pago_em) == ("Escola X", 35000, date(2026, 12, 20), None)


@pytest.mark.parametrize(
    "descricao, valor, vencimento",
    [("", 100, HOJE), ("   ", 100, HOJE), ("x" * 61, 100, HOJE), ("x", 0, HOJE), ("x", 100_000_001, HOJE),
     ("x", 100, HOJE - timedelta(days=91)), ("x", 100, HOJE + timedelta(days=367))],
)  # fmt: skip
def test_boleto_invalido(sessao, descricao, valor, vencimento):
    with pytest.raises(BoletoInvalido):
        boletos.cadastrar(sessao, descricao, valor, vencimento, HOJE)
    assert sessao.scalars(select(Boleto)).all() == []


@pytest.mark.parametrize("vencimento", [HOJE - timedelta(days=90), HOJE + timedelta(days=366), HOJE])
def test_limites_validos_do_vencimento(sessao, vencimento):
    boletos.cadastrar(sessao, "x" * 60, 1, vencimento, HOJE)
    boletos.cadastrar(sessao, "y", 100_000_000, vencimento, HOJE)


def test_limite_de_boletos_a_pagar(sessao):
    for i in range(200):
        sessao.add(Boleto(descricao=f"b{i}", valor_centavos=1, vencimento=HOJE))
    sessao.flush()
    with pytest.raises(BoletoInvalido):
        boletos.cadastrar(sessao, "um a mais", 1, HOJE, HOJE)
    boletos.marcar_pago(sessao, 1, HOJE)  # pago libera uma vaga
    boletos.cadastrar(sessao, "agora cabe", 1, HOJE, HOJE)


def test_pagar_desfazer_apagar(sessao):
    b = boletos.cadastrar(sessao, "x", 100, HOJE, HOJE)
    boletos.marcar_pago(sessao, b.id, HOJE)
    assert b.pago_em == HOJE and boletos.a_pagar(sessao) == []
    boletos.marcar_pago(sessao, b.id, HOJE + timedelta(days=5))  # de novo: não muda a data
    assert b.pago_em == HOJE
    boletos.desmarcar_pago(sessao, b.id)
    assert b.pago_em is None and boletos.a_pagar(sessao) == [b]
    boletos.apagar(sessao, b.id)
    assert sessao.get(Boleto, b.id) is None
    for acao in (lambda: boletos.marcar_pago(sessao, 99, HOJE), lambda: boletos.desmarcar_pago(sessao, 99),
                 lambda: boletos.apagar(sessao, 99)):  # fmt: skip
        with pytest.raises(BoletoNaoEncontrado) as erro:
            acao()
        assert erro.value.status_http == 404


def test_a_pagar_vem_por_vencimento_e_pagos_recentes_por_data(sessao):
    tarde = boletos.cadastrar(sessao, "tarde", 1, HOJE + timedelta(days=9), HOJE)
    cedo = boletos.cadastrar(sessao, "cedo", 1, HOJE - timedelta(days=2), HOJE)
    assert [b.descricao for b in boletos.a_pagar(sessao)] == ["cedo", "tarde"]
    velho = Boleto(descricao="velho", valor_centavos=1, vencimento=HOJE, pago_em=HOJE - timedelta(days=61))
    limite = Boleto(descricao="limite", valor_centavos=1, vencimento=HOJE, pago_em=HOJE - timedelta(days=60))
    sessao.add_all([velho, limite])
    sessao.flush()
    boletos.marcar_pago(sessao, tarde.id, HOJE)
    boletos.marcar_pago(sessao, cedo.id, HOJE - timedelta(days=1))
    assert [b.descricao for b in boletos.pagos_recentes(sessao, HOJE)] == ["tarde", "cedo", "limite"]


def test_resumo_dos_boletos(sessao):
    for desc, valor, dias in [("atrasado", 100, -1), ("hoje", 200, 0), ("no limite", 400, 7), ("depois", 800, 8)]:
        boletos.cadastrar(sessao, desc, valor, HOJE + timedelta(days=dias), HOJE)
    r = boletos.resumo(sessao, HOJE)
    assert (r.atrasados, r.atrasados_centavos, r.proximos, r.proximos_centavos, r.dias) == (1, 100, 2, 600, 7)
    assert boletos.resumo(sessao, HOJE, dias=1).proximos_centavos == 200


# ---------------- assinaturas ----------------


def _mensal(sessao, nome, centavos, meses=(9, 10, 11), dia=5, vezes=1, operacao="PIX QRS"):
    for m in meses:
        for k in range(vezes):
            _lanc(sessao, centavos, date(2026, m, dia + k), nome=nome, operacao=operacao)


def test_detecta_assinatura_em_tres_dos_quatro_meses(sessao):
    _mensal(sessao, "STREAMING", 3990, meses=(8, 10, 11))  # agosto, outubro, novembro (falta setembro)
    (a,) = assinaturas.detectar_assinaturas(sessao, HOJE)
    assert (a.nome, a.valor_mensal_centavos, a.meses_vistos, a.por_ano_centavos) == ("STREAMING", 3990, 3, 47880)


def test_assinatura_exige_tres_meses_valor_parecido_e_pequeno(sessao):
    _mensal(sessao, "DOIS MESES", 3990, meses=(10, 11))
    _mensal(sessao, "ANTIGO", 3990, meses=(7, 8, 9))  # fora dos 4 meses analisados
    _mensal(sessao, "CARO", 30001)
    _mensal(sessao, "VARIA", 1000)
    _lanc(sessao, 1200, date(2026, 12, 1), nome="VARIA")  # dezembro não conta
    for m, v in zip((9, 10, 11), (1000, 1100, 1200)):  # 1100 é a mediana; 1200 está a 9,1%; 1000 a 9,1%
        _lanc(sessao, v, date(2026, m, 6), nome="DENTRO")
    for m, v in zip((9, 10, 11), (1000, 1100, 1300)):  # 1300 está a 18%
        _lanc(sessao, v, date(2026, m, 6), nome="FORA")
    _mensal(sessao, "MUITAS", 500, vezes=3)
    _mensal(sessao, None, 5000, operacao="FATURA PAGA")
    nomes = {a.nome for a in assinaturas.detectar_assinaturas(sessao, HOJE)}
    assert nomes == {"VARIA", "DENTRO"}


def test_valor_limite_de_300_reais_entra(sessao):
    _mensal(sessao, "NO LIMITE", 30000)
    assert [a.nome for a in assinaturas.detectar_assinaturas(sessao, HOJE)] == ["NO LIMITE"]


def test_tolerancia_de_10_por_cento_exata(sessao):
    for nome, terceiro in (("EXATO", 1100), ("PASSOU", 1110)):
        for m, v in zip((9, 10, 11), (1000, 1000, terceiro)):
            _lanc(sessao, v, date(2026, m, 6), nome=nome)
    assert [a.nome for a in assinaturas.detectar_assinaturas(sessao, HOJE)] == ["EXATO"]


def test_assinatura_conta_o_primeiro_e_o_ultimo_dia_da_janela(sessao):
    for m, d in ((8, 1), (9, 1), (10, 1)):  # o 1º de agosto é o primeiro dia dos 4 meses analisados
        _lanc(sessao, 1000, date(2026, m, d), nome="INICIO")
    for m, d in ((9, 30), (10, 30), (11, 30)):  # 30 de novembro é o último dia
        _lanc(sessao, 1000, date(2026, m, d), nome="FIM")
    assert {a.nome for a in assinaturas.detectar_assinaturas(sessao, HOJE)} == {"INICIO", "FIM"}


def test_linha_de_valor_zero_nao_conta_como_cobranca(sessao):
    _mensal(sessao, "COM ZERO", 1000, vezes=2)
    for m in (9, 10, 11):
        _lanc(sessao, 0, date(2026, m, 20), nome="COM ZERO")  # 3ª linha do mês, mas sem valor
    assert [a.nome for a in assinaturas.detectar_assinaturas(sessao, HOJE)] == ["COM ZERO"]


def test_duas_cobrancas_no_mes_somam_e_a_exclusao_do_dono_vale(sessao):
    _mensal(sessao, "DUAS", 1000, vezes=2)
    _mensal(sessao, "TIRADA", 1500)
    recorrentes.ajustar_fixo(sessao, "TIRADA", "excluir")
    (a,) = assinaturas.detectar_assinaturas(sessao, HOJE)
    assert (a.nome, a.valor_mensal_centavos) == ("DUAS", 2000)


def test_assinaturas_ordenadas_da_mais_cara(sessao):
    _mensal(sessao, "BARATA", 1000)
    _mensal(sessao, "CARA", 5000)
    _mensal(sessao, "ALFA", 1000)
    assert [a.nome for a in assinaturas.detectar_assinaturas(sessao, HOJE)] == ["CARA", "ALFA", "BARATA"]


# ---------------- projeção: fixos, boletos, parcelas, limite ----------------


def _com_aluguel(sessao):
    _mensal(sessao, "IMOBILIARIA", 150000, meses=(9, 10, 11), dia=8)


def test_fixos_entram_nos_meses_e_no_mes_de_hoje_so_o_pendente(sessao):
    _com_aluguel(sessao)
    p = projecao.projetar(sessao, HOJE, 3, meses=3)
    fixos = [[i for i in m.itens if i.origem == "fixo"] for m in p.meses]
    assert [(i.descricao, i.valor_centavos, i.data) for i in fixos[0]] == [("IMOBILIARIA", 150000, HOJE)]  # atrasado: hoje
    assert [i.data for i in fixos[1]] == [date(2027, 1, 8)] and [i.data for i in fixos[2]] == [date(2027, 2, 8)]
    _lanc(sessao, 150000, date(2026, 12, 8), nome="IMOBILIARIA")  # pago em dezembro
    p = projecao.projetar(sessao, HOJE, 3, meses=2)
    assert [i for i in p.meses[0].itens if i.origem == "fixo"] == [] and len([i for i in p.meses[1].itens if i.origem == "fixo"]) == 1


def test_fixo_com_dia_futuro_no_mes_de_hoje_fica_no_proprio_dia(sessao):
    _mensal(sessao, "IMOBILIARIA", 150000, dia=25)
    (i,) = [i for i in projecao.projetar(sessao, HOJE, 3, meses=1).meses[0].itens if i.origem == "fixo"]
    assert i.data == date(2026, 12, 25)


def test_fatura_do_cartao_nao_entra_como_fixo_e_o_dono_pode_tirar_o_fixo(sessao):
    _com_aluguel(sessao)
    _mensal(sessao, None, 80000, operacao="FATURA PAGA")
    origens = {(i.origem, i.descricao) for m in projecao.projetar(sessao, HOJE, 3).meses for i in m.itens}
    assert ("fixo", "FATURA PAGA") not in origens and ("fixo", "IMOBILIARIA") in origens
    recorrentes.ajustar_fixo(sessao, "IMOBILIARIA", "excluir")
    assert not any(i.origem == "fixo" for m in projecao.projetar(sessao, HOJE, 3).meses for i in m.itens)


def test_fixo_com_mesmo_nome_de_um_mensal_cadastrado_nao_conta_em_dobro(sessao):
    _com_aluguel(sessao)
    sessao.add(GastoPlanejado(descricao="imobiliária", valor_centavos=150000, tipo="mensal", dia_do_mes=8))
    sessao.flush()
    itens = [i for m in projecao.projetar(sessao, HOJE, 3, meses=2).meses for i in m.itens]
    assert not any(i.origem == "fixo" for i in itens) and sum(i.origem == "mensal" for i in itens) == 1


def test_boletos_entram_no_mes_do_vencimento_e_atrasado_no_mes_de_hoje(sessao):
    boletos.cadastrar(sessao, "escola", 40000, date(2027, 1, 10), HOJE)
    boletos.cadastrar(sessao, "dezembro", 10000, date(2026, 12, 28), HOJE)
    atrasado = boletos.cadastrar(sessao, "luz", 20000, date(2026, 12, 1), HOJE)
    pago = boletos.cadastrar(sessao, "pago", 99999, date(2026, 12, 20), HOJE)
    boletos.marcar_pago(sessao, pago.id, HOJE)
    p = projecao.projetar(sessao, HOJE, 3, meses=2)
    dez = [(i.descricao, i.valor_centavos) for i in p.meses[0].itens if i.origem == "boleto"]
    assert dez == [("ATRASADO: luz", 20000), ("dezembro", 10000)]
    assert [(i.descricao, i.valor_centavos) for i in p.meses[1].itens if i.origem == "boleto"] == [("escola", 40000)]
    assert atrasado.vencimento == date(2026, 12, 1)  # a data original não muda


def test_boleto_que_vence_hoje_nao_e_atrasado(sessao):
    boletos.cadastrar(sessao, "hoje", 100, HOJE, HOJE)
    (item,) = [i for i in projecao.projetar(sessao, HOJE, 3, meses=1).meses[0].itens if i.origem == "boleto"]
    assert item.descricao == "hoje"


def test_mes_sem_cartao_nem_historico_nao_ganha_valor_a_mais_no_limite(sessao):
    boletos.cadastrar(sessao, "janeiro", 10000, date(2027, 1, 10), HOJE)
    jan = projecao.projetar(sessao, HOJE, 3, meses=2, limite_centavos=50000).meses[1]
    assert jan.previsto_centavos == 10000 and jan.sobra_centavos == 40000


def test_boleto_atrasado_de_mes_passado_conta_so_no_mes_de_hoje(sessao):
    boletos.cadastrar(sessao, "velho", 5000, date(2026, 11, 20), HOJE)
    p = projecao.projetar(sessao, HOJE, 3, meses=2)
    assert [len([i for i in m.itens if i.origem == "boleto"]) for m in p.meses] == [1, 0]


def test_sem_limite_nao_ha_previsto_nem_sobra(sessao):
    p = projecao.projetar(sessao, HOJE, 3, meses=2)
    assert p.limite_centavos is None
    assert all(m.previsto_centavos is None and m.sobra_centavos is None for m in p.meses)


def test_limite_compara_o_mes_de_hoje_com_o_ja_gasto_e_os_outros_com_a_media(sessao):
    _lanc(sessao, 30000, date(2026, 12, 2), nome="MERCADO")  # já gasto em dezembro (conta)
    boletos.cadastrar(sessao, "escola", 20000, date(2026, 12, 28), HOJE)
    boletos.cadastrar(sessao, "janeiro", 10000, date(2027, 1, 10), HOJE)
    _lanc(sessao, 7000, date(2026, 12, 3), nome="LOJA", operacao="COMPRA", conta=2)  # fatura que fechou
    _lanc(sessao, 5000, date(2026, 11, 20), nome="LOJA", operacao="COMPRA", conta=2)  # idem: média 12000... 
    p = projecao.projetar(sessao, HOJE, 3, meses=3, limite_centavos=100000)
    dez, jan, fev = p.meses
    # dezembro: já gasto (conta 30000 + cartão 7000 que está em dezembro) + boleto 20000
    assert dez.previsto_centavos == 30000 + 7000 + 20000 and dez.sobra_centavos == 100000 - 57000
    assert jan.previsto_centavos == 10000 + p.media_das_faturas_centavos and fev.previsto_centavos == p.media_das_faturas_centavos
    assert p.limite_centavos == 100000


def test_mes_acima_do_limite_tem_sobra_negativa(sessao):
    boletos.cadastrar(sessao, "grande", 150000, date(2026, 12, 28), HOJE)
    (dez,) = projecao.projetar(sessao, HOJE, 3, meses=1, limite_centavos=100000).meses
    assert dez.sobra_centavos == -50000


def test_parcelas_pesam_a_partir_da_fatura_que_fecha_e_nao_somam_no_total(sessao):
    _parcela(sessao, "LOJA A", 10000, 1, 3)  # 2 restantes
    sessao.add(Transacao(conta_id=2, data=date(2026, 12, 5), valor_centavos=-1000, descricao="y",
                         operacao="COMPRA", contraparte="Y", ocorrencia=999))  # fatura aberta: 1000  # fmt: skip
    sessao.flush()
    dez, jan, fev, mar = projecao.projetar(sessao, HOJE, 3, meses=4).meses  # a fatura aberta fecha em 3/1
    assert (dez.parcelas_centavos, jan.parcelas_centavos, fev.parcelas_centavos, mar.parcelas_centavos) == (0, 10000, 10000, 0)
    assert jan.total_centavos == 1000  # o peso das parcelas não soma no total


# ---------------- avisos de boletos ----------------


def _cfg(**mudar) -> ConfigAvisos:
    base = dict(limite=False, resumo_semanal=False, contratos=False, extrato=False, percentuais=(80, 100),
                dias_contratos=(60, 30), dias_extrato=7, silencio_inicio=22, silencio_fim=7)  # fmt: skip
    return ConfigAvisos(**{**base, **mudar})


def test_avisos_de_boletos_tres_dias_hoje_e_atrasado(sessao):
    boletos.cadastrar(sessao, "a", 12345, HOJE + timedelta(days=3), HOJE)
    boletos.cadastrar(sessao, "b", 20000, HOJE, HOJE)
    boletos.cadastrar(sessao, "c", 30000, HOJE - timedelta(days=4), HOJE)
    boletos.cadastrar(sessao, "d", 40000, HOJE + timedelta(days=4), HOJE)  # ainda cedo
    boletos.cadastrar(sessao, "e", 50000, HOJE + timedelta(days=2), HOJE)  # entre as marcas: sem aviso
    pago = boletos.cadastrar(sessao, "f", 60000, HOJE, HOJE)
    boletos.marcar_pago(sessao, pago.id, HOJE)
    textos = [a.texto for a in avisos.avisos_dos_boletos(sessao, _cfg(boletos=True), HOJE)]
    assert textos == [  # na ordem do vencimento
        "Um boleto de R$ 300,00 venceu em 11/12/2026 e ainda não foi marcado como pago.",
        "Hoje vence um boleto de R$ 200,00.",
        "Lembrete: um boleto de R$ 123,45 vence em 3 dias (18/12/2026).",
    ]
    assert not any(n in t for t in textos for n in ("boleto de a", "boleto b"))


def test_aviso_de_boleto_nao_repete_nem_sai_com_o_interruptor_desligado(sessao):
    boletos.cadastrar(sessao, "a", 20000, HOJE, HOJE)
    assert avisos.avisos_dos_boletos(sessao, _cfg(boletos=False), HOJE) == []
    enviados = []
    agora = datetime(2026, 12, 15, 10, 0)
    assert avisos.enviar_avisos(sessao, _cfg(boletos=True), None, agora, enviados.append) == 1
    assert avisos.enviar_avisos(sessao, _cfg(boletos=True), None, agora, enviados.append) == 0
    assert len(enviados) == 1 and "boleto" in enviados[0] and "escola" not in enviados[0]
    boletos.cadastrar(sessao, "nome secreto", 1, HOJE, HOJE)
    avisos.enviar_avisos(sessao, _cfg(boletos=True), None, agora, enviados.append)
    assert not any("secreto" in m for m in enviados)


# ---------------- sugestão de regra ----------------


def _nome(sessao, nome, operacao="PIX QRS"):
    _lanc(sessao, 1000, date(2026, 11, 3), nome=nome, operacao=operacao)


def test_sugere_a_palavra_mais_longa_que_mudaria_outros_nomes(sessao):
    for nome in ("PADARIA SOL NASCENTE", "SOL NASCENTE LTDA", "SOLARIO", "OUTRA COISA"):
        _nome(sessao, nome)
    alterados = categorias.reclassificar(sessao, "padaria sol nascente", "lazer e jogos")
    s = categorias.sugerir_regra(sessao, alterados, "lazer e jogos")
    assert s is not None and (s.palavra, s.categoria) == ("nascente", "lazer e jogos")
    assert s.nomes_afetados == ("SOL NASCENTE LTDA",) and s.total_afetados == 1


def test_sem_sugestao_quando_nada_muda_ou_a_palavra_e_curta_generica_ou_ja_cadastrada(sessao):
    _nome(sessao, "ZEBRA LTDA")
    _nome(sessao, "ZEBRA AZUL")
    alterados = categorias.reclassificar(sessao, "zebra ltda", "lazer e jogos")
    categorias.reclassificar(sessao, "zebra azul", "lazer e jogos")  # o outro nome já foi trocado à mão
    assert categorias.sugerir_regra(sessao, alterados, "lazer e jogos") is None
    categorias.adicionar_regra(sessao, "zebra", "lazer e jogos")
    assert categorias.sugerir_regra(sessao, alterados, "lazer e jogos") is None
    _nome(sessao, "SOL ABC")  # 'sol' tem 3 letras: curta
    _nome(sessao, "SOL XYZ")
    assert categorias.sugerir_regra(sessao, ["SOL ABC"], "lazer e jogos") is None
    _nome(sessao, "PAGAMENTO UM")
    _nome(sessao, "PAGAMENTO DOIS")  # 'pagamento' é genérica
    assert categorias.sugerir_regra(sessao, ["PAGAMENTO UM"], "lazer e jogos") is None


def test_palavra_de_exatamente_quatro_letras_pode_ser_sugerida(sessao):
    _nome(sessao, "LUME UM")
    _nome(sessao, "LUME DOIS")
    s = categorias.sugerir_regra(sessao, ["LUME UM"], "lazer e jogos")
    assert s is not None and s.palavra == "lume" and s.nomes_afetados == ("LUME DOIS",)


def test_sugestao_lista_ate_cinco_nomes_e_conta_todos(sessao):
    for i in range(7):
        _nome(sessao, f"CAFEZINHO {i}")
    s = categorias.sugerir_regra(sessao, ["CAFEZINHO 0"], "mercado e alimentação")
    assert s is not None and s.palavra == "cafezinho"
    assert s.total_afetados == 6 and len(s.nomes_afetados) == 5 and s.nomes_afetados == tuple(sorted(s.nomes_afetados))
    assert "CAFEZINHO 0" not in s.nomes_afetados  # o nome trocado não conta


# ---------------- rotas do painel ----------------


def _montar(anonimizador="padrao"):
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    with fabrica() as s:
        s.add(Conta(rotulo="conta_itau", tipo="conta"))
        s.add(Conta(rotulo="cartao_itau", tipo="cartao"))
        s.flush()
        _mensal(s, "STREAMING", 3990)
        _parcela(s, "LOJA A", 10000, 2, 5)
        s.commit()
    if anonimizador == "padrao":
        anonimizador = Anonimizador({"CPF_DEMO": "111.444.777-35"})
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), limite_mensal=5000)
    app = criar_app(config, fabrica, hoje=lambda: HOJE, hosts_extras=["testserver"], anonimizador=anonimizador,
                    exigir_acesso=False)  # fmt: skip
    return TestClient(app)


def test_mentor_le_assinaturas_parcelas_e_boletos():
    c = _montar()
    d = c.get("/api/mentor").json()
    assert d["boletos"] == [] and d["boletos_pagos"] == []
    assert d["assinaturas"] == [{"nome": "STREAMING", "valor_mensal_centavos": 3990, "por_ano_centavos": 47880}]
    assert d["parcelamentos"] == [{"loja": "LOJA A", "valor_centavos": 10000, "restantes": 3, "total": 5}]


def test_ciclo_de_um_boleto_pelo_painel_e_a_projecao_muda():
    c = _montar()
    r = c.post("/api/boletos/novo", json={**OK, "descricao": "Escola", "valor_centavos": 40000, "vencimento": "2026-12-28"})
    assert r.status_code == 200
    (b,) = r.json()["boletos"]
    assert (b["descricao"], b["valor_centavos"], b["vencimento"], b["atrasado"], b["pago_em"]) == ("Escola", 40000, "2026-12-28", False, None)
    dez = c.get("/api/projecao").json()["meses"][0]
    assert any(i["origem"] == "boleto" and i["valor_centavos"] == 40000 for i in dez["itens"])
    assert dez["previsto_centavos"] is not None and dez["sobra_centavos"] == 500000 - dez["previsto_centavos"]
    r = c.post("/api/boletos/pagar", json={**OK, "id": b["id"]}).json()
    assert r["boletos"] == [] and r["boletos_pagos"][0]["pago_em"] == "2026-12-15"
    assert not any(i["origem"] == "boleto" for i in c.get("/api/projecao").json()["meses"][0]["itens"])
    r = c.post("/api/boletos/desfazer", json={**OK, "id": b["id"]}).json()
    assert len(r["boletos"]) == 1 and r["boletos_pagos"] == []
    r = c.post("/api/boletos/apagar", json={**OK, "id": b["id"]}).json()
    assert r["boletos"] == []


def test_boleto_atrasado_aparece_marcado():
    c = _montar()
    r = c.post("/api/boletos/novo", json={**OK, "descricao": "Luz", "valor_centavos": 100, "vencimento": "2026-12-01"})
    assert r.json()["boletos"][0]["atrasado"] is True


def test_boleto_passa_pelo_anonimizador_e_falha_fechado():
    c = _montar()
    r = c.post("/api/boletos/novo", json={**OK, "descricao": "x 111.444.777-35", "valor_centavos": 100, "vencimento": "2026-12-20"})
    assert r.status_code == 200 and "111.444.777-35" not in str(r.json()) and "[CPF DEMO]" in r.json()["boletos"][0]["descricao"]
    sem = _montar(anonimizador=None)
    r = sem.post("/api/boletos/novo", json={**OK, "descricao": "x", "valor_centavos": 100, "vencimento": "2026-12-20"})
    assert r.status_code == 503 and sem.get("/api/mentor").json()["boletos"] == []


@pytest.mark.parametrize(
    "corpo",
    [
        {"descricao": "x", "valor_centavos": 100, "vencimento": "2026-12-20"},  # sem confirmado
        {"descricao": "x", "valor_centavos": 100, "vencimento": "2026-12-20", "confirmado": False},
        {"descricao": "x", "valor_centavos": 100, "vencimento": "2026-12-20", "confirmado": True, "id": 1},
        {"descricao": "", "valor_centavos": 100, "vencimento": "2026-12-20", "confirmado": True},
        {"descricao": "x", "valor_centavos": 0, "vencimento": "2026-12-20", "confirmado": True},
        {"descricao": "x", "valor_centavos": 100, "vencimento": "20/12/2026", "confirmado": True},
        {"descricao": "x", "valor_centavos": 100, "vencimento": "2020-01-01", "confirmado": True},  # muito antigo
    ],
)
def test_boleto_recusa_corpo_ruim(corpo):
    c = _montar()
    assert c.post("/api/boletos/novo", json=corpo).status_code in (400, 422)
    assert c.get("/api/mentor").json()["boletos"] == []


@pytest.mark.parametrize("rota", ["pagar", "desfazer", "apagar"])
def test_rotas_de_referencia_exigem_confirmacao_e_id_valido(rota):
    c = _montar()
    assert c.post(f"/api/boletos/{rota}", json={"id": 1}).status_code == 422
    assert c.post(f"/api/boletos/{rota}", json={**OK, "id": 0}).status_code == 422
    r = c.post(f"/api/boletos/{rota}", json={**OK, "id": 99})
    assert r.status_code == 404 and "erro" in r.json()


def test_rotas_do_mentor_so_com_json_da_mesma_origem():
    c = _montar()
    corpo = {**OK, "descricao": "x", "valor_centavos": 100, "vencimento": "2026-12-20"}
    assert c.post("/api/boletos/novo", content=str(corpo), headers={"Content-Type": "text/plain"}).status_code in (400, 403, 415, 422)
    assert c.post("/api/boletos/novo", json=corpo, headers={"Origin": "https://outro.site"}).status_code == 403


def test_reclassificar_no_painel_traz_a_sugestao_de_regra():
    c = _montar()
    r = c.post("/api/reclassificar", json={**OK, "nome": "STREAMING", "categoria": "lazer e jogos"})
    assert r.status_code == 200 and r.json()["sugestao_de_regra"] is None  # nenhum outro nome parecido


# ---------------- ferramentas da IA ----------------


@pytest.fixture
def financeiro() -> RegistroFerramentas:
    r = RegistroFerramentas()
    registrar_ferramentas(r)
    return r


@pytest.fixture
def contexto(sessao) -> Contexto:
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), limite_mensal=5000)
    return Contexto(sessao=sessao, hoje=HOJE, config=config)


def test_ferramenta_boletos_a_vencer_so_traz_totais(financeiro, contexto, sessao):
    boletos.cadastrar(sessao, "segredo", 10000, HOJE - timedelta(days=1), HOJE)
    boletos.cadastrar(sessao, "outro segredo", 25000, HOJE + timedelta(days=2), HOJE)
    r = financeiro.executar("boletos_a_vencer", {}, contexto)
    assert r["atrasados"] == {"quantidade": 1, "total": {"centavos": 10000, "texto": "R$ 100,00"}}
    assert r["vencem_nos_proximos_dias"]["quantidade"] == 1 and r["vencem_nos_proximos_dias"]["total"]["centavos"] == 25000
    assert "segredo" not in str(r)


def test_ferramenta_assinaturas(financeiro, contexto, sessao):
    _mensal(sessao, "STREAMING", 3990)
    _mensal(sessao, "OUTRO", 1010)
    r = financeiro.executar("assinaturas", {}, contexto)
    assert [(a["nome"], a["por_mes"]["centavos"], a["por_ano"]["centavos"]) for a in r["assinaturas"]] == [
        ("STREAMING", 3990, 47880), ("OUTRO", 1010, 12120)]  # fmt: skip
    assert r["total_por_mes"]["centavos"] == 5000 and "aviso" in r


def test_ferramenta_parcelas_do_cartao(financeiro, contexto, sessao):
    _parcela(sessao, "LOJA A", 10000, 2, 5)
    r = financeiro.executar("parcelas_do_cartao", {}, contexto)
    assert r["parcelamentos"] == [{"loja": "LOJA A", "parcela": {"centavos": 10000, "texto": "R$ 100,00"},
                                   "restantes": 3, "total_de_parcelas": 5}]  # fmt: skip
    assert r["ainda_a_pagar"]["centavos"] == 30000


def test_projecao_da_ia_traz_fixos_boletos_parcelas_e_limite_sem_descricoes(financeiro, contexto, sessao):
    _com_aluguel(sessao)
    boletos.cadastrar(sessao, "escola secreta", 40000, date(2026, 12, 28), HOJE)
    _parcela(sessao, "LOJA SECRETA", 10000, 1, 3)
    r = financeiro.executar("projecao_de_gastos", {}, contexto)
    dez = r["meses"][0]
    assert dez["gastos_fixos_detectados"]["centavos"] == 150000 and dez["boletos"]["centavos"] == 40000
    assert dez["sobra_do_limite"]["centavos"] == 500000 - dez["previsto_para_o_limite"]["centavos"]
    assert dez["acima_do_limite"] is False and r["limite"]["centavos"] == 500000
    assert r["meses"][1]["parcelas_do_cartao_dentro_da_fatura"]["centavos"] == 10000
    assert "secret" not in str(r) and "IMOBILIARIA" not in str(r)


def test_projecao_da_ia_sem_limite_nao_traz_sobra(financeiro, sessao):
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    r = financeiro.executar("projecao_de_gastos", {}, Contexto(sessao=sessao, hoje=HOJE, config=config))
    assert r["limite"] is None and "sobra_do_limite" not in r["meses"][0]


def test_reclassificacao_pela_ia_traz_a_sugestao(financeiro, contexto, sessao):
    for nome in ("CAFEZINHO UM", "CAFEZINHO DOIS"):
        _nome(sessao, nome)
    r = financeiro.executar("reclassificar_categoria", {"nome": "cafezinho um", "categoria": "mercado e alimentação"},
                            contexto, confirmado=True)  # fmt: skip
    assert r["sugestao_de_regra"]["palavra"] == "cafezinho" and r["sugestao_de_regra"]["outros_nomes_afetados"] == ["CAFEZINHO DOIS"]
    r = financeiro.executar("reclassificar_categoria", {"nome": "cafezinho dois", "categoria": "mercado e alimentação"},
                            contexto, confirmado=True)  # fmt: skip
    assert "sugestao_de_regra" not in r
