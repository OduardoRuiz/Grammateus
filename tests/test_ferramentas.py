"""Testes do registro de ferramentas e das ferramentas financeiras. Dados FALSOS."""

import json
from pathlib import Path
from datetime import date

import pytest
from pydantic import BaseModel, ConfigDict

from grammateus.modulos.financeiro.ferramentas import FERRAMENTAS, registrar_ferramentas
from grammateus.modulos.financeiro.servicos.categorias import CATEGORIAS, NomeNaoEncontrado, carregar_manuais
from grammateus.modulos.financeiro.modelos import Conta, Transacao
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.ferramentas import (
    ArgumentosInvalidos,
    ConfirmacaoNecessaria,
    Ferramenta,
    FerramentaDesconhecida,
    FerramentaDuplicada,
    RegistroFerramentas,
)


class ArgsEco(BaseModel):
    model_config = ConfigDict(extra="forbid")
    texto: str


def _eco(contexto, args):
    return {"contexto": contexto, "texto": args.texto}


ECO = Ferramenta(nome="eco", descricao="devolve o texto", argumentos=ArgsEco, funcao=_eco)


@pytest.fixture
def registro() -> RegistroFerramentas:
    r = RegistroFerramentas()
    r.registrar(ECO)
    return r


# ---------- registro genérico ----------


def test_executa_com_dicionario_e_com_json(registro):
    assert registro.executar("eco", {"texto": "oi"}, "ctx") == {"contexto": "ctx", "texto": "oi"}
    assert registro.executar("eco", '{"texto": "oi"}', "ctx")["texto"] == "oi"


def test_ferramenta_que_grava_exige_confirmacao():
    chamadas = []

    def grava(contexto, args):
        chamadas.append(args.texto)
        return {"ok": True}

    r = RegistroFerramentas()
    r.registrar(Ferramenta(nome="grava", descricao="d", argumentos=ArgsEco, funcao=grava, grava=True))
    with pytest.raises(ConfirmacaoNecessaria):
        r.executar("grava", {"texto": "a"}, None)
    assert chamadas == []
    assert r.executar("grava", {"texto": "a"}, None, confirmado=True) == {"ok": True}
    assert chamadas == ["a"]


def test_confirmacao_nao_repete_os_valores_na_mensagem():
    r = RegistroFerramentas()
    r.registrar(Ferramenta(nome="grava", descricao="d", argumentos=ArgsEco, funcao=_eco, grava=True))
    with pytest.raises(ConfirmacaoNecessaria) as erro:
        r.executar("grava", {"texto": "SEGREDO-789"}, None)
    assert "SEGREDO-789" not in str(erro.value)


def test_ferramenta_comum_nao_pede_confirmacao(registro):
    assert registro.executar("eco", {"texto": "oi"}, None, confirmado=False)["texto"] == "oi"


def test_nome_repetido_e_recusado(registro):
    with pytest.raises(FerramentaDuplicada):
        registro.registrar(ECO)


def test_ferramenta_desconhecida(registro):
    with pytest.raises(FerramentaDesconhecida):
        registro.executar("nao_existe", {}, None)


@pytest.mark.parametrize("argumentos", ["{nao e json", "", "[1, 2]", '"texto"', "null", 5, None])
def test_argumentos_que_nao_sao_objeto_json_sao_recusados(registro, argumentos):
    with pytest.raises(ArgumentosInvalidos):
        registro.executar("eco", argumentos, None)


def test_json_que_nao_e_objeto_diz_o_motivo(registro):
    with pytest.raises(ArgumentosInvalidos, match="objeto JSON"):
        registro.executar("eco", "[1, 2]", None)
    with pytest.raises(ArgumentosInvalidos, match="JSON válido"):
        registro.executar("eco", "{nao e json", None)


def test_erro_de_validacao_diz_o_campo_mas_nao_repete_o_valor(registro):
    with pytest.raises(ArgumentosInvalidos) as erro:
        registro.executar("eco", {"texto": "ok", "extra": "SEGREDO-123"}, None)
    assert "extra" in str(erro.value) and "SEGREDO-123" not in str(erro.value)
    with pytest.raises(ArgumentosInvalidos) as erro:
        registro.executar("eco", {"texto": ["SEGREDO-456"]}, None)
    assert "texto" in str(erro.value) and "SEGREDO-456" not in str(erro.value)


