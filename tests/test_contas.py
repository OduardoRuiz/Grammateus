"""Saldo do OFX, próximo salário, 'quanto até o salário', ferramentas, aviso e rotas da aba Contas. Dados FALSOS."""

from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from grammateus.canais import telegram
from grammateus.modulos.avisos.servicos import avisos
from grammateus.modulos.financeiro.ferramentas import registrar_ferramentas
from grammateus.modulos.financeiro.modelos import Boleto, Conta, SaldoDoBanco, Transacao
from grammateus.modulos.financeiro.servicos import importacao, projecao, saldos, salario
from grammateus.modulos.financeiro.servicos.leitor_ofx import ler_ofx
from grammateus.modulos.financeiro.servicos.salario import SalarioInvalido, SalarioNaoDefinido, SaldoNaoDefinido
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import ConfigAvisos, Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import RegistroFerramentas
from grammateus.painel.app import criar_app

HOJE = date(2026, 12, 15)
ABERTURA = date(2026, 12, 1)
CONTA = "conta_itau"
OK = {"confirmado": True}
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


def _t(sessao, dia, centavos, nome=None, operacao="PIX QRS", conta_id=1):
    _n[0] += 1
    sessao.add(Transacao(conta_id=conta_id, data=dia, valor_centavos=centavos, descricao="x", operacao=operacao,
                         contraparte=nome, ocorrencia=_n[0]))  # fmt: skip
    sessao.flush()


def _aberta(sessao, saldo=100000):
    saldos.definir_abertura(sessao, CONTA, ABERTURA, saldo, HOJE)


# ---------------- saldo final do OFX ----------------

OFX = """<OFX>
<BANKACCTFROM>
<ACCTID>98765-4
</BANKACCTFROM>
<BANKTRANLIST>
<STMTTRN>
<DTPOSTED>20261207100000[-03:EST]
<TRNAMT>-4.00
<FITID>1
<MEMO>PIX TRANSF FULANO
</STMTTRN>
</BANKTRANLIST>
{saldo}
</OFX>
"""


def test_le_o_saldo_final_do_ofx():
    e = ler_ofx(OFX.format(saldo="<LEDGERBAL>\n<BALAMT>1.234,56\n<DTASOF>20261208120000[-03:EST]\n</LEDGERBAL>"))
    assert (e.saldo_final_centavos, e.saldo_final_em) == (123456, date(2026, 12, 8))
    e = ler_ofx(OFX.format(saldo="<LEDGERBAL>\n<BALAMT>-50.25\n<DTASOF>20261208\n<AVAILBAL>\n<BALAMT>9\n<DTASOF>20261209"))
    assert (e.saldo_final_centavos, e.saldo_final_em) == (-5025, date(2026, 12, 8))  # pega o LEDGERBAL, não o AVAILBAL


@pytest.mark.parametrize(
    "saldo",
    ["", "<LEDGERBAL>\n<BALAMT>10.00\n</LEDGERBAL>", "<LEDGERBAL>\n<DTASOF>20261208\n</LEDGERBAL>",
     "<LEDGERBAL>\n<BALAMT>abc\n<DTASOF>20261208\n</LEDGERBAL>", "<LEDGERBAL>\n<BALAMT>10.00\n<DTASOF>2026\n</LEDGERBAL>",
     "<AVAILBAL>\n<BALAMT>10.00\n<DTASOF>20261208\n</AVAILBAL>"],
)  # fmt: skip
def test_saldo_do_ofx_e_opcional_e_nunca_derruba_a_leitura(saldo):
    e = ler_ofx(OFX.format(saldo=saldo))
    assert e.saldo_final_centavos is None and e.saldo_final_em is None and len(e.transacoes) == 1


def _arquivo(saldo: str, dia="20261207", valor="-4.00") -> bytes:
    return OFX.format(saldo=saldo).replace("20261207", dia).replace("-4.00", valor).encode("cp1252")


