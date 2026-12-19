"""Ferramentas do módulo financeiro que a IA pode chamar.

A IA fala por datas e nomes (nunca ids). O código consulta e calcula; cada valor da
resposta vem em centavos e já escrito em reais, para a IA só repetir, nunca somar.
"""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from grammateus.modulos.financeiro.esquemas import ComparacaoMes, GastoFixo, MesComparado, NomeTotal, Periodo
from grammateus.modulos.financeiro.servicos import (
    assinaturas,
    boletos,
    categorias,
    comparativos,
    consultas,
    orcamento,
    padroes,
    parcelas,
    projecao,
    recorrentes,
    saldos,
    salario,
)
from grammateus.modulos.financeiro.servicos.formato import formatar_reais
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import Ferramenta, RegistroFerramentas

LIMITE_NA_FERRAMENTA = 20
AVISO_FATURA = (
    "A fatura paga do cartão aparece separada dos gastos, para não contar duas vezes "
    "as compras do cartão. Nos meses com o detalhe do cartão importado, as compras já estão "
    "nos gastos e a fatura paga fica de fora do total (aparece em fatura_paga_ja_detalhada)."
)


class ArgsTotalDoMes(BaseModel):
    """Argumentos de total_do_mes."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mes: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Mês no formato AAAA-MM")


class ArgsCompararMes(ArgsTotalDoMes):
    """Argumentos de comparar_com_meses_anteriores."""


class ArgsGastosPorCategoria(Periodo):
    """Argumentos de gastos_por_categoria: só o período."""


class ArgsReclassificar(BaseModel):
    """Argumentos de reclassificar_categoria: nome e uma categoria da lista fechada."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    nome: str = Field(min_length=1, max_length=120, description="Nome da pessoa ou loja, como no extrato")
    categoria: Literal[*categorias.CATEGORIAS]  # type: ignore[valid-type]


class ArgsMaioresGastos(Periodo):
    """Argumentos de maiores_gastos: período e quantos itens mostrar."""

    limite: int = Field(default=5, ge=1, le=LIMITE_NA_FERRAMENTA)


class ArgsGastosCom(Periodo):
    """Argumentos de gastos_com: nome procurado e período."""

    quem: str = Field(min_length=1, max_length=60, description="Nome da pessoa ou loja")


class ArgsComQuemMaisGastei(Periodo):
    """Argumentos de com_quem_mais_gastei: período e quantos nomes mostrar."""

    limite: int = Field(default=5, ge=1, le=LIMITE_NA_FERRAMENTA)


def _ano_e_mes(args: "ArgsTotalDoMes") -> tuple[int, int]:
    """'2026-12' -> (2026, 12)."""
    return int(args.mes[:4]), int(args.mes[5:])


def _dinheiro(centavos: int) -> dict[str, Any]:
    """Valor em centavos e em texto pronto ('R$ 1.234,56')."""
    return {"centavos": centavos, "texto": formatar_reais(centavos)}


def _periodo(periodo: Periodo) -> dict[str, str]:
    return {"inicio": periodo.inicio.isoformat(), "fim": periodo.fim.isoformat()}


def _nome_total(item: NomeTotal) -> dict[str, Any]:
    return {"nome": item.nome, "total": _dinheiro(item.total_centavos), "quantidade": item.quantidade}


def _total_do_mes(contexto: Contexto, args: ArgsTotalDoMes) -> dict[str, Any]:
    """Gastos, fatura paga e entradas de um mês."""
    periodo = consultas.periodo_do_mes(*_ano_e_mes(args))
    resumo = consultas.resumo_do_periodo(contexto.sessao, periodo)
    return {
        "periodo": _periodo(periodo),
        "gastos": _dinheiro(resumo.gastos_centavos),
        "fatura_paga_do_cartao": _dinheiro(resumo.fatura_paga_centavos),
        "fatura_paga_ja_detalhada": _dinheiro(resumo.fatura_ja_detalhada_centavos),
        "saiu_total": _dinheiro(resumo.saiu_total_centavos),
        "entradas": _dinheiro(resumo.entradas_centavos),
        "aviso": AVISO_FATURA,
    }


