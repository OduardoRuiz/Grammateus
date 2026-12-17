"""Mentor financeiro: quanto ainda posso gastar no mês e a projeção do fim do mês.

Tudo calculado aqui (nunca pela IA). 'Hoje' vem sempre de fora. Só usa totais.
Conta o que SAIU da conta (gastos + fatura do cartão), porque o limite é sobre o caixa.

  restante = limite - já saiu até hoje - fixos que ainda faltam pagar
  por dia  = restante / dias que faltam (hoje incluído)
  projeção = já saiu + fixos pendentes + ritmo diário dos gastos variáveis * dias seguintes
"""

from datetime import date

from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.esquemas import Periodo, SituacaoMes
from grammateus.modulos.financeiro.servicos.consultas import periodo_do_mes, resumo_do_periodo
from grammateus.modulos.financeiro.servicos.recorrentes import detectar_fixos
from grammateus.nucleo.erros import ErroDeNegocio


class LimiteNaoDefinido(ErroDeNegocio):
    """Falta definir LIMITE_MENSAL no .env."""


def situacao_do_mes(sessao: Session, limite_centavos: int | None, hoje: date) -> SituacaoMes:
    """Calcula restante, valor por dia e projeção do mês de 'hoje'."""
    if limite_centavos is None:
        raise LimiteNaoDefinido("Defina LIMITE_MENSAL no .env para usar o mentor.")
    mes = periodo_do_mes(hoje.year, hoje.month)
    gasto = resumo_do_periodo(sessao, Periodo(inicio=mes.inicio, fim=hoje)).saiu_total_centavos
    fixos = detectar_fixos(sessao, hoje)
    pendentes = [f for f in fixos if f.pendente]
    total_pendente = sum(f.valor_esperado_centavos for f in pendentes)
    restante = limite_centavos - gasto - total_pendente
    dias_restantes = mes.fim.day - hoje.day + 1
    variavel = gasto - sum(f.pago_no_mes_centavos for f in fixos)  # os fixos pagos já estão no gasto
    projecao = gasto + total_pendente + variavel * (mes.fim.day - hoje.day) // hoje.day
    return SituacaoMes(
        periodo=mes,
        hoje=hoje,
        limite_centavos=limite_centavos,
        gasto_ate_hoje_centavos=gasto,
        fixos_pendentes=pendentes,
        fixos_pendentes_centavos=total_pendente,
        restante_centavos=restante,
        dias_restantes=dias_restantes,
        por_dia_centavos=max(restante, 0) // dias_restantes,
        projecao_fim_do_mes_centavos=projecao,
        projecao_acima_do_limite=projecao > limite_centavos,
    )
