"""Testes do módulo de contratos. Tudo FALSO: contrato, CPF, nome, IA e embeddings."""

import json
from datetime import date

import pytest
from sqlalchemy import select

from grammateus.modulos.contratos import ferramentas as ferr
from grammateus.modulos.contratos.esquemas import Carencia, Ficha
from grammateus.modulos.contratos.modelos import Contrato, Trecho
from grammateus.modulos.contratos.servicos import busca, calculos, fichas
from grammateus.modulos.contratos.servicos.ingestao import (
    ApelidoInvalido,
    ContratoJaImportado,
    FichaInvalida,
    desempacotar_vetor,
    empacotar_vetor,
    extrair_ficha,
    importar_contrato,
)
from grammateus.modulos.contratos.servicos.leitura import ContratoIlegivel, ler_contrato, para_markdown
from grammateus.modulos.contratos.servicos.trechos import TAMANHO_MAXIMO, dividir
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from pathlib import Path

from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import ArgumentosInvalidos, RegistroFerramentas
from tests.contrato_falso import FICHA, TEXTO, EmbeddingsFalso, pdf_simples, resposta_ficha
from tests.llm_falso import LLMFalso, texto

HOJE = date(2026, 7, 10)
ANON = {"CPF_EDUARDO": "111.444.777-35", "NOME_EDUARDO": "Beltrano Álvaro+de Tal Souza"}


@pytest.fixture
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        yield s


def _ficha(**mudancas) -> Ficha:
    return Ficha.model_validate({**FICHA, **mudancas})


def _importar(sessao, llm=None, embedder=None, conteudo=TEXTO.encode(), apelido="plano_saude"):
    llm = llm or LLMFalso([resposta_ficha()])
    return importar_contrato(sessao, Anonimizador(ANON), llm, embedder, conteudo, ".md", apelido, "plano de saúde", HOJE)


def _contexto(sessao, embedder=None, hoje=HOJE):
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    return Contexto(sessao=sessao, hoje=hoje, config=config, embeddings=embedder)


# ---------- ficha (validação) ----------


def test_ficha_valida():
    f = _ficha()
    assert f.vigencia_meses == 12 and f.carencias[0] == Carencia(procedimento="parto", dias=300)


@pytest.mark.parametrize(
    "mudanca",
    [
        {"multa_tipo": "valor_fixo", "multa_valor_centavos": None},
        {"multa_percentual": None},
        {"mensalidade_centavos": None},
        {"vigencia_meses": None},
        {"extra": 1},
        {"multa_tipo": "outra"},
        {"aviso_previo_dias": -1},
        {"multa_percentual": 101},
        {"carencias": [{"procedimento": "x", "dias": 1}]},
        {"inicio": "ontem"},
    ],
)
def test_ficha_invalida(mudanca):
    with pytest.raises(ValueError):
        _ficha(**mudanca)


# ---------- carência ----------


def test_carencia_nao_cumprida_diz_quando_libera():
    r = calculos.carencia_cumprida(_ficha(), "parto", HOJE)
    assert (r.cumprida, r.liberada_em, r.dias_que_faltam, r.prazo_dias) == (False, date(2026, 11, 6), 119, 300)


def test_carencia_cumprida():
    r = calculos.carencia_cumprida(_ficha(), "Consultas", HOJE)  # plural casa com 'consulta'
    assert r.cumprida and r.procedimento == "consulta" and r.dias_que_faltam == 0


def test_carencia_no_dia_exato_conta_como_cumprida():
    assert calculos.carencia_cumprida(_ficha(), "parto", date(2026, 11, 6)).cumprida
    assert not calculos.carencia_cumprida(_ficha(), "parto", date(2026, 11, 5)).cumprida


def test_carencia_ignora_acento_e_maiuscula():
    assert calculos.carencia_cumprida(_ficha(), "RESSONANCIA MAGNETICA", HOJE).prazo_dias == 180


