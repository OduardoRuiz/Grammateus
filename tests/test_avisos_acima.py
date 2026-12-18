"""Aviso de gasto acima do normal por categoria. Dados FALSOS, sem rede."""

from datetime import date, datetime
from pathlib import Path

import pytest

from grammateus.modulos.avisos.servicos import avisos
from grammateus.modulos.financeiro.modelos import Conta, Transacao
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import ConfigAvisos, Configuracao

HOJE = date(2026, 12, 15)
_n = [0]


def _cfg(**mudar) -> ConfigAvisos:
    base = dict(limite=False, resumo_semanal=False, contratos=False, extrato=False, percentuais=(80, 100),
                dias_contratos=(60, 30), dias_extrato=7, silencio_inicio=22, silencio_fim=7)  # fmt: skip
    return ConfigAvisos(**{**base, **mudar})


def _gasto(sessao, centavos, dia, nome="MERCADO BOM"):
    _n[0] += 1
    sessao.add(Transacao(conta_id=1, data=dia, valor_centavos=-centavos, descricao="x",
                         operacao="PIX", contraparte=nome, ocorrencia=_n[0]))
    sessao.flush()


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        for mes in (9, 10, 11):  # média de R$ 100,00 até o dia 15
            _gasto(s, 10000, date(2026, mes, 5))
        yield s


def test_avisa_quando_a_categoria_passa_de_150_por_cento_da_media(sessao):
    _gasto(sessao, 14999, date(2026, 12, 5))  # 149%: ainda normal
    assert avisos.avisos_acima_do_normal(sessao, _cfg(), HOJE) == []
    _gasto(sessao, 1, date(2026, 12, 6))  # 150%
    (a,) = avisos.avisos_acima_do_normal(sessao, _cfg(), HOJE)
    assert a.marca == "acima:mercado e alimentação:2026-12" and a.chaves == (a.marca,)
    assert "mercado e alimentação" in a.texto and "R$ 150,00" in a.texto and "R$ 100,00" in a.texto


def test_piso_de_cinquenta_reais_evita_alarme_por_pouco_dinheiro(sessao):
    for mes in (9, 10, 11):
        _gasto(sessao, 1000, date(2026, mes, 6), nome="PADARIA")  # média de R$ 10,00
    _gasto(sessao, 4900, date(2026, 12, 6), nome="PADARIA")  # 490%, mas só R$ 39 acima da média
    assert avisos.avisos_acima_do_normal(sessao, _cfg(), HOJE) == []


def test_so_do_dia_sete_em_diante_e_pode_ser_desligado(sessao):
    _gasto(sessao, 30000, date(2026, 12, 1))
    assert avisos.avisos_acima_do_normal(sessao, _cfg(), date(2026, 12, 6)) == []
    assert len(avisos.avisos_acima_do_normal(sessao, _cfg(), date(2026, 12, 7))) == 1
    assert avisos.avisos_acima_do_normal(sessao, _cfg(acima_do_normal=False), HOJE) == []


def test_sem_historico_nao_avisa(sessao):
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as vazia:
        vazia.add(Conta(rotulo="conta_itau"))
        vazia.flush()
        _gasto(vazia, 90000, date(2026, 12, 5))
        assert avisos.avisos_acima_do_normal(vazia, _cfg(), HOJE) == []


def test_enviar_avisos_manda_uma_vez_por_categoria_e_mes(sessao):
    _gasto(sessao, 30000, date(2026, 12, 5))
    enviados: list[str] = []
    agora = datetime(2026, 12, 15, 10, 0)
    assert avisos.enviar_avisos(sessao, _cfg(), None, agora, enviados.append) == 1
    assert avisos.enviar_avisos(sessao, _cfg(), None, agora, enviados.append) == 0
    assert "acima do normal" in enviados[0]


def test_nome_de_terceiro_nao_vai_na_mensagem(sessao):
    _gasto(sessao, 30000, date(2026, 12, 5), nome="MERCADO DO FULANO")
    textos = " ".join(a.texto for a in avisos.avisos_acima_do_normal(sessao, _cfg(), HOJE))
    assert "FULANO" not in textos.upper()


def test_configuracao_liga_e_desliga_pelo_env():
    assert Configuracao(_env_file=None, pasta_dados=Path("C:/x")).avisos.acima_do_normal is True
    assert Configuracao(_env_file=None, pasta_dados=Path("C:/x"), aviso_acima_do_normal=False).avisos.acima_do_normal is False