def test_descricoes_no_formato_de_tool_calling(registro):
    [item] = registro.descricoes()
    assert item["type"] == "function"
    assert item["function"]["name"] == "eco"
    assert item["function"]["description"] == "devolve o texto"
    assert item["function"]["parameters"]["properties"]["texto"]["type"] == "string"
    assert item["function"]["parameters"]["additionalProperties"] is False


# ---------- ferramentas financeiras ----------


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        s.add(Conta(rotulo="conta_itau"))
        s.flush()
        for n, (dia, valor, op, nome) in enumerate(
            [
                (date(2026, 12, 5), -12345, "PIX TRANSF", "FLAVIO"),
                (date(2026, 12, 9), -80000, "PIX QRS", "MERCADO BOM"),
                (date(2026, 12, 10), -50000, "FATURA PAGA", None),
                (date(2026, 12, 11), 150000, "OUTRA", None),
            ]
        ):
            s.add(Transacao(conta_id=1, data=dia, valor_centavos=valor, descricao="x",
                            operacao=op, contraparte=nome, ocorrencia=n))  # fmt: skip
        s.flush()
        yield s


@pytest.fixture
def contexto(sessao) -> Contexto:
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    return Contexto(sessao=sessao, hoje=date(2026, 12, 15), config=config)


@pytest.fixture
def financeiro() -> RegistroFerramentas:
    r = RegistroFerramentas()
    registrar_ferramentas(r)
    return r


def test_registra_as_ferramentas_financeiras(financeiro):
    nomes = [d["function"]["name"] for d in financeiro.descricoes()]
    assert nomes == [
        "total_do_mes", "padrao_de_gastos", "saldo_da_conta", "quanto_ate_o_salario", "boletos_a_vencer", "assinaturas", "parcelas_do_cartao", "maiores_gastos", "gastos_por_dia", "gastos_com", "com_quem_mais_gastei",
        "quanto_posso_gastar", "projecao_de_gastos", "gastos_fixos",
        "gastos_por_categoria", "comparar_com_meses_anteriores", "reclassificar_categoria",
    ]  # fmt: skip


def test_so_a_reclassificacao_grava(financeiro):
    assert [f.nome for f in FERRAMENTAS if f.grava] == ["reclassificar_categoria"]


def test_total_do_mes_sem_detalhe_do_cartao_conta_a_fatura(financeiro, contexto):
    r = financeiro.executar("total_do_mes", {"mes": "2026-12"}, contexto)
    assert r["fatura_paga_do_cartao"]["centavos"] == 50000
    assert r["fatura_paga_ja_detalhada"]["centavos"] == 0
    assert r["saiu_total"]["centavos"] == 142345


def test_total_do_mes_com_detalhe_do_cartao_tira_a_fatura_do_total(financeiro, contexto, sessao):
    sessao.add(Conta(rotulo="cartao_itau", tipo="cartao"))
    sessao.flush()
    sessao.add(Transacao(conta_id=2, data=date(2026, 12, 3), valor_centavos=-7000, descricao="x",
                         operacao="COMPRA CARTAO", contraparte="LOJA X", ocorrencia=1))  # fmt: skip
    sessao.flush()
    r = financeiro.executar("total_do_mes", {"mes": "2026-12"}, contexto)
    assert r["fatura_paga_do_cartao"]["centavos"] == 0
    assert r["fatura_paga_ja_detalhada"]["centavos"] == 50000
    assert r["saiu_total"]["centavos"] == 99345  # 123,45 + 800,00 + 70,00 (a fatura saiu)
    assert "ja_detalhada" in r["aviso"]


DEZEMBRO = {"inicio": "2026-12-01", "fim": "2026-12-31"}


def _dias(resultado) -> list[tuple[str, int]]:
    return [(d["data"], d["total"]["centavos"]) for d in resultado["dias"]]


def test_gastos_por_dia_soma_o_dia_e_conta_a_fatura_que_vale(financeiro, contexto, sessao):
    sessao.add(Transacao(conta_id=1, data=date(2026, 12, 9), valor_centavos=-1000, descricao="x",
                         operacao="PIX QRS", contraparte="OUTRO", ocorrencia=9))  # fmt: skip
    sessao.flush()
    r = financeiro.executar("gastos_por_dia", DEZEMBRO, contexto)
    assert _dias(r) == [("2026-12-05", 12345), ("2026-12-09", 81000), ("2026-12-10", 50000)]
    assert r["dias"][1]["total"]["texto"] == "R$ 810,00"  # entrada do dia 11 não aparece
    assert r["periodo"] == DEZEMBRO and "aviso" in r