def test_carencia_por_palavra_parcial():
    assert calculos.carencia_cumprida(_ficha(), "ressonância", HOJE).procedimento == "ressonância magnética"


def test_carencia_procedimento_desconhecido_lista_os_que_constam():
    with pytest.raises(calculos.ProcedimentoNaoEncontrado, match="parto"):
        calculos.carencia_cumprida(_ficha(), "cirurgia", HOJE)


def test_carencia_ambigua():
    f = _ficha(carencias=[{"procedimento": "exame de sangue", "dias": 10}, {"procedimento": "exame de imagem", "dias": 20}])
    with pytest.raises(calculos.ProcedimentoAmbiguo):
        calculos.carencia_cumprida(f, "exame", HOJE)


def test_carencia_nome_igual_vence_o_parcial():
    f = _ficha(carencias=[{"procedimento": "exame", "dias": 10}, {"procedimento": "exame de sangue", "dias": 20}])
    assert calculos.carencia_cumprida(f, "exame", HOJE).prazo_dias == 10


def test_carencia_pedido_vazio():
    with pytest.raises(calculos.ProcedimentoNaoEncontrado):
        calculos.carencia_cumprida(_ficha(), "  ", HOJE)


# ---------- meses ----------


@pytest.mark.parametrize(
    ("inicio", "hoje", "esperado"),
    [
        (date(2026, 1, 10), date(2026, 7, 10), 6),
        (date(2026, 1, 10), date(2026, 7, 9), 5),
        (date(2026, 1, 31), date(2026, 2, 28), 0),
        (date(2026, 1, 10), date(2026, 1, 10), 0),
        (date(2026, 6, 1), date(2026, 1, 1), 0),  # ainda não começou
        (date(2025, 12, 15), date(2026, 12, 15), 12),
    ],
)
def test_meses_completos(inicio, hoje, esperado):
    assert calculos.meses_completos(inicio, hoje) == esperado


@pytest.mark.parametrize(
    ("dia", "n", "esperado"),
    [
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2026, 1, 10), 12, date(2027, 1, 10)),
        (date(2026, 11, 30), 3, date(2027, 2, 28)),
        (date(2024, 1, 31), 1, date(2024, 2, 29)),
    ],
)
def test_somar_meses(dia, n, esperado):
    assert calculos.somar_meses(dia, n) == esperado


# ---------- cancelamento ----------


def test_cancelamento_percentual_com_aviso():
    r = calculos.custo_cancelamento(_ficha(), HOJE)
    assert (r.meses_restantes, r.multa_centavos, r.aviso_previo_centavos, r.total_centavos) == (6, 60000, 50000, 110000)
    assert not r.fora_da_vigencia and len(r.passos) == 3


def test_cancelamento_depois_da_vigencia_nao_tem_multa():
    r = calculos.custo_cancelamento(_ficha(), date(2027, 1, 10))
    assert r.fora_da_vigencia and r.multa_centavos == 0 and r.meses_restantes == 0 and r.total_centavos == 50000


def test_cancelamento_um_dia_antes_do_fim_ainda_paga():
    r = calculos.custo_cancelamento(_ficha(), date(2027, 1, 9))
    assert not r.fora_da_vigencia and r.meses_restantes == 1 and r.multa_centavos == 10000


def test_cancelamento_valor_fixo():
    f = _ficha(multa_tipo="valor_fixo", multa_valor_centavos=30000, multa_percentual=None, aviso_previo_dias=0)
    r = calculos.custo_cancelamento(f, HOJE)
    assert r.multa_centavos == 30000 and r.aviso_previo_centavos == 0 and r.total_centavos == 30000


def test_cancelamento_sem_multa():
    f = _ficha(multa_tipo="nenhuma", multa_percentual=None, aviso_previo_dias=15)
    r = calculos.custo_cancelamento(f, HOJE)
    assert r.multa_centavos == 0 and r.aviso_previo_centavos == 25000  # meia mensalidade


