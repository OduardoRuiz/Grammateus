"""Testes dos gastos fixos e do mentor (quanto posso gastar). Dados FALSOS.

Cenário base, com hoje = 15/12/2026 (meses analisados: set, out e nov de 2026):
  COMGAS        set 8000 (3000 + 5000, dias 5 e 20), out 8500, nov 7600  -> fixo, 8000, dia 5
  LUZ           set 20000, out 21000, nov 20000                          -> fixo, 20000, dia 10
  FATURA PAGA   set 40000, out 90000, nov 60000 (varia, mas é exceção)   -> fixo, 60000, dia 12
  MERCADO BOM   só set e out                                             -> NÃO é fixo
  FLAVIO        1000, 50000, 2000 (valores muito diferentes)              -> NÃO é fixo
Em dezembro até hoje: LUZ 20500 (dia 10) e MERCADO 10000 (dia 3) = saiu 30500.
"""

from datetime import date
from pathlib import Path

import pytest

from grammateus.modulos.financeiro.modelos import Conta, Transacao
from grammateus.modulos.financeiro.servicos.orcamento import LimiteNaoDefinido, situacao_do_mes
from grammateus.modulos.financeiro.servicos.recorrentes import detectar_fixos
from grammateus.modulos.financeiro.ferramentas import registrar_ferramentas
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import ArgumentosInvalidos, RegistroFerramentas

HOJE = date(2026, 12, 15)
LIMITE = 400000
_contador = [0]


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        yield s


def _lanca(sessao, dia: date, centavos: int, nome: str | None = None, operacao: str = "PIX TRANSF"):
    """Lança um gasto (centavos positivos = saída). 'nome' vira a contraparte."""
    _contador[0] += 1
    sessao.add(
        Transacao(
            conta_id=1, data=dia, valor_centavos=-centavos, descricao="x",
            operacao=operacao, contraparte=nome, ocorrencia=_contador[0],
        )
    )  # fmt: skip
    sessao.flush()


def _fatura(sessao, dia: date, centavos: int):
    _lanca(sessao, dia, centavos, None, "FATURA PAGA")


@pytest.fixture
def cenario(sessao):
    _lanca(sessao, date(2026, 9, 5), 3000, "COMGAS")
    _lanca(sessao, date(2026, 9, 20), 5000, "COMGAS")
    _lanca(sessao, date(2026, 10, 6), 8500, "COMGAS")
    _lanca(sessao, date(2026, 11, 5), 7600, "COMGAS")
    for mes, valor, dia in ((9, 20000, 10), (10, 21000, 10), (11, 20000, 11)):
        _lanca(sessao, date(2026, mes, dia), valor, "LUZ")
    for mes, valor in ((9, 40000), (10, 90000), (11, 60000)):
        _fatura(sessao, date(2026, mes, 12), valor)
    _lanca(sessao, date(2026, 9, 3), 30000, "MERCADO BOM")
    _lanca(sessao, date(2026, 10, 3), 30000, "MERCADO BOM")
    for mes, valor in ((9, 1000), (10, 50000), (11, 2000)):
        _lanca(sessao, date(2026, mes, 7), valor, "FLAVIO")
    _lanca(sessao, date(2026, 12, 10), 20500, "LUZ")
    _lanca(sessao, date(2026, 12, 3), 10000, "MERCADO BOM")


def _nomes(fixos):
    return [f.nome for f in fixos]


# ---------- gastos fixos ----------


def test_detecta_os_fixos_com_valor_dia_e_pendencia(sessao, cenario):
    fixos = detectar_fixos(sessao, HOJE)
    assert [(f.nome, f.valor_esperado_centavos, f.dia_tipico, f.pago_no_mes_centavos, f.pendente) for f in fixos] == [
        ("COMGAS", 8000, 5, 0, True),
        ("LUZ", 20000, 10, 20500, False),
        ("FATURA PAGA", 60000, 12, 0, True),
    ]  # fmt: skip


def test_sem_dados_nao_ha_fixos(sessao):
    assert detectar_fixos(sessao, HOJE) == []


def test_precisa_aparecer_nos_tres_meses_seguidos(sessao):
    for mes in (8, 9, 10):  # pula novembro, o mês anterior
        _lanca(sessao, date(2026, mes, 5), 5000, "ACADEMIA")
    assert detectar_fixos(sessao, HOJE) == []


def test_tolerancia_de_vinte_por_cento_na_borda(sessao):
    for mes, valor in ((9, 10000), (10, 12000), (11, 10000)):  # exatamente 20%
        _lanca(sessao, date(2026, mes, 5), valor, "NA BORDA")
    for mes, valor in ((9, 10000), (10, 12001), (11, 10000)):  # um centavo acima
        _lanca(sessao, date(2026, mes, 5), valor, "FORA")
    assert _nomes(detectar_fixos(sessao, HOJE)) == ["NA BORDA"]