def test_importar_guarda_o_saldo_do_banco_e_a_previa_nao_grava(sessao):
    anon = Anonimizador({"conta_itau": "98765-4"})
    conteudo = _arquivo("<LEDGERBAL>\n<BALAMT>100.00\n<DTASOF>20261208\n</LEDGERBAL>")
    preparo = importacao.preparar_ofx(sessao, anon, conteudo)
    assert preparo.saldo_do_banco == (date(2026, 12, 8), 10000)
    importacao.previa_extrato(sessao, preparo)
    assert sessao.query(SaldoDoBanco).count() == 0
    importacao.gravar_preparo(sessao, preparo, HOJE)
    (s,) = sessao.query(SaldoDoBanco).all()
    assert (s.data, s.saldo_centavos) == (date(2026, 12, 8), 10000)
    outro = _arquivo("<LEDGERBAL>\n<BALAMT>250.00\n<DTASOF>20261208\n</LEDGERBAL>", valor="-9.00")
    importacao.importar_ofx(sessao, anon, outro, HOJE)  # outro arquivo, mesma data: atualiza, não duplica
    (s,) = sessao.query(SaldoDoBanco).all()
    assert s.saldo_centavos == 25000


def test_arquivo_sem_saldo_nao_grava_nada_de_saldo(sessao):
    anon = Anonimizador({"conta_itau": "98765-4"})
    importacao.importar_ofx(sessao, anon, _arquivo(""), HOJE)
    assert sessao.query(SaldoDoBanco).count() == 0


# ---------------- próximo salário ----------------


def test_salario_grava_le_troca_e_apaga(sessao):
    assert salario.proximo_salario(sessao) == (None, None)
    salario.definir_salario(sessao, date(2027, 1, 31), 680000, HOJE)
    assert salario.proximo_salario(sessao) == (date(2027, 1, 31), 680000)
    salario.definir_salario(sessao, date(2027, 1, 20), None, HOJE)  # troca: o valor antigo some
    assert salario.proximo_salario(sessao) == (date(2027, 1, 20), None)
    salario.definir_salario(sessao, None, None, HOJE)
    assert salario.proximo_salario(sessao) == (None, None)


@pytest.mark.parametrize(
    "data, valor",
    [(HOJE, None), (HOJE - timedelta(days=1), None), (HOJE + timedelta(days=121), None),
     (HOJE + timedelta(days=5), 0), (HOJE + timedelta(days=5), 100_000_001)],
)  # fmt: skip
def test_salario_recusa_e_nao_apaga_o_antigo_pela_metade(sessao, data, valor):
    with pytest.raises(SalarioInvalido):
        salario.definir_salario(sessao, data, valor, HOJE)
    salario.definir_salario(sessao, HOJE + timedelta(days=120), 100_000_000, HOJE)  # os limites valem
    salario.definir_salario(sessao, HOJE + timedelta(days=1), 1, HOJE)


# ---------------- quanto até o salário ----------------


def _calcular(sessao, dia_salario=date(2027, 1, 14)):
    salario.definir_salario(sessao, dia_salario, None, HOJE)
    return salario.quanto_ate_o_salario(sessao, HOJE, 3)


def test_precisa_de_salario_e_de_saldo(sessao):
    with pytest.raises(SalarioNaoDefinido):
        salario.quanto_ate_o_salario(sessao, HOJE, 3)
    salario.definir_salario(sessao, HOJE + timedelta(days=5), None, HOJE)
    with pytest.raises(SaldoNaoDefinido):
        salario.quanto_ate_o_salario(sessao, HOJE, 3)
    _aberta(sessao)
    salario.quanto_ate_o_salario(sessao, HOJE, 3)
    with pytest.raises(SalarioNaoDefinido):  # o dia do salário chegou: a data cadastrada não vale mais
        salario.quanto_ate_o_salario(sessao, HOJE + timedelta(days=5), 3)


def test_sem_compromissos_divide_o_saldo_pelos_dias(sessao):
    _aberta(sessao, 100000)
    r = _calcular(sessao)
    assert (r.dias, r.saldo_centavos, r.compromissos, r.disponivel_centavos, r.por_dia_centavos) == (30, 100000, (), 100000, 3333)


def test_boletos_antes_do_salario_entram_e_os_outros_nao(sessao):
    _aberta(sessao, 100000)
    sessao.add_all([
        Boleto(descricao="Luz", valor_centavos=10000, vencimento=date(2026, 12, 20)),
        Boleto(descricao="Atrasado", valor_centavos=5000, vencimento=date(2026, 12, 1)),
        Boleto(descricao="No dia", valor_centavos=7000, vencimento=date(2027, 1, 14)),  # no dia do salário: não entra
        Boleto(descricao="Depois", valor_centavos=9000, vencimento=date(2027, 1, 20)),
        Boleto(descricao="Pago", valor_centavos=8000, vencimento=date(2026, 12, 18), pago_em=date(2026, 12, 10)),
    ])  # fmt: skip
    sessao.flush()
    r = _calcular(sessao)
    assert sorted((c.tipo, c.nome, c.valor_centavos) for c in r.compromissos) == [("boleto", "Atrasado", 5000), ("boleto", "Luz", 10000)]
    assert r.compromissos_centavos == 15000 and r.disponivel_centavos == 85000