def test_gastos_por_dia_fecha_com_o_total_do_mes(financeiro, contexto):
    dias = financeiro.executar("gastos_por_dia", DEZEMBRO, contexto)
    total = financeiro.executar("total_do_mes", {"mes": "2026-12"}, contexto)
    assert sum(c for _, c in _dias(dias)) == total["saiu_total"]["centavos"]


def test_gastos_por_dia_esconde_a_fatura_quando_o_cartao_detalha(financeiro, contexto, sessao):
    sessao.add(Conta(rotulo="cartao_itau", tipo="cartao"))
    sessao.flush()
    sessao.add(Transacao(conta_id=2, data=date(2026, 12, 3), valor_centavos=-7000, descricao="x",
                         operacao="COMPRA CARTAO", contraparte="LOJA X", ocorrencia=1))  # fmt: skip
    sessao.flush()
    r = financeiro.executar("gastos_por_dia", DEZEMBRO, contexto)
    assert _dias(r) == [("2026-12-03", 7000), ("2026-12-05", 12345), ("2026-12-09", 80000)]


def test_gastos_por_dia_respeita_o_periodo_e_vazio_nao_da_erro(financeiro, contexto):
    r = financeiro.executar("gastos_por_dia", {"inicio": "2026-12-06", "fim": "2026-12-09"}, contexto)
    assert _dias(r) == [("2026-12-09", 80000)]  # o limite final entra
    assert financeiro.executar("gastos_por_dia", {"inicio": "2025-01-01", "fim": "2025-01-31"}, contexto)["dias"] == []


def test_gastos_por_dia_recusa_periodo_invalido(financeiro, contexto):
    with pytest.raises(ArgumentosInvalidos):
        financeiro.executar("gastos_por_dia", {"inicio": "2026-12-31", "fim": "2026-12-01"}, contexto)


def test_gastos_por_categoria_ferramenta(financeiro, contexto):
    r = financeiro.executar(
        "gastos_por_categoria", {"inicio": "2026-12-01", "fim": "2026-12-31"}, contexto
    )
    assert [(c["categoria"], c["total"]["centavos"]) for c in r["categorias"]] == [
        ("mercado e alimentação", 80000), ("transferências", 12345),
    ]  # fmt: skip
    assert r["categorias"][0]["total"]["texto"] == "R$ 800,00"
    assert [c["quantidade"] for c in r["categorias"]] == [1, 1]
    assert "automáticas" in r["aviso"] and "fatura" in r["aviso"].lower()


def test_comparar_sem_historico(financeiro, contexto):
    r = financeiro.executar("comparar_com_meses_anteriores", {"mes": "2026-12"}, contexto)
    assert r["mes"] == {"inicio": "2026-12-01", "fim": "2026-12-31"}
    assert r["atual"]["periodo"] == {"inicio": "2026-12-01", "fim": "2026-12-15"}
    assert r["atual"]["saiu_total"]["centavos"] == 142345
    assert r["atual"]["gastos"]["centavos"] == 92345
    assert r["atual"]["fatura_paga_do_cartao"]["centavos"] == 50000
    assert r["meses_anteriores_comparados"] == []
    assert r["media_saiu_total_dos_anteriores"] is None and r["variacao_percentual_do_total"] is None
    mercado = r["categorias"][0]
    assert (mercado["categoria"], mercado["media_dos_anteriores"]["centavos"]) == ("mercado e alimentação", 0)
    assert mercado["variacao_percentual"] is None and mercado["acima_do_normal"] is False


def test_comparar_com_historico(financeiro, sessao, contexto):
    sessao.add(Transacao(conta_id=1, data=date(2026, 11, 5), valor_centavos=-20000, descricao="x",
                         operacao="PIX QRS", contraparte="MERCADO BOM", ocorrencia=900))  # fmt: skip
    sessao.flush()
    r = financeiro.executar("comparar_com_meses_anteriores", {"mes": "2026-12"}, contexto)
    assert len(r["meses_anteriores_comparados"]) == 1
    assert r["media_saiu_total_dos_anteriores"] == {"centavos": 20000, "texto": "R$ 200,00"}
    assert r["variacao_percentual_do_total"] == 612  # (142345 - 20000) / 20000
    mercado = r["categorias"][0]
    assert mercado["media_dos_anteriores"]["texto"] == "R$ 200,00"
    assert (mercado["variacao_percentual"], mercado["acima_do_normal"]) == (300, True)
    assert "150%" in r["aviso"]


