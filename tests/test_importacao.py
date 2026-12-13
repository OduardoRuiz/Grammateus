"""Testes da importação de OFX. Banco em memória e dados FALSOS."""

from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from grammateus.modulos.financeiro import servicos  # noqa: F401  (garante o pacote)
from grammateus.modulos.financeiro.modelos import TIPO_CARTAO, TIPO_CONTA, ArquivoImportado, Conta, Transacao
from grammateus.modulos.financeiro.servicos import importacao
from grammateus.modulos.financeiro.servicos.importacao import (
    ArquivoJaImportado,
    ConflitoNaImportacao,
    ContaNaoRegistrada,
    importar_ofx,
)
from grammateus.modulos.financeiro.servicos.leitor_ofx import OfxInvalido
from grammateus.nucleo.anonimizador import Anonimizador, VazamentoDetectado
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas

CPF = "111.444.777-35"
HOJE = date(2026, 12, 13)


def _ofx(conta: str, transacoes: list[tuple[str, str, str]]) -> bytes:
    """Monta um OFX falso: lista de (data AAAAMMDD, valor, memo)."""
    blocos = "".join(
        f"<STMTTRN>\n<TRNTYPE>DEBIT\n<DTPOSTED>{d}100000[-03:EST]\n<TRNAMT>{v}\n"
        f"<FITID>{d}00{i}\n<CHECKNUM>1111\n<MEMO>{m}\n</STMTTRN>\n"
        for i, (d, v, m) in enumerate(transacoes, start=1)
    )
    ofx = f"<OFX>\n<BANKACCTFROM>\n<ACCTID>{conta}\n</BANKACCTFROM>\n<BANKTRANLIST>\n{blocos}</BANKTRANLIST>\n</OFX>\n"
    return ofx.encode("cp1252")


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        yield s


@pytest.fixture
def anon() -> Anonimizador:
    return Anonimizador(
        {"conta_itau": "98765-4", "cpf_eduardo": CPF, "nome_eduardo": "Beltrano Álvaro+de Tal Souza"}
    )


BASE = [
    ("20261207", "-4.00", "PIX TRANSF FLAVIO 07 12"),
    ("20261208", "-13.95", "PIX QRS MERCADO BOM 08 12"),
    ("20261210", "-70.02", "JUROS LIMITE DA CONTA"),
]


def test_importa_e_resume(sessao, anon):
    resultado = importar_ofx(sessao, anon, _ofx("98765-4", BASE), HOJE)
    assert (resultado.conta, resultado.lidas, resultado.novas, resultado.duplicadas) == (
        "conta_itau", 3, 3, 0,
    )
    linhas = sessao.scalars(select(Transacao).order_by(Transacao.data)).all()
    assert [(t.valor_centavos, t.operacao, t.contraparte) for t in linhas] == [
        (-400, "PIX TRANSF", "FLAVIO"),
        (-1395, "PIX QRS", "MERCADO BOM"),
        (-7002, "JUROS LIMITE", None),
    ]
    assert sessao.scalar(select(Conta.rotulo)) == "conta_itau"


def test_nomes_dos_tipos_de_conta_sao_os_gravados_no_banco():
    assert (TIPO_CONTA, TIPO_CARTAO) == ("conta", "cartao")


def test_conta_do_ofx_e_do_tipo_conta_por_padrao(sessao, anon):
    importar_ofx(sessao, anon, _ofx("98765-4", BASE), HOJE)
    assert sessao.scalar(select(Conta.tipo)) == "conta"


def test_dados_pessoais_nao_chegam_ao_banco(sessao, anon):
    memos = [
        ("20261207", "-1.00", f"PIX TRANSF CPF {CPF} 07 12"),
        ("20261207", "-2.00", "TED conta 98765-4 ok"),
        ("20261207", "-3.00", "PIX TRANSF Beltrano Tal 07 12"),
    ]
    importar_ofx(sessao, anon, _ofx("98765-4", memos), HOJE)
    descricoes = sessao.scalars(select(Transacao.descricao)).all()
    assert "PIX TRANSF CPF [CPF EDUARDO] 07 12" in descricoes
    assert "TED conta [CONTA ITAU] ok" in descricoes
    assert "PIX TRANSF [NOME EDUARDO] 07 12" in descricoes
    tudo = " ".join(
        str(linha)
        for tabela in ("contas", "transacoes", "arquivos_importados")
        for linha in sessao.execute(text(f"SELECT * FROM {tabela}"))
    )
    for segredo in ("111.444", "11144477735", "98765", "Beltrano", "CHECKNUM", "1111"):
        assert segredo not in tudo


def test_arquivo_ja_importado_e_recusado(sessao, anon):
    conteudo = _ofx("98765-4", BASE)
    importar_ofx(sessao, anon, conteudo, HOJE)
    with pytest.raises(ArquivoJaImportado):
        importar_ofx(sessao, anon, conteudo, HOJE)
    assert len(sessao.scalars(select(Transacao)).all()) == 3


def test_arquivo_registrado_so_com_hash_e_contagens(sessao, anon):
    importar_ofx(sessao, anon, _ofx("98765-4", BASE), HOJE)
    arquivo = sessao.scalar(select(ArquivoImportado))
    assert len(arquivo.sha256) == 64
    assert (arquivo.importado_em, arquivo.transacoes_lidas, arquivo.transacoes_novas) == (HOJE, 3, 3)