def test_cartao_fatura_aberta_e_fechada(sessao):
    _aberta(sessao, 100000)
    _t(sessao, date(2026, 12, 10), -20000, conta_id=2)  # compra desta fatura (depois do fechamento de 3/12)
    _t(sessao, date(2026, 11, 20), -30000, conta_id=2)  # fatura que já fechou
    r = _calcular(sessao)
    tipos = {c.tipo: c.valor_centavos for c in r.compromissos}
    assert tipos == {"fatura_aberta": 20000, "fatura_fechada": 30000} and r.disponivel_centavos == 50000
    _t(sessao, date(2026, 12, 8), -30000, operacao="FATURA PAGA")  # a conta pagou a fechada
    r = _calcular(sessao)
    assert {c.tipo for c in r.compromissos} == {"fatura_aberta"}
    assert r.saldo_centavos == 70000 and r.disponivel_centavos == 50000  # o pagamento já saiu do saldo


def test_fatura_fechada_a_pagar_so_com_compras_e_sem_pagamento(sessao):
    assert projecao.fatura_fechada_a_pagar(sessao, HOJE, 3) == 0
    _t(sessao, date(2026, 11, 4), -1000, conta_id=2)  # 1º dia da fatura que fechou em 3/12
    _t(sessao, date(2026, 11, 3), -9999, conta_id=2)  # é da fatura anterior: fora
    _t(sessao, date(2026, 12, 3), -2000, conta_id=2)  # último dia dela
    _t(sessao, date(2026, 12, 4), -7777, conta_id=2)  # é da aberta: fora
    assert projecao.fatura_fechada_a_pagar(sessao, HOJE, 3) == 3000
    _t(sessao, date(2026, 12, 3), -500, operacao="FATURA PAGA")  # no dia do fechamento ainda não é o pagamento dela
    assert projecao.fatura_fechada_a_pagar(sessao, HOJE, 3) == 3000
    _t(sessao, date(2026, 12, 4), -3000, operacao="FATURA PAGA")
    assert projecao.fatura_fechada_a_pagar(sessao, HOJE, 3) == 0
    _t(sessao, date(2026, 12, 6), -3000, operacao="FATURA PAGA", conta_id=2)  # no cartão não é pagamento da conta
    assert projecao.fatura_fechada_a_pagar(sessao, HOJE, 3) == 0


def _fixo(sessao, nome="ALUGUEL", centavos=100000, operacao="PIX QRS"):
    for m in (9, 10, 11):
        _t(sessao, date(2026, m, 5), -centavos, nome=nome, operacao=operacao)


def test_fixos_pendentes_contam_uma_vez_por_mes_ate_o_salario(sessao):
    _aberta(sessao, 500000)
    _fixo(sessao)
    r = _calcular(sessao, date(2026, 12, 30))  # só o resto de dezembro
    assert [(c.tipo, c.nome, c.valor_centavos) for c in r.compromissos] == [("fixo", "ALUGUEL", 100000)]
    r = _calcular(sessao, date(2027, 1, 14))  # dezembro (pendente) e janeiro (dia 5 < 14)
    assert [c.tipo for c in r.compromissos] == ["fixo", "fixo"] and r.compromissos_centavos == 200000
    r = _calcular(sessao, date(2027, 1, 5))  # o salário cai no dia do fixo: o de janeiro fica de fora
    assert len(r.compromissos) == 1
    r = _calcular(sessao, date(2027, 1, 6))
    assert len(r.compromissos) == 2


def test_fixo_ja_pago_no_mes_e_a_fatura_fixa_ficam_de_fora(sessao):
    _aberta(sessao, 500000)
    _fixo(sessao)
    _fixo(sessao, nome=None, centavos=50000, operacao="FATURA PAGA")  # a fatura é tratada à parte
    _t(sessao, date(2026, 12, 5), -100000, nome="ALUGUEL", operacao="PIX QRS")  # o aluguel de dezembro já saiu
    r = _calcular(sessao, date(2026, 12, 30))
    assert r.compromissos == ()