def test_so_saidas_contam_e_entradas_do_mesmo_nome_sao_ignoradas(sessao):
    for mes in (9, 10, 11):
        _lanca(sessao, date(2026, mes, 5), 5000, "ACADEMIA")
        _lanca(sessao, date(2026, mes, 6), -90000, "ACADEMIA")  # entrada
    [fixo] = detectar_fixos(sessao, HOJE)
    assert fixo.valor_esperado_centavos == 5000


def test_sem_nome_usa_a_operacao(sessao):
    for mes in (9, 10, 11):
        _lanca(sessao, date(2026, mes, 20), 700, None, "IOF")
    assert _nomes(detectar_fixos(sessao, HOJE)) == ["IOF"]


def test_pago_so_conta_ate_hoje(sessao, cenario):
    _lanca(sessao, date(2026, 12, 20), 8000, "COMGAS")  # depois de hoje: ainda não vale
    gas = next(f for f in detectar_fixos(sessao, HOJE) if f.nome == "COMGAS")
    assert gas.pendente and gas.pago_no_mes_centavos == 0
    _lanca(sessao, date(2026, 12, 15), 8200, "COMGAS")  # no próprio dia de hoje
    gas = next(f for f in detectar_fixos(sessao, HOJE) if f.nome == "COMGAS")
    assert not gas.pendente and gas.pago_no_mes_centavos == 8200


def test_pago_no_dia_primeiro_do_mes_conta(sessao, cenario):
    _lanca(sessao, date(2026, 12, 1), 8100, "COMGAS")
    gas = next(f for f in detectar_fixos(sessao, HOJE) if f.nome == "COMGAS")
    assert not gas.pendente and gas.pago_no_mes_centavos == 8100


def test_estorno_do_mesmo_nome_nao_conta_como_pagamento(sessao, cenario):
    _lanca(sessao, date(2026, 12, 4), -500, "COMGAS")  # entrada (devolução)
    gas = next(f for f in detectar_fixos(sessao, HOJE) if f.nome == "COMGAS")
    assert gas.pendente and gas.pago_no_mes_centavos == 0


def test_dia_tipico_e_a_mediana_dos_dias_nao_o_menor(sessao):
    for mes, dia in ((9, 5), (10, 25), (11, 15)):
        _lanca(sessao, date(2026, mes, dia), 5000, "ACADEMIA")
    [fixo] = detectar_fixos(sessao, HOJE)
    assert fixo.dia_tipico == 15


def test_virada_de_ano_olha_dezembro_novembro_e_outubro(sessao):
    for mes in (10, 11, 12):
        _lanca(sessao, date(2026, mes, 5), 5000, "ACADEMIA")
    [fixo] = detectar_fixos(sessao, date(2027, 1, 10))
    assert (fixo.nome, fixo.pendente) == ("ACADEMIA", True)
    assert detectar_fixos(sessao, date(2027, 2, 10)) == []  # fev olha nov, dez e jan


def test_mes_atual_nao_entra_na_deteccao(sessao):
    for mes in (10, 11, 12):  # dezembro é o mês de 'hoje'
        _lanca(sessao, date(2026, mes, 5), 5000, "ACADEMIA")
    assert detectar_fixos(sessao, HOJE) == []


# ---------- situação do mês ----------


def test_situacao_do_cenario_com_contas_feitas_a_mao(sessao, cenario):
    s = situacao_do_mes(sessao, LIMITE, HOJE)
    assert (s.periodo.inicio, s.periodo.fim) == (date(2026, 12, 1), date(2026, 12, 31))
    assert s.gasto_ate_hoje_centavos == 30500
    assert _nomes(s.fixos_pendentes) == ["COMGAS", "FATURA PAGA"]
    assert s.fixos_pendentes_centavos == 68000
    assert s.restante_centavos == 400000 - 30500 - 68000  # 301500
    assert s.dias_restantes == 17  # 15 a 31, hoje incluído
    assert s.por_dia_centavos == 301500 // 17
    # variável até hoje: 30500 - 20500 (luz) = 10000; ritmo 10000/15 por dia, 16 dias seguintes
    assert s.projecao_fim_do_mes_centavos == 30500 + 68000 + 10000 * 16 // 15
    assert s.projecao_acima_do_limite is False


def test_limite_nao_definido(sessao):
    with pytest.raises(LimiteNaoDefinido):
        situacao_do_mes(sessao, None, HOJE)


def test_estourou_o_limite_por_dia_fica_zero(sessao, cenario):
    s = situacao_do_mes(sessao, 50000, HOJE)  # limite menor que gasto + pendentes
    assert s.restante_centavos == 50000 - 30500 - 68000
    assert s.por_dia_centavos == 0
    assert s.projecao_acima_do_limite is True