def test_cancelamento_aviso_sem_mensalidade_avisa_e_nao_inventa():
    f = _ficha(multa_tipo="nenhuma", multa_percentual=None, mensalidade_centavos=None)
    r = calculos.custo_cancelamento(f, HOJE)
    assert r.aviso_previo_centavos == 0 and any("mensalidade" in p for p in r.passos)


def test_cancelamento_vigencia_indeterminada():
    f = _ficha(multa_tipo="valor_fixo", multa_valor_centavos=1000, multa_percentual=None, vigencia_meses=None)
    r = calculos.custo_cancelamento(f, HOJE)
    assert r.meses_restantes is None and not r.fora_da_vigencia and r.multa_centavos == 1000


def test_cancelamento_percentual_arredonda_para_baixo():
    f = _ficha(mensalidade_centavos=33333, multa_percentual=15, aviso_previo_dias=0)
    assert calculos.custo_cancelamento(f, HOJE).multa_centavos == 33333 * 6 * 15 // 100


# ---------- leitura e trechos ----------


def test_markdown_marca_clausulas():
    md = para_markdown("Texto\nCláusula 2 - X\n\n\n\nArtigo 3\nfim")
    assert "## Cláusula 2 - X" in md and "## Artigo 3" in md and "\n\n\n" not in md


def test_markdown_nao_duplica_titulo_ja_marcado():
    assert para_markdown("## Cláusula 1").count("#") == 2


def test_ler_pdf():
    linhas = ["Clausula 1 - Vigencia", "O contrato dura doze meses a partir da assinatura.", "Clausula 2 - Multa", "Multa de vinte por cento."]
    md = ler_contrato(pdf_simples(linhas), ".PDF")
    assert "## Clausula 1 - Vigencia" in md and "vinte por cento" in md


@pytest.mark.parametrize(
    ("conteudo", "ext"),
    [(b"", ".md"), (b"curto", ".md"), (b"x" * 100, ".docx"), (b"\xff\xfe" * 100, ".txt"), (b"nao e pdf" * 20, ".pdf"), (b"x" * (21 * 1024 * 1024), ".md")],
)
def test_leitura_recusa(conteudo, ext):
    with pytest.raises(ContratoIlegivel):
        ler_contrato(conteudo, ext)


def test_pdf_sem_texto_e_recusado():
    with pytest.raises(ContratoIlegivel):
        ler_contrato(pdf_simples([]), ".pdf")


def test_dividir_por_clausula():
    t = dividir(para_markdown(TEXTO))
    assert [x.clausula for x in t] == [None, "Cláusula 1 - Da vigência", "Cláusula 5 - Das carências", "Cláusula 8 - Da rescisão"]
    assert "Parto: 300 dias" in t[2].texto


def test_dividir_corta_trecho_grande():
    t = dividir("## Cláusula 1\n" + "a" * (TAMANHO_MAXIMO * 2 + 10))
    assert len(t) == 3 and all(len(x.texto) <= TAMANHO_MAXIMO for x in t) and {x.clausula for x in t} == {"Cláusula 1"}


def test_dividir_junta_paragrafos_pequenos_e_separa_ao_estourar():
    paragrafos = "\n\n".join(["b" * 500] * 5)
    t = dividir(paragrafos)
    assert len(t) == 3 and all(len(x.texto) <= TAMANHO_MAXIMO for x in t)


def test_dividir_vazio():
    assert dividir("") == [] and dividir("## só título") == []


def test_titulo_longo_e_cortado():
    assert len(dividir("## " + "T" * 300 + "\ncorpo")[0].clausula) == 120


# ---------- ficha pela IA ----------


def test_extrair_ficha_aceita_json_cercado_e_so_manda_texto_anonimizado():
    llm = LLMFalso([resposta_ficha(cercada=True)])
    assert extrair_ficha(llm, "texto anonimizado").vigencia_meses == 12
    assert "texto anonimizado" in llm.recebidas[0][1]["content"]