def test_arquivo_que_se_sobrepoe_nao_duplica(sessao, anon):
    importar_ofx(sessao, anon, _ofx("98765-4", BASE), HOJE)
    maior = [*BASE, ("20261211", "-9.90", "PAY Games")]
    resultado = importar_ofx(sessao, anon, _ofx("98765-4", maior), HOJE)
    assert (resultado.lidas, resultado.novas, resultado.duplicadas) == (4, 1, 3)
    assert len(sessao.scalars(select(Transacao)).all()) == 4


def test_linhas_identicas_no_mesmo_arquivo_nao_viram_uma(sessao, anon):
    cafes = [("20261207", "-5.00", "PAY Cafe"), ("20261207", "-5.00", "PAY Cafe")]
    resultado = importar_ofx(sessao, anon, _ofx("98765-4", cafes), HOJE)
    assert resultado.novas == 2
    assert sorted(sessao.scalars(select(Transacao.ocorrencia)).all()) == [1, 2]
    # um arquivo maior com os mesmos dois cafés mais um terceiro: só o terceiro é novo
    tres = [*cafes, ("20261207", "-5.00", "PAY Cafe")]
    resultado = importar_ofx(sessao, anon, _ofx("98765-4", tres), HOJE)
    assert (resultado.novas, resultado.duplicadas) == (1, 2)


def test_arquivo_que_termina_num_dia_ja_importado_nao_duplica(sessao, anon):
    importar_ofx(sessao, anon, _ofx("98765-4", BASE), HOJE)
    antes = [("20261206", "-1.00", "PAY Padaria"), *BASE]  # começa um dia antes, termina no mesmo dia
    resultado = importar_ofx(sessao, anon, _ofx("98765-4", antes), HOJE)
    assert (resultado.novas, resultado.duplicadas) == (1, 3)


def test_banco_recusa_conta_e_arquivo_repetidos(sessao):
    sessao.add(Conta(rotulo="conta_x"))
    sessao.flush()
    sessao.add(Conta(rotulo="conta_x"))
    with pytest.raises(IntegrityError):
        sessao.flush()
    sessao.rollback()
    sessao.add(Conta(rotulo="conta_y"))
    sessao.flush()
    for _ in range(2):
        sessao.add(
            ArquivoImportado(sha256="a" * 64, conta_id=1, importado_em=HOJE, transacoes_lidas=0, transacoes_novas=0)
        )
    with pytest.raises(IntegrityError):
        sessao.flush()


def test_banco_recusa_linha_repetida_so_quando_tudo_igual(sessao):
    sessao.add(Conta(rotulo="conta_x"))
    sessao.flush()

    def linha(descricao="a", ocorrencia=1, valor=-100):
        return Transacao(
            conta_id=1, data=HOJE, valor_centavos=valor, descricao=descricao, operacao="OUTRA", ocorrencia=ocorrencia
        )

    sessao.add_all([linha(), linha(descricao="b"), linha(ocorrencia=2), linha(valor=-200)])
    sessao.flush()  # todas diferentes em algum campo da chave: passam
    sessao.add(linha())
    with pytest.raises(IntegrityError):
        sessao.flush()


def test_conta_nao_registrada_nao_grava_nada(sessao, anon):
    with pytest.raises(ContaNaoRegistrada) as erro:
        importar_ofx(sessao, anon, _ofx("11111-1", BASE), HOJE)
    assert "11111" not in str(erro.value)
    assert sessao.scalars(select(Conta)).all() == []
    assert sessao.scalars(select(Transacao)).all() == []


def test_vazamento_aborta_antes_de_gravar(sessao, anon, monkeypatch):
    original = anon.anonimizar

    def falha_na_segunda(texto: str) -> str:
        if "MERCADO" in texto:
            raise VazamentoDetectado("O valor 'x' ainda aparece no texto.")
        return original(texto)

    monkeypatch.setattr(anon, "anonimizar", falha_na_segunda)
    with pytest.raises(VazamentoDetectado):
        importar_ofx(sessao, anon, _ofx("98765-4", BASE), HOJE)
    assert sessao.scalars(select(Conta)).all() == []
    assert sessao.scalars(select(Transacao)).all() == []
    assert sessao.scalars(select(ArquivoImportado)).all() == []


def test_arquivo_invalido_nao_grava_nada(sessao, anon):
    with pytest.raises(OfxInvalido):
        importar_ofx(sessao, anon, b"isto nao e um ofx", HOJE)
    assert sessao.scalars(select(ArquivoImportado)).all() == []


def test_arquivo_sem_transacoes_registra_o_arquivo(sessao, anon):
    resultado = importar_ofx(sessao, anon, _ofx("98765-4", []), HOJE)
    assert (resultado.lidas, resultado.novas, resultado.duplicadas) == (0, 0, 0)
    assert len(sessao.scalars(select(ArquivoImportado)).all()) == 1


def test_acentos_do_arquivo_cp1252_sao_lidos(sessao, anon):
    importar_ofx(sessao, anon, _ofx("98765-4", [("20261207", "-1.00", "PAY AÇAÍ")]), HOJE)
    assert sessao.scalar(select(Transacao.contraparte)) == "AÇAÍ"


def test_unique_do_banco_e_a_garantia_final(sessao, anon, monkeypatch):
    importar_ofx(sessao, anon, _ofx("98765-4", BASE), HOJE)
    # finge que a checagem prévia não viu nada: o UNIQUE do banco tem que barrar
    monkeypatch.setattr(importacao, "_chaves_existentes", lambda *a, **k: set())
    maior = [*BASE, ("20261211", "-9.90", "PAY Games")]
    with pytest.raises(ConflitoNaImportacao):
        importar_ofx(sessao, anon, _ofx("98765-4", maior), HOJE)