def _gastos_por_dia(contexto: Contexto, args: Periodo) -> dict[str, Any]:
    """Quanto saiu em cada dia de um período."""
    dias = consultas.gastos_por_dia(contexto.sessao, args)
    return {
        "periodo": _periodo(args),
        "dias": [{"data": d.data.isoformat(), "total": _dinheiro(d.total_centavos)} for d in dias],
        "aviso": AVISO_FATURA,
    }


def _padrao_de_gastos(contexto: Contexto, args: Periodo) -> dict[str, Any]:
    """Quanto saiu em cada dia da semana e em cada parte do mês (o extrato não tem hora)."""
    semana = padroes.gastos_por_dia_da_semana(contexto.sessao, args)
    partes = padroes.gastos_por_parte_do_mes(contexto.sessao, args)
    return {
        "periodo": _periodo(args),
        "por_dia_da_semana": [
            {
                "dia": d.dia,
                "total": _dinheiro(d.total_centavos),
                "vezes_no_periodo": d.vezes_no_periodo,
                "media_por_ocorrencia": _dinheiro(d.media_centavos),
            }
            for d in semana
        ],
        "por_parte_do_mes": [{"parte": p.parte, "total": _dinheiro(p.total_centavos)} for p in partes],
        "aviso": (
            AVISO_FATURA + " O banco só informa a DATA de cada gasto, não a hora: não é possível dizer quanto "
            "se gastou em uma faixa de horário (ex.: entre meio-dia e 14h); diga isso se perguntarem."
        ),
    }


def _maiores_gastos(contexto: Contexto, args: ArgsMaioresGastos) -> dict[str, Any]:
    """Os maiores gastos individuais de um período."""
    linhas = consultas.maiores_gastos(contexto.sessao, args, args.limite)
    return {
        "periodo": _periodo(args),
        "gastos": [
            {
                "data": linha.data.isoformat(),
                "valor": _dinheiro(linha.valor_centavos),
                "operacao": linha.operacao,
                "contraparte": linha.contraparte,
                "descricao": linha.descricao,
            }
            for linha in linhas
        ],
        "aviso": AVISO_FATURA,
    }


def _gastos_com(contexto: Contexto, args: ArgsGastosCom) -> dict[str, Any]:
    """Quanto se gastou com uma pessoa ou loja num período."""
    resultado = consultas.gastos_com(contexto.sessao, args.quem, args)
    return {
        "periodo": _periodo(args),
        "total": _dinheiro(resultado.total_centavos),
        "quantidade": resultado.quantidade,
        "nomes_encontrados": [_nome_total(n) for n in resultado.nomes],
    }


def _com_quem_mais_gastei(contexto: Contexto, args: ArgsComQuemMaisGastei) -> dict[str, Any]:
    """Pessoas e lojas com quem mais se gastou num período."""
    nomes = consultas.maiores_contrapartes(contexto.sessao, args, args.limite)
    return {"periodo": _periodo(args), "nomes": [_nome_total(n) for n in nomes]}


AVISO_COMPARACAO = (
    "Compara com a média dos até 3 meses anteriores que têm lançamentos; no mês em andamento, "
    "só até o mesmo dia. 'Acima do normal' = pelo menos 150% da média e R$ 50 a mais."
)
AVISO_CATEGORIAS = (
    "As categorias são automáticas, por palavra-chave, e podem errar. "
    "O dono pode reclassificar um nome."
)
AVISO_MENTOR = (
    "Estimativa de apoio ao controle de gastos, não é aconselhamento financeiro nem "
    "recomendação de investimento. Os gastos fixos são detectados automaticamente "
    "(mesmo nome nos 3 meses anteriores, com valor parecido); a fatura do cartão conta "
    "como fixa se apareceu nos 3 meses."
)