def test_comparar_recusa_mes_mal_escrito(financeiro, contexto):
    with pytest.raises(ArgumentosInvalidos):
        financeiro.executar("comparar_com_meses_anteriores", {"mes": "dezembro"}, contexto)


def test_reclassificar_so_roda_depois_da_confirmacao(financeiro, sessao, contexto):
    pedido = {"nome": "flavio", "categoria": "transporte"}
    with pytest.raises(ConfirmacaoNecessaria) as erro:
        financeiro.executar("reclassificar_categoria", pedido, contexto)
    assert erro.value.nome == "reclassificar_categoria"
    assert (erro.value.argumentos.nome, erro.value.argumentos.categoria) == ("flavio", "transporte")
    assert carregar_manuais(sessao) == {}  # nada foi gravado
    r = financeiro.executar("reclassificar_categoria", pedido, contexto, confirmado=True)
    assert r == {"nomes_alterados": ["FLAVIO"], "categoria": "transporte"}
    assert carregar_manuais(sessao) == {"FLAVIO": "transporte"}


def test_reclassificar_categoria_inventada_e_recusada_mesmo_confirmada(financeiro, sessao, contexto):
    for confirmado in (False, True):
        with pytest.raises(ArgumentosInvalidos):
            financeiro.executar(
                "reclassificar_categoria", {"nome": "flavio", "categoria": "inventada"}, contexto, confirmado
            )
    assert carregar_manuais(sessao) == {}


def test_ia_nao_pode_se_autoconfirmar(financeiro, contexto):
    with pytest.raises(ArgumentosInvalidos):
        financeiro.executar(
            "reclassificar_categoria",
            {"nome": "flavio", "categoria": "saúde", "confirmado": True},
            contexto,
        )


def test_esquema_da_reclassificacao_lista_as_categorias(financeiro):
    item = next(d for d in financeiro.descricoes() if d["function"]["name"] == "reclassificar_categoria")
    assert item["function"]["parameters"]["properties"]["categoria"]["enum"] == list(CATEGORIAS)
    assert "GRAVA" in item["function"]["description"]


def test_leitura_nao_precisa_de_confirmacao(financeiro, contexto):
    financeiro.executar("gastos_fixos", {}, contexto, confirmado=False)


def test_nome_vazio_ou_inexistente_na_reclassificacao(financeiro, contexto):
    with pytest.raises(ArgumentosInvalidos):
        financeiro.executar("reclassificar_categoria", {"nome": "", "categoria": "saúde"}, contexto, True)
    with pytest.raises(NomeNaoEncontrado):
        financeiro.executar("reclassificar_categoria", {"nome": "ninguem", "categoria": "saúde"}, contexto, True)


def test_registrar_duas_vezes_falha(financeiro):
    with pytest.raises(FerramentaDuplicada):
        registrar_ferramentas(financeiro)


def test_total_do_mes(financeiro, contexto):
    r = financeiro.executar("total_do_mes", {"mes": "2026-12"}, contexto)
    assert r["periodo"] == {"inicio": "2026-12-01", "fim": "2026-12-31"}
    assert r["gastos"] == {"centavos": 92345, "texto": "R$ 923,45"}
    assert r["fatura_paga_do_cartao"] == {"centavos": 50000, "texto": "R$ 500,00"}
    assert r["saiu_total"] == {"centavos": 142345, "texto": "R$ 1.423,45"}
    assert r["entradas"] == {"centavos": 150000, "texto": "R$ 1.500,00"}
    assert "fatura" in r["aviso"].lower()


@pytest.mark.parametrize("mes", ["2026-13", "2026-00", "2026-1", "26-12", "dezembro", "2026-12-01", "", 202612])
def test_total_do_mes_recusa_mes_mal_escrito(financeiro, contexto, mes):
    with pytest.raises(ArgumentosInvalidos):
        financeiro.executar("total_do_mes", {"mes": mes}, contexto)