def test_sobra_negativa_nao_vira_valor_por_dia_negativo(sessao):
    _aberta(sessao, 1000)
    sessao.add(Boleto(descricao="Grande", valor_centavos=5000, vencimento=date(2026, 12, 20)))
    sessao.flush()
    r = _calcular(sessao)
    assert r.disponivel_centavos == -4000 and r.por_dia_centavos == 0


def test_dias_ate_o_salario_e_o_valor_esperado(sessao):
    _aberta(sessao, 90000)
    salario.definir_salario(sessao, HOJE + timedelta(days=3), 680000, HOJE)
    r = salario.quanto_ate_o_salario(sessao, HOJE, 3)
    assert (r.dias, r.salario_esperado_centavos, r.por_dia_centavos, r.salario_em) == (3, 680000, 30000, HOJE + timedelta(days=3))


# ---------------- ferramentas da IA ----------------


@pytest.fixture
def contexto(sessao):
    return Contexto(sessao=sessao, hoje=HOJE, config=Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente")))


@pytest.fixture
def ferramentas():
    r = RegistroFerramentas()
    registrar_ferramentas(r)
    return r


def test_ferramenta_saldo_da_conta(sessao, contexto, ferramentas):
    r = ferramentas.executar("saldo_da_conta", {}, contexto)
    assert r["contas"][0]["saldo"] is None and r["contas"][0]["saldo_de_abertura_definido"] is False
    _aberta(sessao, 123456)
    saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 123000, 123456, HOJE)
    c = ferramentas.executar("saldo_da_conta", {}, contexto)["contas"][0]
    assert c["saldo"]["centavos"] == 123000 and c["ultima_conciliacao"] == "2026-12-10" and c["dias_sem_conciliar"] == 5
    assert c["diferenca_da_ultima_conciliacao"]["centavos"] == -456


def test_ferramenta_quanto_ate_o_salario(sessao, contexto, ferramentas):
    from grammateus.nucleo.ferramentas import ArgumentosInvalidos  # noqa: F401

    with pytest.raises(SalarioNaoDefinido):
        ferramentas.executar("quanto_ate_o_salario", {}, contexto)
    _aberta(sessao, 90000)
    salario.definir_salario(sessao, HOJE + timedelta(days=3), None, HOJE)
    r = ferramentas.executar("quanto_ate_o_salario", {}, contexto)
    assert r["dias_ate_o_salario"] == 3 and r["por_dia"]["centavos"] == 30000 and r["proximo_salario_em"] == "2026-12-18"
    with pytest.raises(Exception):  # a IA não manda "hoje" nem nada: argumentos extras são recusados
        ferramentas.executar("quanto_ate_o_salario", {"hoje": "2026-01-01"}, contexto)


def test_saldo_nunca_vai_para_o_telegram():
    nomes = {d["function"]["name"] for d in telegram.registro_do_telegram().descricoes()}
    assert "saldo_da_conta" not in nomes and "quanto_ate_o_salario" not in nomes
    assert "saldo_da_conta" not in telegram.FERRAMENTAS_AGREGADAS and "quanto_ate_o_salario" not in telegram.FERRAMENTAS_AGREGADAS


# ---------------- aviso de conta sem conciliar ----------------


def _cfg(**mudar) -> ConfigAvisos:
    base = dict(limite=True, resumo_semanal=True, contratos=True, extrato=True, percentuais=(80, 100),
                dias_contratos=(60, 30), dias_extrato=7, silencio_inicio=22, silencio_fim=7)  # fmt: skip
    return ConfigAvisos(**{**base, **mudar})