def test_projecao_no_limite_exato_nao_e_acima(sessao):
    _lanca(sessao, date(2026, 12, 2), 1500, "LOJA")  # nada pendente: projeção = 1500 + 1500*16//15
    s = situacao_do_mes(sessao, 3100, HOJE)
    assert s.projecao_fim_do_mes_centavos == 3100
    assert s.projecao_acima_do_limite is False
    assert situacao_do_mes(sessao, 3099, HOJE).projecao_acima_do_limite is True


def test_ultimo_dia_do_mes(sessao, cenario):
    s = situacao_do_mes(sessao, LIMITE, date(2026, 12, 31))
    assert s.dias_restantes == 1
    assert s.projecao_fim_do_mes_centavos == s.gasto_ate_hoje_centavos + s.fixos_pendentes_centavos


def test_primeiro_dia_do_mes_sem_gastos(sessao, cenario):
    s = situacao_do_mes(sessao, LIMITE, date(2026, 12, 1))
    # no dia 1 nada foi pago ainda: os três fixos (8000 + 20000 + 60000) estão pendentes
    assert (s.gasto_ate_hoje_centavos, s.dias_restantes) == (0, 31)
    assert s.fixos_pendentes_centavos == 88000
    assert s.projecao_fim_do_mes_centavos == 88000  # sem gasto variável até agora


def test_so_conta_o_mes_atual_ate_hoje(sessao, cenario):
    _lanca(sessao, date(2026, 12, 20), 99999)  # depois de hoje
    _lanca(sessao, date(2026, 11, 30), 99999)  # mês passado
    assert situacao_do_mes(sessao, LIMITE, HOJE).gasto_ate_hoje_centavos == 30500


def test_sem_historico_nem_gastos_tudo_zero(sessao):
    s = situacao_do_mes(sessao, LIMITE, HOJE)
    assert (s.gasto_ate_hoje_centavos, s.fixos_pendentes, s.projecao_fim_do_mes_centavos) == (0, [], 0)
    assert s.restante_centavos == LIMITE


def test_fatura_paga_no_mes_entra_no_gasto_e_nao_fica_pendente(sessao, cenario):
    _fatura(sessao, date(2026, 12, 12), 70000)
    s = situacao_do_mes(sessao, LIMITE, HOJE)
    assert s.gasto_ate_hoje_centavos == 30500 + 70000
    assert _nomes(s.fixos_pendentes) == ["COMGAS"]


# ---------- ferramentas do mentor ----------


def _contexto(sessao, limite="4000,00", hoje=HOJE) -> Contexto:
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), limite_mensal=limite)
    return Contexto(sessao=sessao, hoje=hoje, config=config)


@pytest.fixture
def registro() -> RegistroFerramentas:
    r = RegistroFerramentas()
    registrar_ferramentas(r)
    return r


def test_ferramenta_quanto_posso_gastar(registro, sessao, cenario):
    r = registro.executar("quanto_posso_gastar", {}, _contexto(sessao))
    assert r["hoje"] == "2026-12-15"
    assert r["limite"] == {"centavos": 400000, "texto": "R$ 4.000,00"}
    assert r["gasto_ate_hoje"]["texto"] == "R$ 305,00"
    assert r["restante"] == {"centavos": 301500, "texto": "R$ 3.015,00"}
    assert r["por_dia"]["centavos"] == 301500 // 17
    assert r["dias_restantes_contando_hoje"] == 17
    assert r["fixos_pendentes_total"]["centavos"] == 68000
    assert [f["nome"] for f in r["fixos_pendentes"]] == ["COMGAS", "FATURA PAGA"]
    assert r["projecao_acima_do_limite"] is False
    assert r["projecao_fim_do_mes"] == {"centavos": 109166, "texto": "R$ 1.091,66"}
    assert "não é aconselhamento financeiro" in r["aviso"]


def test_ferramenta_sem_limite_no_env(registro, sessao):
    with pytest.raises(LimiteNaoDefinido):
        registro.executar("quanto_posso_gastar", {}, _contexto(sessao, limite=None))


def test_ferramenta_gastos_fixos(registro, sessao, cenario):
    r = registro.executar("gastos_fixos", {}, _contexto(sessao))
    assert [(f["nome"], f["pendente"]) for f in r["fixos"]] == [
        ("COMGAS", True), ("LUZ", False), ("FATURA PAGA", True),
    ]  # fmt: skip
    luz = r["fixos"][1]
    assert luz["valor_esperado"]["texto"] == "R$ 200,00" and luz["pago_no_mes"]["texto"] == "R$ 205,00"
    assert luz["dia_tipico"] == 10


def test_ia_nao_pode_escolher_o_hoje(registro, sessao):
    for nome in ("quanto_posso_gastar", "gastos_fixos"):
        with pytest.raises(ArgumentosInvalidos):
            registro.executar(nome, {"hoje": "2026-01-01"}, _contexto(sessao))
