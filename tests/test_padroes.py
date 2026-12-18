"""Testes dos gastos por dia da semana e por parte do mês. Dados FALSOS."""

from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from grammateus.modulos.financeiro.esquemas import Periodo
from grammateus.modulos.financeiro.ferramentas import registrar_ferramentas
from grammateus.modulos.financeiro.modelos import Conta, Transacao
from grammateus.modulos.financeiro.servicos import padroes
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import RegistroFerramentas

DEZEMBRO = Periodo(inicio=date(2026, 12, 1), fim=date(2026, 12, 31))  # 1/12/2026 é terça-feira


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_falsa"))
        s.flush()
        yield s


def _gasto(sessao, dia: date, valor: int, n: int = 0, operacao: str = "PIX QRS") -> None:
    sessao.add(Transacao(conta_id=1, data=dia, valor_centavos=valor, descricao="x",
                         operacao=operacao, contraparte=None, ocorrencia=n))  # fmt: skip
    sessao.flush()


def _por_dia(itens) -> dict[str, int]:
    return {i.dia: i.total_centavos for i in itens}


def test_devolve_os_sete_dias_em_ordem_mesmo_sem_gasto(sessao):
    r = padroes.gastos_por_dia_da_semana(sessao, DEZEMBRO)
    assert [i.dia for i in r] == list(padroes.NOMES_DA_SEMANA)
    assert all(i.total_centavos == 0 and i.media_centavos == 0 for i in r)


def test_soma_cada_gasto_no_dia_da_semana_certo(sessao):
    _gasto(sessao, date(2026, 12, 5), -1000, 1)  # sábado
    _gasto(sessao, date(2026, 12, 12), -500, 2)  # sábado
    _gasto(sessao, date(2026, 12, 7), -300, 3)  # segunda
    _gasto(sessao, date(2026, 12, 6), -200, 4)  # domingo
    t = _por_dia(padroes.gastos_por_dia_da_semana(sessao, DEZEMBRO))
    assert t["sábado"] == 1500 and t["segunda-feira"] == 300 and t["domingo"] == 200
    assert t["terça-feira"] == t["quarta-feira"] == t["quinta-feira"] == t["sexta-feira"] == 0


def test_entrada_e_gasto_fora_do_periodo_nao_contam(sessao):
    _gasto(sessao, date(2026, 12, 5), 9000, 1)  # entrada
    _gasto(sessao, date(2026, 11, 28), -700, 2)  # novembro
    _gasto(sessao, date(2027, 1, 2), -800, 3)  # janeiro
    assert sum(i.total_centavos for i in padroes.gastos_por_dia_da_semana(sessao, DEZEMBRO)) == 0


def test_conta_a_fatura_que_ainda_vale(sessao):
    _gasto(sessao, date(2026, 12, 10), -50000, 1, operacao="FATURA PAGA")  # quinta
    assert _por_dia(padroes.gastos_por_dia_da_semana(sessao, DEZEMBRO))["quinta-feira"] == 50000


def test_ocorrencias_de_cada_dia_no_mes_de_31_dias(sessao):
    vezes = {i.dia: i.vezes_no_periodo for i in padroes.gastos_por_dia_da_semana(sessao, DEZEMBRO)}
    assert vezes == {"segunda-feira": 4, "terça-feira": 5, "quarta-feira": 5, "quinta-feira": 5,
                     "sexta-feira": 4, "sábado": 4, "domingo": 4}  # fmt: skip


def test_ocorrencias_incluem_inicio_e_fim(sessao):
    um_dia = Periodo(inicio=date(2026, 12, 5), fim=date(2026, 12, 5))
    vezes = [i.vezes_no_periodo for i in padroes.gastos_por_dia_da_semana(sessao, um_dia)]
    assert vezes == [0, 0, 0, 0, 0, 1, 0]
    assert all(i.media_centavos == 0 for i in padroes.gastos_por_dia_da_semana(sessao, um_dia))