def test_aviso_de_conta_sem_conciliar(sessao):
    assert avisos.avisos_da_conciliacao(sessao, _cfg(), HOJE) == []  # sem abertura, nada a conferir
    _aberta(sessao)
    assert avisos.avisos_da_conciliacao(sessao, _cfg(), ABERTURA + timedelta(days=14)) == []  # 14 dias: ainda não
    (a,) = avisos.avisos_da_conciliacao(sessao, _cfg(), ABERTURA + timedelta(days=15))
    assert a.marca == "conciliacao:conta_itau:2026-12-01" and "15 dias" in a.texto and CONTA in a.texto
    assert "R$" not in a.texto and not any(ch.isdigit() for ch in a.texto.replace("15", ""))  # nenhum valor na mensagem
    assert avisos.avisos_da_conciliacao(sessao, _cfg(conciliacao=False), HOJE + timedelta(days=60)) == []
    assert avisos.avisos_da_conciliacao(sessao, _cfg(dias_conciliacao=30), ABERTURA + timedelta(days=30)) == []
    assert len(avisos.avisos_da_conciliacao(sessao, _cfg(dias_conciliacao=30), ABERTURA + timedelta(days=31))) == 1
    saldos.conciliar(sessao, CONTA, date(2026, 12, 10), 100000, 100000, HOJE)  # conciliou: a contagem recomeça
    assert avisos.avisos_da_conciliacao(sessao, _cfg(), date(2026, 12, 24)) == []
    (b,) = avisos.avisos_da_conciliacao(sessao, _cfg(), date(2026, 12, 25))
    assert b.marca == "conciliacao:conta_itau:2026-12-10"


def test_aviso_sai_uma_vez_pelo_laco_dos_avisos(sessao):
    _aberta(sessao)
    enviados: list[str] = []
    agora = datetime(2026, 12, 20, 10, 0)
    primeiro = avisos.enviar_avisos(sessao, _cfg(extrato=False), None, agora, enviados.append)
    segundo = avisos.enviar_avisos(sessao, _cfg(extrato=False), None, agora, enviados.append)
    assert (primeiro, segundo) == (1, 0) and "não confere a conta conta_itau" in enviados[0]


# ---------------- rotas ----------------


def _montar(anonimizador="padrao", abertura=True):
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    with fabrica() as s:
        s.add(Conta(rotulo=CONTA, tipo="conta"))
        s.add(Conta(rotulo="cartao_itau", tipo="cartao"))
        s.flush()
        if abertura:
            saldos.definir_abertura(s, CONTA, ABERTURA, 100000, HOJE)
        _t(s, date(2026, 12, 3), -2500)
        s.commit()
    if anonimizador == "padrao":
        anonimizador = Anonimizador({"CPF_DEMO": "111.444.777-35"})
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    app = criar_app(config, fabrica, hoje=lambda: HOJE, hosts_extras=["testserver"], anonimizador=anonimizador, exigir_acesso=False)
    return TestClient(app)


def test_estado_inicial_e_sem_conta():
    c = _montar()
    d = c.get("/api/contas").json()
    (conta,) = d["contas"]
    assert (conta["conta"], conta["saldo_centavos"], conta["abertura_centavos"], conta["ultima_data"]) == (CONTA, 97500, 100000, None)
    assert conta["dias_para_avisar"] == 14 and conta["historico"] == [] and d["hoje"] == "2026-12-15"
    assert d["salario"]["disponivel"] is False and "salário" in d["salario"]["motivo"]
    sem = _montar(abertura=False).get("/api/contas").json()["contas"][0]
    assert sem["saldo_centavos"] is None and sem["abertura_data"] is None


def test_ciclo_completo_pelo_painel():
    c = _montar(abertura=False)
    r = c.post("/api/contas/abertura", json={**OK, "conta": CONTA, "data": "2026-12-01", "saldo_centavos": 100000})
    assert r.status_code == 200 and r.json()["contas"][0]["saldo_centavos"] == 97500
    p = c.post("/api/contas/conciliar/previa", json={"conta": CONTA, "data": "2026-12-10", "saldo_banco_centavos": 97000})
    assert p.status_code == 200 and p.json()["diferenca_centavos"] == -500 and p.json()["saldo_calculado_centavos"] == 97500
    assert c.get("/api/contas").json()["contas"][0]["historico"] == []  # a prévia não gravou
    r = c.post("/api/contas/conciliar", json={**OK, "conta": CONTA, "data": "2026-12-10", "saldo_banco_centavos": 97000,
                                             "saldo_calculado_centavos": 97500})  # fmt: skip
    conta = r.json()["contas"][0]
    assert conta["saldo_centavos"] == 97000 and conta["ultima_diferenca_centavos"] == -500 and conta["historico"][0]["desfeita"] is False
    r = c.post("/api/contas/manual/novo", json={**OK, "conta": CONTA, "data": "2026-12-12", "tipo": "retirada", "valor_centavos": 1000,
                                               "motivo": "saque"})  # fmt: skip
    assert r.json()["contas"][0]["saldo_centavos"] == 96000
    e = c.get("/api/contas/extrato", params={"conta": CONTA, "inicio": "2026-12-01", "fim": "2026-12-15"}).json()
    assert [(ln["descricao"], ln["origem"], ln["saldo_apos_centavos"]) for ln in e["linhas"]] == [
        ("x", "extrato", 97500), ("Ajuste de conciliação", "ajuste", 97000), ("saque", "manual", 96000),
    ]  # fmt: skip
    assert (e["saldo_inicial_centavos"], e["entradas_centavos"], e["saidas_centavos"], e["saldo_final_centavos"]) == (100000, 0, 3500, 96000)
    assert e["ajustes_centavos"] == -500  # o ajuste fica fora de entradas e saídas, e inicial + fluxo + ajustes = final
    manual = next(ln for ln in e["linhas"] if ln["origem"] == "manual")
    r = c.post("/api/contas/manual/apagar", json={**OK, "id": manual["id_manual"]})
    assert r.json()["contas"][0]["saldo_centavos"] == 97000
    r = c.post("/api/contas/conciliar/desfazer", json={**OK, "conta": CONTA})
    conta = r.json()["contas"][0]
    assert conta["saldo_centavos"] == 97500 and conta["ultima_data"] is None and conta["historico"][0]["desfeita"] is True