class ArgsSemParametros(BaseModel):
    """Ferramentas que não precisam de argumentos (o 'hoje' vem do sistema, não da IA)."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def _fixo(fixo: GastoFixo) -> dict[str, Any]:
    return {
        "nome": fixo.nome,
        "valor_esperado": _dinheiro(fixo.valor_esperado_centavos),
        "dia_tipico": fixo.dia_tipico,
        "pendente": fixo.pendente,
        "pago_no_mes": _dinheiro(fixo.pago_no_mes_centavos),
    }


def _quanto_posso_gastar(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Quanto ainda dá para gastar no mês, por dia, e a projeção do fim do mês."""
    s = orcamento.situacao_do_mes(
        contexto.sessao, orcamento.limite_em_uso(contexto.sessao, contexto.config.limite_mensal_centavos), contexto.hoje
    )
    return {
        "hoje": s.hoje.isoformat(),
        "mes": _periodo(s.periodo),
        "limite": _dinheiro(s.limite_centavos),
        "gasto_ate_hoje": _dinheiro(s.gasto_ate_hoje_centavos),
        "fixos_pendentes": [_fixo(f) for f in s.fixos_pendentes],
        "fixos_pendentes_total": _dinheiro(s.fixos_pendentes_centavos),
        "restante": _dinheiro(s.restante_centavos),
        "dias_restantes_contando_hoje": s.dias_restantes,
        "por_dia": _dinheiro(s.por_dia_centavos),
        "projecao_fim_do_mes": _dinheiro(s.projecao_fim_do_mes_centavos),
        "projecao_acima_do_limite": s.projecao_acima_do_limite,
        "aviso": AVISO_MENTOR,
    }