def test_media_e_total_dividido_pelas_ocorrencias(sessao):
    _gasto(sessao, date(2026, 12, 5), -1000, 1)
    _gasto(sessao, date(2026, 12, 12), -501, 2)  # sábados: 4 no mês
    sabado = next(i for i in padroes.gastos_por_dia_da_semana(sessao, DEZEMBRO) if i.dia == "sábado")
    assert (sabado.total_centavos, sabado.vezes_no_periodo, sabado.media_centavos) == (1501, 4, 375)


def test_periodo_de_varios_meses_soma_os_mesmos_dias(sessao):
    _gasto(sessao, date(2026, 11, 7), -100, 1)  # sábado
    _gasto(sessao, date(2026, 12, 5), -200, 2)  # sábado
    dois = Periodo(inicio=date(2026, 11, 1), fim=date(2026, 12, 31))
    assert _por_dia(padroes.gastos_por_dia_da_semana(sessao, dois))["sábado"] == 300


def test_partes_do_mes_nas_fronteiras(sessao):
    for n, dia in enumerate([1, 10, 11, 20, 21, 31]):
        _gasto(sessao, date(2026, 12, dia), -(10 ** n), n)  # 1, 10, 100, 1000, 10000, 100000
    r = {p.parte: p.total_centavos for p in padroes.gastos_por_parte_do_mes(sessao, DEZEMBRO)}
    assert r == {"dias 1 a 10": 11, "dias 11 a 20": 1100, "dias 21 ao fim do mês": 110000}


def test_partes_do_mes_vem_em_ordem_e_somam_varios_meses(sessao):
    _gasto(sessao, date(2026, 11, 5), -100, 1)
    _gasto(sessao, date(2026, 12, 5), -200, 2)
    r = padroes.gastos_por_parte_do_mes(sessao, Periodo(inicio=date(2026, 11, 1), fim=date(2026, 12, 31)))
    assert [p.parte for p in r] == ["dias 1 a 10", "dias 11 a 20", "dias 21 ao fim do mês"]
    assert r[0].total_centavos == 300 and r[1].total_centavos == 0 and r[2].total_centavos == 0


# ---------- ferramenta da IA ----------


@pytest.fixture
def financeiro() -> RegistroFerramentas:
    r = RegistroFerramentas()
    registrar_ferramentas(r)
    return r


@pytest.fixture
def contexto(sessao) -> Contexto:
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    return Contexto(sessao=sessao, hoje=date(2026, 12, 15), config=config)


def test_ferramenta_devolve_dias_partes_e_aviso_sobre_horario(financeiro, contexto, sessao):
    _gasto(sessao, date(2026, 12, 5), -12345, 1)  # sábado, parte 1
    r = financeiro.executar("padrao_de_gastos", {"inicio": "2026-12-01", "fim": "2026-12-31"}, contexto)
    assert r["periodo"] == {"inicio": "2026-12-01", "fim": "2026-12-31"}
    sabado = next(d for d in r["por_dia_da_semana"] if d["dia"] == "sábado")
    assert sabado["total"] == {"centavos": 12345, "texto": "R$ 123,45"}
    assert sabado["vezes_no_periodo"] == 4 and sabado["media_por_ocorrencia"]["centavos"] == 3086
    assert len(r["por_dia_da_semana"]) == 7
    assert r["por_parte_do_mes"][0] == {"parte": "dias 1 a 10", "total": {"centavos": 12345, "texto": "R$ 123,45"}}
    assert "hora" in r["aviso"] and "faixa de horário" in r["aviso"]


def test_ferramenta_recusa_periodo_invertido_e_campo_extra(financeiro, contexto):
    with pytest.raises(Exception):
        financeiro.executar("padrao_de_gastos", {"inicio": "2026-12-31", "fim": "2026-12-01"}, contexto)
    with pytest.raises(Exception):
        financeiro.executar("padrao_de_gastos", {"inicio": "2026-12-01", "fim": "2026-12-31", "hora": 12}, contexto)


def test_ferramenta_nao_grava_e_vale_no_telegram():
    from grammateus.canais.telegram import FERRAMENTAS_AGREGADAS, registro_agregado

    assert "padrao_de_gastos" in FERRAMENTAS_AGREGADAS
    nomes = [d["function"]["name"] for d in registro_agregado().descricoes()]
    assert "padrao_de_gastos" in nomes