@pytest.mark.parametrize(
    "resposta",
    [texto("sem json"), texto("{quebrado"), texto("[1, 2]"), texto('{"inicio": "2026-01-10", "inventado": 1}'), texto('{"inicio": "x"}'), texto("")],
)
def test_ficha_invalida_da_ia_e_recusada(resposta):
    with pytest.raises(FichaInvalida):
        extrair_ficha(LLMFalso([resposta]), "t")


def test_erro_da_ficha_diz_os_campos_sem_repetir_valores():
    with pytest.raises(FichaInvalida) as e:
        extrair_ficha(LLMFalso([texto('{"inicio": "valor-secreto-xyz"}')]), "t")
    assert "inicio" in str(e.value) and "secreto" not in str(e.value)


def test_texto_para_ficha_e_limitado():
    llm = LLMFalso([resposta_ficha()])
    extrair_ficha(llm, "z" * 200_000)
    assert len(llm.recebidas[0][1]["content"]) == 60_000


# ---------- importação ----------


def test_importar_anonimiza_antes_de_gravar_e_de_enviar_a_ia(sessao):
    llm, emb = LLMFalso([resposta_ficha()]), EmbeddingsFalso()
    r = _importar(sessao, llm, emb)
    assert (r.apelido, r.trechos, r.com_embeddings) == ("plano_saude", 4, True)
    sessao.commit()
    tudo = " ".join(t.texto for t in sessao.scalars(select(Trecho)))
    enviado = json.dumps(llm.recebidas) + json.dumps(emb.recebidos)
    for texto_ in (tudo, enviado):
        assert "111.444.777-35" not in texto_ and "Beltrano" not in texto_
    assert "[CPF EDUARDO]" in tudo and "[NOME EDUARDO]" in tudo


def test_importar_guarda_hash_e_nao_o_original(sessao):
    _importar(sessao)
    contrato = sessao.scalar(select(Contrato))
    import hashlib

    assert contrato.sha256 == hashlib.sha256(TEXTO.encode()).hexdigest()
    assert not contrato.ficha_revisada and contrato.importado_em == HOJE and contrato.tipo == "plano de saúde"


def test_importar_sem_embedder_guarda_trechos_sem_vetor(sessao):
    r = _importar(sessao, embedder=None)
    assert not r.com_embeddings and all(t.embedding is None for t in sessao.scalars(select(Trecho)))


def test_reimportar_o_mesmo_arquivo_ou_apelido_e_recusado(sessao):
    _importar(sessao)
    sessao.commit()
    with pytest.raises(ContratoJaImportado):
        _importar(sessao, LLMFalso([resposta_ficha()]), apelido="outro_nome")  # mesmo arquivo
    with pytest.raises(ContratoJaImportado):
        _importar(sessao, LLMFalso([resposta_ficha()]), conteudo=(TEXTO + " outro").encode())  # mesmo apelido


@pytest.mark.parametrize("apelido", ["", "a", "Plano Saude", "plano-saude", "x" * 41, "plano/saude", "plano_saúde"])
def test_apelido_invalido(sessao, apelido):
    with pytest.raises(ApelidoInvalido):
        _importar(sessao, apelido=apelido)


def test_tipo_vazio_ou_grande_e_recusado(sessao):
    for tipo in ("  ", "t" * 41):
        with pytest.raises(ApelidoInvalido):
            importar_contrato(sessao, Anonimizador(ANON), LLMFalso([]), None, TEXTO.encode(), ".md", "abc", tipo, HOJE)


def test_ficha_ruim_nao_grava_nada(sessao):
    with pytest.raises(FichaInvalida):
        _importar(sessao, LLMFalso([texto("sem json")]))
    assert sessao.scalar(select(Contrato)) is None and sessao.scalar(select(Trecho)) is None


def test_vazamento_na_anonimizacao_aborta_antes_da_ia(sessao):
    class Sempre(Anonimizador):
        def verificar_sem_vazamento(self, texto):
            from grammateus.nucleo.anonimizador import VazamentoDetectado

            raise VazamentoDetectado("falhou")

    llm = LLMFalso([])
    with pytest.raises(Exception, match="falhou"):
        importar_contrato(sessao, Sempre(ANON), llm, None, TEXTO.encode(), ".md", "abc", "t", HOJE)
    assert llm.recebidas == []