def test_extrato_usa_os_ultimos_30_dias_quando_nao_ha_periodo():
    c = _montar()
    e = c.get("/api/contas/extrato", params={"conta": CONTA}).json()
    assert (e["inicio"], e["fim"]) == ("2026-12-02", "2026-12-15")  # os 30 dias começariam antes da abertura
    assert c.get("/api/contas/extrato", params={"conta": "nao_existe"}).status_code == 404
    assert c.get("/api/contas/extrato", params={"conta": CONTA, "inicio": "2026-12-10", "fim": "2026-12-01"}).status_code == 422
    assert c.get("/api/contas/extrato").status_code == 422


def test_conciliar_com_calculado_desatualizado_da_409_e_nao_grava():
    c = _montar()
    r = c.post("/api/contas/conciliar", json={**OK, "conta": CONTA, "data": "2026-12-10", "saldo_banco_centavos": 97500,
                                             "saldo_calculado_centavos": 1})  # fmt: skip
    assert r.status_code == 409 and "erro" in r.json()
    assert c.get("/api/contas").json()["contas"][0]["historico"] == []


def test_motivo_do_lancamento_passa_pelo_anonimizador_e_falha_fechado():
    c = _montar()
    corpo = {**OK, "conta": CONTA, "data": "2026-12-12", "tipo": "entrada", "valor_centavos": 1000, "motivo": "x 111.444.777-35"}
    assert c.post("/api/contas/manual/novo", json=corpo).status_code == 200
    e = c.get("/api/contas/extrato", params={"conta": CONTA}).json()
    assert "111.444.777-35" not in str(e) and "[CPF DEMO]" in str(e)
    sem = _montar(anonimizador=None)
    r = sem.post("/api/contas/manual/novo", json=corpo)
    assert r.status_code == 503 and sem.get("/api/contas").json()["contas"][0]["saldo_centavos"] == 97500


@pytest.mark.parametrize(
    "rota, corpo",
    [
        ("abertura", {"conta": CONTA, "data": "2026-12-01", "saldo_centavos": 1}),
        ("conciliar", {"conta": CONTA, "data": "2026-12-10", "saldo_banco_centavos": 1, "saldo_calculado_centavos": 1}),
        ("conciliar/desfazer", {"conta": CONTA}),
        ("manual/novo", {"conta": CONTA, "data": "2026-12-12", "tipo": "entrada", "valor_centavos": 1, "motivo": "x"}),
        ("manual/apagar", {"id": 1}),
        ("salario", {"data": "2026-12-30"}),
    ],
)
def test_rotas_que_gravam_exigem_confirmacao_e_recusam_campo_extra(rota, corpo):
    c = _montar()
    caminho = f"/api/contas/{rota}"
    assert c.post(caminho, json=corpo).status_code == 422  # sem confirmado
    assert c.post(caminho, json={**corpo, "confirmado": False}).status_code == 422
    assert c.post(caminho, json={**corpo, "confirmado": True, "extra": 1}).status_code == 422
    assert c.post(caminho, content="{}", headers={"Content-Type": "text/plain"}).status_code in (403, 415, 422)
    assert c.post(caminho, json={**corpo, "confirmado": True}, headers={"Origin": "https://outro.site"}).status_code == 403