def test_maiores_gastos(financeiro, contexto):
    r = financeiro.executar(
        "maiores_gastos", {"inicio": "2026-12-01", "fim": "2026-12-31", "limite": 1}, contexto
    )
    [linha] = r["gastos"]
    assert linha["valor"] == {"centavos": 80000, "texto": "R$ 800,00"}
    assert (linha["data"], linha["operacao"], linha["contraparte"]) == ("2026-12-09", "PIX QRS", "MERCADO BOM")
    assert "fatura" in r["aviso"].lower()


def test_maiores_gastos_limite_padrao_e_limites(financeiro, contexto):
    base = {"inicio": "2026-12-01", "fim": "2026-12-31"}
    assert len(financeiro.executar("maiores_gastos", base, contexto)["gastos"]) == 2
    for limite in (0, 21, "cinco"):
        with pytest.raises(ArgumentosInvalidos):
            financeiro.executar("maiores_gastos", {**base, "limite": limite}, contexto)
    financeiro.executar("maiores_gastos", {**base, "limite": 20}, contexto)  # o máximo vale


def test_gastos_com(financeiro, contexto):
    r = financeiro.executar(
        "gastos_com", {"quem": "Flávio", "inicio": "2026-12-01", "fim": "2026-12-31"}, contexto
    )
    assert r["total"] == {"centavos": 12345, "texto": "R$ 123,45"}
    assert r["quantidade"] == 1
    assert r["nomes_encontrados"] == [
        {"nome": "FLAVIO", "total": {"centavos": 12345, "texto": "R$ 123,45"}, "quantidade": 1}
    ]


def test_com_quem_mais_gastei(financeiro, contexto):
    r = financeiro.executar(
        "com_quem_mais_gastei", {"inicio": "2026-12-01", "fim": "2026-12-31", "limite": 1}, contexto
    )
    assert [n["nome"] for n in r["nomes"]] == ["MERCADO BOM"]
    assert r["periodo"] == {"inicio": "2026-12-01", "fim": "2026-12-31"}


def test_periodo_ao_contrario_ou_data_ruim_e_recusado_sem_repetir_valor(financeiro, contexto):
    with pytest.raises(ArgumentosInvalidos):
        financeiro.executar("com_quem_mais_gastei", {"inicio": "2026-12-31", "fim": "2026-12-01"}, contexto)
    with pytest.raises(ArgumentosInvalidos) as erro:
        financeiro.executar("com_quem_mais_gastei", {"inicio": "SEGREDO", "fim": "2026-12-01"}, contexto)
    assert "SEGREDO" not in str(erro.value)


def test_limite_padrao_e_cinco_nas_duas_ferramentas(financeiro, sessao, contexto):
    for i in range(8):
        sessao.add(Transacao(conta_id=1, data=date(2026, 12, 12), valor_centavos=-(i + 1), descricao="x",
                             operacao="OUTRA", contraparte=f"LOJA {i}", ocorrencia=100 + i))  # fmt: skip
    sessao.flush()
    base = {"inicio": "2026-12-01", "fim": "2026-12-31"}
    assert len(financeiro.executar("maiores_gastos", base, contexto)["gastos"]) == 5
    assert len(financeiro.executar("com_quem_mais_gastei", base, contexto)["nomes"]) == 5


def test_periodo_ao_contrario_diz_que_o_erro_e_do_conjunto(financeiro, contexto):
    with pytest.raises(ArgumentosInvalidos, match=r"\(objeto\)"):
        financeiro.executar("maiores_gastos", {"inicio": "2026-12-31", "fim": "2026-12-01"}, contexto)


def test_ia_nao_pode_mandar_ids_nem_campos_extras(financeiro, contexto):
    base = {"inicio": "2026-12-01", "fim": "2026-12-31"}
    for campo in ("conta_id", "id", "caminho"):
        with pytest.raises(ArgumentosInvalidos):
            financeiro.executar("maiores_gastos", {**base, campo: 1}, contexto)


def test_nome_vazio_e_nome_enorme_sao_recusados(financeiro, contexto):
    base = {"inicio": "2026-12-01", "fim": "2026-12-31"}
    for quem in ("", "x" * 61):
        with pytest.raises(ArgumentosInvalidos):
            financeiro.executar("gastos_com", {**base, "quem": quem}, contexto)
    financeiro.executar("gastos_com", {**base, "quem": "x" * 60}, contexto)  # o máximo vale


def test_resposta_e_json_puro(financeiro, contexto):
    r = financeiro.executar("total_do_mes", {"mes": "2026-12"}, contexto)
    assert json.loads(json.dumps(r)) == r