def test_embeddings_em_quantidade_errada_aborta(sessao):
    class Curto:
        def vetores(self, textos):
            return [[1.0]]

    with pytest.raises(FichaInvalida):
        _importar(sessao, embedder=Curto())
    assert sessao.scalar(select(Contrato)) is None


def test_vetor_ida_e_volta():
    v = [0.5, -1.25, 3.0]
    assert desempacotar_vetor(empacotar_vetor(v)) == v


# ---------- revisão ----------


def test_ficha_so_vale_depois_de_revisada(sessao):
    _importar(sessao)
    with pytest.raises(fichas.FichaNaoRevisada):
        fichas.ficha_revisada(sessao, "plano_saude")
    fichas.aprovar_ficha(sessao, "plano_saude")
    contrato, ficha = fichas.ficha_revisada(sessao, "PLANO_SAUDE ")
    assert contrato.apelido == "plano_saude" and ficha.vigencia_meses == 12


def test_substituir_ficha_exige_nova_revisao(sessao):
    _importar(sessao)
    fichas.aprovar_ficha(sessao, "plano_saude")
    fichas.substituir_ficha(sessao, "plano_saude", _ficha(vigencia_meses=24))
    assert fichas.ficha_do_contrato(sessao, "plano_saude").vigencia_meses == 24
    with pytest.raises(fichas.FichaNaoRevisada):
        fichas.ficha_revisada(sessao, "plano_saude")


def test_contrato_inexistente_lista_os_que_existem(sessao):
    _importar(sessao)
    with pytest.raises(fichas.ContratoNaoEncontrado, match="plano_saude"):
        fichas.obter_contrato(sessao, "outro")


# ---------- busca ----------


def test_busca_acha_o_trecho_certo_com_a_clausula(sessao):
    emb = EmbeddingsFalso()
    _importar(sessao, embedder=emb)
    achados = busca.buscar(sessao, emb, "plano_saude", "Multa de 20% das mensalidades restantes", limite=2)
    assert achados[0].clausula == "Cláusula 8 - Da rescisão" and len(achados) == 2
    assert achados[0].semelhanca >= achados[1].semelhanca


def test_busca_limita_o_numero_de_trechos(sessao):
    emb = EmbeddingsFalso()
    _importar(sessao, embedder=emb)
    assert len(busca.buscar(sessao, emb, "plano_saude", "qualquer coisa")) == 3
    assert len(busca.buscar(sessao, emb, "plano_saude", "qualquer coisa", limite=100)) == 4  # só há 4 trechos


def test_busca_sem_embedder_ou_sem_vetores(sessao):
    _importar(sessao, embedder=None)
    with pytest.raises(busca.BuscaIndisponivel):
        busca.buscar(sessao, None, "plano_saude", "x")
    with pytest.raises(busca.BuscaIndisponivel):
        busca.buscar(sessao, EmbeddingsFalso(), "plano_saude", "x")


def test_cosseno():
    assert busca.cosseno([1, 0], [1, 0]) == pytest.approx(1.0)
    assert busca.cosseno([1, 0], [0, 1]) == 0.0
    assert busca.cosseno([1, 1], [-1, -1]) == pytest.approx(-1.0)
    assert busca.cosseno([0, 0], [1, 1]) == 0.0
    assert busca.cosseno([1], [1, 1]) == 0.0


# ---------- ferramentas ----------


@pytest.fixture
def registro():
    r = RegistroFerramentas()
    ferr.registrar_ferramentas(r)
    return r


def _pronto(sessao, aprovar=True):
    emb = EmbeddingsFalso()
    _importar(sessao, embedder=emb)
    if aprovar:
        fichas.aprovar_ficha(sessao, "plano_saude")
    return _contexto(sessao, emb)