@pytest.mark.parametrize(
    "rota, corpo",
    [
        ("abertura", {"conta": CONTA, "data": "2026-12-01", "saldo_centavos": 100_000_001}),
        ("abertura", {"conta": "", "data": "2026-12-01", "saldo_centavos": 1}),
        ("conciliar/previa", {"conta": CONTA, "data": "ontem", "saldo_banco_centavos": 1}),
        ("conciliar/previa", {"conta": CONTA, "data": "2026-12-10", "saldo_banco_centavos": -100_000_001}),
        ("manual/novo", {"conta": CONTA, "data": "2026-12-12", "tipo": "entrada", "valor_centavos": 0, "motivo": "x"}),
        ("manual/novo", {"conta": CONTA, "data": "2026-12-12", "tipo": "pix", "valor_centavos": 1, "motivo": "x"}),
        ("manual/novo", {"conta": CONTA, "data": "2026-12-12", "tipo": "entrada", "valor_centavos": 1, "motivo": "x" * 201}),
        ("manual/apagar", {"id": 0}),
        ("salario", {"data": "2026-12-30", "valor_centavos": 0}),
    ],
)
def test_rotas_recusam_corpo_ruim(rota, corpo):
    c = _montar()
    assert c.post(f"/api/contas/{rota}", json={**OK, **corpo}).status_code == 422
    assert c.get("/api/contas").json()["contas"][0]["saldo_centavos"] == 97500


def test_erros_de_negocio_viram_json_com_o_status_certo():
    c = _montar()
    r = c.post("/api/contas/abertura", json={**OK, "conta": "cartao_itau", "data": "2026-12-01", "saldo_centavos": 1})
    assert r.status_code == 404 and "erro" in r.json()
    r = c.post("/api/contas/manual/novo", json={**OK, "conta": CONTA, "data": "2026-12-01", "tipo": "entrada", "valor_centavos": 1, "motivo": "x"})
    assert r.status_code == 422 and "fechado" in r.json()["erro"]  # o dia da abertura já está fechado
    assert c.post("/api/contas/manual/apagar", json={**OK, "id": 99}).status_code == 404
    assert c.post("/api/contas/conciliar/desfazer", json={**OK, "conta": CONTA}).status_code == 422  # nada a desfazer
    assert c.post("/api/contas/conciliar/previa", json={"conta": CONTA, "data": "2026-12-01", "saldo_banco_centavos": 1}).status_code == 422


def test_salario_pelo_painel_e_calculo_no_estado():
    c = _montar()
    r = c.post("/api/contas/salario", json={**OK, "data": "2027-01-14", "valor_centavos": 680000})
    s = r.json()["salario"]
    assert (s["data"], s["valor_centavos"], s["disponivel"], s["dias"], s["saldo_centavos"]) == ("2027-01-14", 680000, True, 30, 97500)
    assert s["disponivel_centavos"] == 97500 and s["por_dia_centavos"] == 3250 and s["compromissos"] == []
    r = c.post("/api/contas/salario", json={**OK, "data": "2026-12-15"})  # hoje não vale
    assert r.status_code == 422
    r = c.post("/api/contas/salario", json={**OK, "data": None})
    assert r.json()["salario"]["data"] is None and r.json()["salario"]["disponivel"] is False
    sem = _montar(abertura=False)
    sem.post("/api/contas/salario", json={**OK, "data": "2027-01-14"})
    s = sem.get("/api/contas").json()["salario"]
    assert s["disponivel"] is False and "abertura" in s["motivo"]


def test_a_aba_e_o_script_estao_na_pagina():
    c = _montar()
    html = c.get("/").text
    for ident in ("contas-conta", "abertura-form", "conciliar-form", "conciliar-aceitar", "conciliar-desfazer", "manual-form", "extrato-form", "salario-form"):
        assert f'id="{ident}"' in html
    assert "/estaticos/contas.js" in html
    js = c.get("/estaticos/contas.js").text
    assert "innerHTML" not in js and "confirmado: true" in js  # textContent sempre, e grava só confirmando


# ---------------- bordas do cálculo até o salário (mutação) ----------------