def _projecao_de_gastos(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Projeção dos próximos 6 meses: cadastrados, fixos, boletos e fatura do cartão. Só totais, sem descrições."""
    limite = orcamento.limite_em_uso(contexto.sessao, contexto.config.limite_mensal_centavos)
    p = projecao.projetar(contexto.sessao, contexto.hoje, contexto.config.dia_fechamento_cartao, limite_centavos=limite)
    chaves = {"pontual": "gastos_pontuais", "mensal": "gastos_mensais", "fixo": "gastos_fixos_detectados",
              "boleto": "boletos", "fatura": "fatura_do_cartao", "fatura_estimada": "fatura_do_cartao"}  # fmt: skip
    meses = []
    for m in p.meses:
        soma = dict.fromkeys(set(chaves.values()), 0)
        for item in m.itens:
            soma[chaves[item.origem]] += item.valor_centavos
        mes = {
            "mes": f"{m.ano:04d}-{m.mes:02d}",
            "total": _dinheiro(m.total_centavos),
            **{nome: _dinheiro(valor) for nome, valor in sorted(soma.items())},
            "fatura_e_estimativa": any(i.origem == "fatura_estimada" for i in m.itens),
            "parcelas_do_cartao_dentro_da_fatura": _dinheiro(m.parcelas_centavos),
        }
        if m.sobra_centavos is not None:
            mes["previsto_para_o_limite"] = _dinheiro(m.previsto_centavos or 0)
            mes["sobra_do_limite"] = _dinheiro(m.sobra_centavos)
            mes["acima_do_limite"] = m.sobra_centavos < 0
        meses.append(mes)
    return {
        "hoje": contexto.hoje.isoformat(),
        "limite": _dinheiro(limite) if limite is not None else None,
        "fatura_aberta": {
            "gasto_ate_hoje": _dinheiro(p.fatura_aberta.gasto_ate_hoje_centavos),
            "fecha_em": p.fatura_aberta.fecha_em.isoformat(),
        },
        "meses": meses,
        "aviso": (
            "Projeção: soma dos gastos cadastrados (pontuais e mensais), dos fixos detectados, dos boletos a pagar "
            "e da fatura do cartão. A fatura aberta conta no mês em que fecha; nos meses seguintes é uma estimativa "
            "(média das últimas faturas). As parcelas do cartão já estão dentro da fatura: o campo só mostra o peso "
            "delas. 'previsto_para_o_limite' é uma estimativa (mês de hoje: já gasto + o que falta; outros: sem "
            "cartão + média das faturas). Fixos detectados podem errar. Não é garantia nem aconselhamento financeiro."
        ),
    }


def _saldo_da_conta(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Saldo atual de cada conta corrente (a partir do saldo de abertura) e o estado da última conciliação."""
    contas = saldos.situacoes(contexto.sessao, contexto.hoje)
    return {
        "hoje": contexto.hoje.isoformat(),
        "contas": [
            {
                "conta": c.conta,
                "saldo": _dinheiro(c.saldo_centavos) if c.saldo_centavos is not None else None,
                "saldo_de_abertura_definido": c.abertura_data is not None,
                "ultima_conciliacao": c.ultima_data.isoformat() if c.ultima_data else None,
                "dias_sem_conciliar": c.dias_sem_conciliar,
                "diferenca_da_ultima_conciliacao": _dinheiro(c.ultima_diferenca_centavos)
                if c.ultima_diferenca_centavos is not None
                else None,
            }
            for c in contas
        ],
        "aviso": (
            "O saldo é calculado: saldo de abertura + extrato importado + lançamentos manuais. Pode estar desatualizado "
            "se faltar importar o extrato; conferir com o banco é a conciliação, feita pelo dono na aba Contas."
        ),
    }


def _quanto_ate_o_salario(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Quanto dá para gastar por dia até o próximo salário, a partir do saldo real."""
    r = salario.quanto_ate_o_salario(contexto.sessao, contexto.hoje, contexto.config.dia_fechamento_cartao)
    return {
        "hoje": r.hoje.isoformat(),
        "proximo_salario_em": r.salario_em.isoformat(),
        "dias_ate_o_salario": r.dias,
        "saldo_hoje": _dinheiro(r.saldo_centavos),
        "compromissos_antes_do_salario": [
            {"tipo": c.tipo, "nome": c.nome, "valor": _dinheiro(c.valor_centavos)} for c in r.compromissos
        ],
        "compromissos_total": _dinheiro(r.compromissos_centavos),
        "disponivel": _dinheiro(r.disponivel_centavos),
        "por_dia": _dinheiro(r.por_dia_centavos),
        "aviso": AVISO_MENTOR,
    }


def _boletos_a_vencer(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Quantos boletos estão atrasados e quantos vencem em 7 dias, com os totais (sem descrições)."""
    r = boletos.resumo(contexto.sessao, contexto.hoje)
    return {
        "hoje": contexto.hoje.isoformat(),
        "atrasados": {"quantidade": r.atrasados, "total": _dinheiro(r.atrasados_centavos)},
        "vencem_nos_proximos_dias": {"dias": r.dias, "quantidade": r.proximos, "total": _dinheiro(r.proximos_centavos)},
        "aviso": "Boletos que o dono cadastrou no painel e ainda não marcou como pagos.",
    }


def _assinaturas(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Cobranças pequenas que se repetem todo mês, com o valor por mês e por ano."""
    achadas = assinaturas.detectar_assinaturas(contexto.sessao, contexto.hoje)
    return {
        "assinaturas": [
            {"nome": a.nome, "por_mes": _dinheiro(a.valor_mensal_centavos), "por_ano": _dinheiro(a.por_ano_centavos)}
            for a in achadas
        ],
        "total_por_mes": _dinheiro(sum(a.valor_mensal_centavos for a in achadas)),
        "aviso": (
            "Detectadas pelo código (mesmo nome em 3 dos últimos 4 meses, valor parecido, até R$ 300,00). "
            "Podem errar: confira no extrato."
        ),
    }


def _parcelas_do_cartao(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Compras parceladas no cartão que ainda têm parcelas por vir."""
    lista = parcelas.em_andamento(contexto.sessao)
    return {
        "parcelamentos": [
            {"loja": p.loja, "parcela": _dinheiro(p.valor_centavos), "restantes": p.restantes, "total_de_parcelas": p.total}
            for p in lista
        ],
        "ainda_a_pagar": _dinheiro(sum(p.valor_centavos * p.restantes for p in lista)),
        "aviso": (
            "Supõe que a maior parcela vista é a da fatura mais recente importada. Se faltou importar uma fatura, "
            "pode estar atrasado. Só aparece parcela quando a fatura traz a coluna Parcelamento."
        ),
    }


def _gastos_fixos(contexto: Contexto, args: ArgsSemParametros) -> dict[str, Any]:
    """Os gastos fixos detectados no mês de hoje e quais ainda faltam pagar."""
    fixos = recorrentes.detectar_fixos(contexto.sessao, contexto.hoje)
    return {"hoje": contexto.hoje.isoformat(), "fixos": [_fixo(f) for f in fixos], "aviso": AVISO_MENTOR}


def _gastos_por_categoria(contexto: Contexto, args: ArgsGastosPorCategoria) -> dict[str, Any]:
    """Quanto se gastou em cada categoria num período."""
    itens = categorias.gastos_por_categoria(contexto.sessao, args)
    return {
        "periodo": _periodo(args),
        "categorias": [
            {"categoria": i.categoria, "total": _dinheiro(i.total_centavos), "quantidade": i.quantidade}
            for i in itens
        ],
        "aviso": AVISO_CATEGORIAS + " " + AVISO_FATURA,
    }


def _reclassificar_categoria(contexto: Contexto, args: ArgsReclassificar) -> dict[str, Any]:
    """Guarda a categoria escolhida para um nome. GRAVA: só roda com confirmação."""
    alterados = categorias.reclassificar(contexto.sessao, args.nome, args.categoria)
    resposta: dict[str, Any] = {"nomes_alterados": alterados, "categoria": args.categoria}
    sugestao = categorias.sugerir_regra(contexto.sessao, alterados, args.categoria)
    if sugestao is not None:
        resposta["sugestao_de_regra"] = {
            "palavra": sugestao.palavra,
            "categoria": sugestao.categoria,
            "outros_nomes_afetados": list(sugestao.nomes_afetados),
            "total_de_outros_nomes": sugestao.total_afetados,
            "como_aplicar": "O dono cria a regra em Ajustes (palavras-chave) ou no botão que aparece no painel.",
        }
    return resposta


def _mes_comparado(mes: MesComparado) -> dict[str, Any]:
    return {
        "periodo": _periodo(mes.janela),
        "gastos": _dinheiro(mes.gastos_centavos),
        "fatura_paga_do_cartao": _dinheiro(mes.fatura_centavos),
        "saiu_total": _dinheiro(mes.saiu_total_centavos),
    }


def _comparacao(c: ComparacaoMes) -> dict[str, Any]:
    media = c.media_saiu_total_centavos
    return {
        "mes": _periodo(c.mes),
        "atual": _mes_comparado(c.atual),
        "meses_anteriores_comparados": [_mes_comparado(m) for m in c.anteriores],
        "media_saiu_total_dos_anteriores": None if media is None else _dinheiro(media),
        "variacao_percentual_do_total": c.variacao_percentual,
        "categorias": [
            {
                "categoria": i.categoria,
                "atual": _dinheiro(i.atual_centavos),
                "media_dos_anteriores": _dinheiro(i.media_anterior_centavos),
                "variacao_percentual": i.variacao_percentual,
                "acima_do_normal": i.acima_do_normal,
            }
            for i in c.categorias
        ],
        "aviso": AVISO_CATEGORIAS + " " + AVISO_FATURA + " " + AVISO_COMPARACAO,
    }


def _comparar_com_meses_anteriores(contexto: Contexto, args: ArgsCompararMes) -> dict[str, Any]:
    """Compara o mês com a média dos meses anteriores que têm dados."""
    ano, mes = _ano_e_mes(args)
    return _comparacao(comparativos.comparar_mes(contexto.sessao, ano, mes, contexto.hoje))


FERRAMENTAS = (
    Ferramenta(
        nome="total_do_mes",
        descricao=(
            "Total de gastos, fatura paga do cartão e entradas de um mês. "
            "Use para 'quanto gastei em outubro?'."
        ),
        argumentos=ArgsTotalDoMes,
        funcao=_total_do_mes,
    ),
    Ferramenta(
        nome="padrao_de_gastos",
        descricao=(
            "Quanto saiu em cada dia da semana (segunda a domingo) e nos dias 1-10, 11-20 e 21 em diante, "
            "num período (datas AAAA-MM-DD, fim incluído). Use para 'em que dia da semana eu gasto mais?'. "
            "NÃO existe horário do gasto, só a data."
        ),
        argumentos=Periodo,
        funcao=_padrao_de_gastos,
    ),
    Ferramenta(
        nome="saldo_da_conta",
        descricao=(
            "Saldo atual das contas correntes (calculado a partir do saldo de abertura que o dono informou), quando foi "
            "a última conciliação com o banco e há quantos dias."
        ),
        argumentos=ArgsSemParametros,
        funcao=_saldo_da_conta,
    ),
    Ferramenta(
        nome="quanto_ate_o_salario",
        descricao=(
            "Quanto dá para gastar por dia até o próximo salário: saldo de hoje menos boletos, fixos e faturas do cartão "
            "que saem antes. Use para 'meu dinheiro dura até o salário?'. Precisa da data do salário cadastrada."
        ),
        argumentos=ArgsSemParametros,
        funcao=_quanto_ate_o_salario,
    ),
    Ferramenta(
        nome="boletos_a_vencer",
        descricao="Quantos boletos cadastrados estão atrasados ou vencem nos próximos 7 dias, e quanto somam.",
        argumentos=ArgsSemParametros,
        funcao=_boletos_a_vencer,
    ),
    Ferramenta(
        nome="assinaturas",
        descricao="Assinaturas detectadas (cobranças pequenas todo mês): nome, valor por mês e por ano.",
        argumentos=ArgsSemParametros,
        funcao=_assinaturas,
    ),
    Ferramenta(
        nome="parcelas_do_cartao",
        descricao="Compras parceladas no cartão com parcelas por vir: loja, valor da parcela e quantas faltam.",
        argumentos=ArgsSemParametros,
        funcao=_parcelas_do_cartao,
    ),
    Ferramenta(
        nome="maiores_gastos",
        descricao="Os maiores gastos individuais de um período (datas AAAA-MM-DD, fim incluído).",
        argumentos=ArgsMaioresGastos,
        funcao=_maiores_gastos,
    ),
    Ferramenta(
        nome="gastos_por_dia",
        descricao="Quanto saiu em cada dia de um período (datas AAAA-MM-DD, fim incluído).",
        argumentos=Periodo,
        funcao=_gastos_por_dia,
    ),
    Ferramenta(
        nome="gastos_com",
        descricao=(
            "Quanto foi gasto com uma pessoa ou loja num período. O nome casa por palavras "
            "inteiras, sem acento nem maiúsculas."
        ),
        argumentos=ArgsGastosCom,
        funcao=_gastos_com,
    ),
    Ferramenta(
        nome="com_quem_mais_gastei",
        descricao="Pessoas e lojas com quem mais se gastou num período, em ordem do maior para o menor.",
        argumentos=ArgsComQuemMaisGastei,
        funcao=_com_quem_mais_gastei,
    ),
    Ferramenta(
        nome="quanto_posso_gastar",
        descricao=(
            "Quanto ainda dá para gastar neste mês (restante e por dia) e a projeção do fim do mês, "
            "usando o limite definido, os gastos fixos pendentes e a data de hoje do sistema."
        ),
        argumentos=ArgsSemParametros,
        funcao=_quanto_posso_gastar,
    ),
    Ferramenta(
        nome="projecao_de_gastos",
        descricao=(
            "Projeção dos próximos meses: gastos pontuais e mensais que o dono cadastrou mais a fatura do cartão "
            "(aberta e estimada). Use para 'quanto vou gastar nos próximos meses?' e 'como fica janeiro?'."
        ),
        argumentos=ArgsSemParametros,
        funcao=_projecao_de_gastos,
    ),
    Ferramenta(
        nome="gastos_fixos",
        descricao="Lista os gastos fixos mensais detectados e quais ainda faltam pagar neste mês.",
        argumentos=ArgsSemParametros,
        funcao=_gastos_fixos,
    ),
    Ferramenta(
        nome="gastos_por_categoria",
        descricao="Quanto foi gasto em cada categoria (mercado, contas da casa...) num período.",
        argumentos=ArgsGastosPorCategoria,
        funcao=_gastos_por_categoria,
    ),
    Ferramenta(
        nome="comparar_com_meses_anteriores",
        descricao=(
            "Compara um mês com a média dos meses anteriores, no total e por categoria, e aponta "
            "o que está acima do normal. Use para 'gastei mais que o normal?'."
        ),
        argumentos=ArgsCompararMes,
        funcao=_comparar_com_meses_anteriores,
    ),
    Ferramenta(
        nome="reclassificar_categoria",
        descricao=(
            "Troca a categoria de uma pessoa ou loja (todos os lançamentos desse nome). "
            "GRAVA dados: o sistema pede confirmação ao dono antes de executar."
        ),
        argumentos=ArgsReclassificar,
        funcao=_reclassificar_categoria,
        grava=True,
    ),
)


def registrar_ferramentas(registro: RegistroFerramentas) -> None:
    """Registra as ferramentas financeiras no registro do chat."""
    for ferramenta in FERRAMENTAS:
        registro.registrar(ferramenta)