def test_ferramentas_so_calculam_com_ficha_revisada(sessao, registro):
    ctx = _pronto(sessao, aprovar=False)
    for nome, args in [
        ("custo_cancelamento", {"contrato": "plano_saude"}),
        ("carencia_cumprida", {"contrato": "plano_saude", "procedimento": "parto"}),
        ("ficha_do_contrato", {"contrato": "plano_saude"}),
    ]:
        with pytest.raises(fichas.FichaNaoRevisada):
            registro.executar(nome, args, ctx)


def test_custo_cancelamento_pela_ferramenta(sessao, registro):
    r = registro.executar("custo_cancelamento", {"contrato": "plano_saude"}, _pronto(sessao))
    assert r["total"] == {"centavos": 110000, "texto": "R$ 1.100,00"} and r["multa"]["texto"] == "R$ 600,00"
    assert "Não substitui conferir o contrato" in r["aviso"]


def test_hoje_vem_do_contexto_e_nao_da_ia(sessao, registro):
    ctx = _pronto(sessao)
    with pytest.raises(ArgumentosInvalidos):
        registro.executar("custo_cancelamento", {"contrato": "plano_saude", "hoje": "2030-01-01"}, ctx)


def test_carencia_pela_ferramenta(sessao, registro):
    r = registro.executar("carencia_cumprida", {"contrato": "plano_saude", "procedimento": "parto"}, _pronto(sessao))
    assert r["cumprida"] is False and r["liberada_em"] == "2026-11-06" and r["dias_que_faltam"] == 119


def test_listar_contratos(sessao, registro):
    r = registro.executar("listar_contratos", {}, _pronto(sessao, aprovar=False))
    assert r["contratos"] == [{"apelido": "plano_saude", "tipo": "plano de saúde", "ficha_revisada": False, "importado_em": "2026-07-10"}]


def test_ficha_do_contrato_pela_ferramenta(sessao, registro):
    r = registro.executar("ficha_do_contrato", {"contrato": "plano_saude"}, _pronto(sessao))
    assert r["ficha"]["aviso_previo_dias"] == 30


def test_buscar_no_contrato_cita_a_clausula(sessao, registro):
    r = registro.executar("buscar_no_contrato", {"contrato": "plano_saude", "pergunta": "Multa de 20% das mensalidades restantes. Aviso prévio de 30 dias."}, _pronto(sessao))
    assert r["trechos"][0]["clausula"].startswith("Cláusula") and "Cite a cláusula" in r["como_responder"]


@pytest.mark.parametrize(
    ("nome", "args"),
    [
        ("custo_cancelamento", {}),
        ("custo_cancelamento", {"contrato": "x"}),
        ("carencia_cumprida", {"contrato": "plano_saude"}),
        ("buscar_no_contrato", {"contrato": "plano_saude", "pergunta": "ab"}),
        ("buscar_no_contrato", {"contrato": "plano_saude", "pergunta": "abc", "limite": 99}),
        ("listar_contratos", {"x": 1}),
    ],
)
def test_ferramentas_validam_argumentos(sessao, registro, nome, args):
    with pytest.raises(ArgumentosInvalidos):
        registro.executar(nome, args, _pronto(sessao))


@pytest.mark.parametrize(
    ("titulo", "esperado"),
    [
        ("Cláusula 8 - Da rescisão", "Cláusula 8"),
        ("CLAUSULA 5.2 Das carências", "CLAUSULA 5.2"),
        ("Art. 3º Do prazo", "Art. 3"),
        ("Das disposições gerais", "Das disposições gerais"),
        (None, None),
        ("", None),
    ],
)
def test_rotulo_da_clausula(titulo, esperado):
    assert ferr.rotulo_da_clausula(titulo) == esperado


def test_busca_devolve_o_que_citar(sessao, registro):
    r = registro.executar("buscar_no_contrato", {"contrato": "plano_saude", "pergunta": "Multa de 20% das mensalidades restantes."}, _pronto(sessao))
    assert "Cláusula 8" in r["citar"] and None not in r["citar"]