def test_fixos_atravessam_varios_meses_no_meio_do_ano(sessao):
    hoje = date(2026, 11, 15)
    saldos.definir_abertura(sessao, CONTA, date(2026, 11, 1), 500000, hoje)
    for m in (8, 9, 10):
        _t(sessao, date(2026, m, 5), -100000, nome="ALUGUEL")
    salario.definir_salario(sessao, date(2027, 1, 14), None, hoje)
    r = salario.quanto_ate_o_salario(sessao, hoje, 3)
    assert [c.tipo for c in r.compromissos] == ["fixo", "fixo", "fixo"]  # novembro, dezembro e janeiro


def test_compras_de_um_centavo_do_cartao_contam(sessao):
    _aberta(sessao, 100000)
    _t(sessao, date(2026, 12, 10), -1, conta_id=2)  # fatura aberta
    _t(sessao, date(2026, 11, 20), -1, conta_id=2)  # fatura fechada
    r = _calcular(sessao)
    assert sorted((c.tipo, c.valor_centavos) for c in r.compromissos) == [("fatura_aberta", 1), ("fatura_fechada", 1)]


def test_salario_amanha_com_saldo_zero_nao_inventa_um_centavo_por_dia(sessao):
    _aberta(sessao, 0)
    salario.definir_salario(sessao, HOJE + timedelta(days=1), None, HOJE)
    r = salario.quanto_ate_o_salario(sessao, HOJE, 3)
    assert (r.dias, r.disponivel_centavos, r.por_dia_centavos) == (1, 0, 0)


# ---------------- limites de validação das rotas (mutação) ----------------

_VALIDOS = {
    "abertura": {"data": "2026-12-01", "saldo_centavos": 1},
    "conciliar/previa": {"data": "2026-12-10", "saldo_banco_centavos": 1},
    "conciliar": {"data": "2026-12-10", "saldo_banco_centavos": 1, "saldo_calculado_centavos": 1},
    "conciliar/desfazer": {},
    "manual/novo": {"data": "2026-12-12", "tipo": "entrada", "valor_centavos": 1, "motivo": "x"},
}


@pytest.mark.parametrize("rota", list(_VALIDOS))
def test_nome_da_conta_aceita_de_1_a_80_caracteres(rota):
    c = _montar()
    caminho = f"/api/contas/{rota}"

    def mandar(conta):
        corpo = {**_VALIDOS[rota], "conta": conta}
        return c.post(caminho, json=corpo if rota == "conciliar/previa" else {**OK, **corpo})

    assert mandar("a").status_code == 404  # 1 caractere passa pela validação e o serviço diz que a conta não existe
    assert mandar("a" * 80).status_code == 404
    assert mandar("a" * 81).status_code == 422 and mandar("a" * 81).json()["campos"] == ["conta"]
    assert mandar("").status_code == 422


def test_motivo_digitado_vai_ate_200_e_o_servico_corta_em_60():
    c = _montar()
    base = {**OK, "conta": CONTA, "data": "2026-12-12", "tipo": "entrada", "valor_centavos": 1}
    r = c.post("/api/contas/manual/novo", json={**base, "motivo": "x" * 200})
    assert r.status_code == 422 and "campos" not in r.json()  # passou pela validação; o serviço recusou (mais de 60)
    r = c.post("/api/contas/manual/novo", json={**base, "motivo": "x" * 201})
    assert r.status_code == 422 and r.json()["campos"] == ["motivo"]  # a validação recusou antes
    r = c.post("/api/contas/manual/novo", json={**base, "motivo": "x" * 60})
    assert r.status_code == 200


def test_id_e_valor_do_salario_aceitam_o_minimo_de_um():
    c = _montar()
    r = c.post("/api/contas/manual/apagar", json={**OK, "id": 1})
    assert r.status_code == 404 and "campos" not in r.json()  # id 1 passa pela validação (não existe)
    r = c.post("/api/contas/salario", json={**OK, "data": "2026-12-30", "valor_centavos": 1})
    assert r.status_code == 200 and r.json()["salario"]["valor_centavos"] == 1


def test_extrato_sem_periodo_olha_os_ultimos_30_dias_exatos():
    c = _montar(abertura=False)
    c.post("/api/contas/abertura", json={**OK, "conta": CONTA, "data": "2026-10-01", "saldo_centavos": 0})
    e = c.get("/api/contas/extrato", params={"conta": CONTA}).json()
    assert (e["inicio"], e["fim"]) == ("2026-11-15", "2026-12-15")
