"""Testes do registro de ferramentas e das ferramentas financeiras. Dados FALSOS."""

import json
from pathlib import Path
from datetime import date

import pytest
from pydantic import BaseModel, ConfigDict

from grammateus.modulos.financeiro.ferramentas import registrar_ferramentas
from grammateus.modulos.financeiro.modelos import Conta, Transacao
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.ferramentas import (
    ArgumentosInvalidos,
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
        "total_do_mes", "maiores_gastos", "gastos_com", "com_quem_mais_gastei",
        "quanto_posso_gastar", "gastos_fixos",
    ]  # fmt: skip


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
