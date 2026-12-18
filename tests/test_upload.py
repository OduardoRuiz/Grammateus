"""Tipo de arquivo, sala de espera e as duas fases do upload no painel. Tudo FALSO, sem rede."""

import hashlib
import io
import zipfile
from datetime import date
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from grammateus.modulos.contratos.modelos import Contrato, Trecho
from grammateus.modulos.financeiro.modelos import ArquivoImportado, Conta, Transacao
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.pendencias import PendenciaInvalida, Pendencias, PendenciasDemais
from grammateus.nucleo.tipo_de_arquivo import detectar_tipo
from grammateus.painel import upload as modulo_upload
from grammateus.painel.app import criar_app
from scripts.dados_falsos import fatura_exemplo, montar_xlsx
from contrato_falso import TEXTO, EmbeddingsFalso, pdf_com_paginas, pdf_simples, resposta_ficha
from llm_falso import LLMFalso
from test_importacao import BASE, _ofx

HOJE = date(2026, 12, 13)
SETEMBRO_01 = 46266
OCTET = {"Content-Type": "application/octet-stream"}
CPF = "111.444.777-35"


# ---------- tipo de arquivo (pelo conteúdo) ----------


def test_detecta_cada_tipo_pelo_conteudo():
    assert detectar_tipo(_ofx("98765-4", BASE)) == "extrato_ofx"
    assert detectar_tipo(b"OFXHEADER:100\nDATA:OFXSGML\n") == "extrato_ofx"
    assert detectar_tipo(b'<?xml version="1.0"?><?OFX OFXHEADER="200"?><ofx>x</ofx>') == "extrato_ofx"
    assert detectar_tipo(fatura_exemplo([(SETEMBRO_01, "Loja", 10.0)])) == "fatura_xlsx"
    assert detectar_tipo(pdf_simples(["Cláusula 1"])) == "contrato_pdf"
    assert detectar_tipo(TEXTO.encode()) == "contrato_texto"
    assert detectar_tipo("# Contrato\n\ntexto".encode()) == "contrato_texto"


def test_nao_reconhece_vazio_binario_zip_comum_e_texto_que_nao_e_utf8():
    assert detectar_tipo(b"") is None
    assert detectar_tipo(b"\x00\x01\x02binario") is None
    assert detectar_tipo(b"\xff\xfe\xfa texto em latin-1 \xe9") is None
    assert detectar_tipo(b"PK\x03\x04lixo") is None  # zip quebrado
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("leiame.txt", "oi")
    assert detectar_tipo(buf.getvalue()) is None  # zip que não é planilha


def test_o_nome_do_arquivo_nao_conta_so_o_conteudo():
    pdf = pdf_simples(["x"])
    assert detectar_tipo(pdf) == "contrato_pdf"  # mesmo que se chame extrato.ofx, a função nem recebe o nome
    assert detectar_tipo(b"%PDF-1.4 ... <OFX>") == "contrato_pdf"  # PDF vem antes de qualquer outra pista


def test_ofx_so_vale_nos_primeiros_bytes():
    assert detectar_tipo(b"a" * 5000 + b"<OFX>") == "contrato_texto"


# ---------- sala de espera ----------


class Relogio:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_token_vale_uma_vez():
    r = Relogio()
    p: Pendencias[str] = Pendencias(r)
    token = p.guardar("coisa")
    assert p.retirar(token) == "coisa"
    with pytest.raises(PendenciaInvalida) as erro:
        p.retirar(token)
    assert erro.value.status_http == 404 and "coisa" not in str(erro.value)


def test_token_vence_exatamente_aos_600_segundos():
    r = Relogio()
    p: Pendencias[str] = Pendencias(r)
    a, b = p.guardar("a"), p.guardar("b")
    r.t += 599.9
    assert p.retirar(a) == "a"
    r.t += 0.1
    with pytest.raises(PendenciaInvalida):
        p.retirar(b)


def test_limite_de_tres_e_vencidos_liberam_vaga():
    r = Relogio()
    p: Pendencias[int] = Pendencias(r)
    tokens = [p.guardar(i) for i in range(3)]
    with pytest.raises(PendenciasDemais) as erro:
        p.guardar(99)
    assert erro.value.status_http == 429 and p.quantos() == 3
    p.descartar(tokens[0])
    p.guardar(3)  # abriu vaga
    r.t += 601
    assert p.quantos() == 0
    for i in range(3):
        p.guardar(i)


def test_descartar_token_que_nao_existe_nao_levanta_e_token_inventado_e_recusado():
    p: Pendencias[int] = Pendencias(Relogio())
    p.descartar("nada")
    with pytest.raises(PendenciaInvalida):
        p.retirar("inventado")


# ---------- upload pelo painel ----------


def _montar(anonimizador="padrao", llm="padrao", embedder="padrao", relogio=None):
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    if anonimizador == "padrao":
        anonimizador = Anonimizador({
            "CONTA_ITAU": "98765-4", "CARTAO_ITAU": "7777|8888", "CPF_EDUARDO": CPF,
            "NOME_EDUARDO": "Beltrano Álvaro+de Tal Souza",
        })  # fmt: skip
    if llm == "padrao":
        llm = LLMFalso([resposta_ficha()])
    if embedder == "padrao":
        embedder = EmbeddingsFalso()
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    app = criar_app(
        config, fabrica, hoje=lambda: HOJE, hosts_extras=["testserver"], anonimizador=anonimizador,
        llm=llm, embeddings=embedder, relogio_do_upload=relogio or Relogio(),
    )  # fmt: skip
    return TestClient(app), fabrica, llm, embedder


def _previa(c, conteudo, **cab):
    return c.post("/api/upload/previa", content=conteudo, headers={**OCTET, **cab})


def _confirmar(c, token):
    return c.post("/api/upload/confirmar", json={"token": token, "confirmado": True})


def _contagens(fabrica):
    with fabrica() as s:
        return s.query(Transacao).count(), s.query(Contrato).count(), s.query(ArquivoImportado).count()


def test_extrato_previa_nao_grava_e_confirmar_grava():
    c, fabrica, *_ = _montar()
    r = _previa(c, _ofx("98765-4", BASE))
    assert r.status_code == 200
    dados = r.json()
    assert dados["validade_segundos"] == 600 and len(dados["token"]) >= 30
    resumo = dados["resumo"]
    assert (resumo["tipo"], resumo["tipo_conta"], resumo["conta"]) == ("extrato", "conta", "conta_itau")
    assert (resumo["lidas"], resumo["novas"], resumo["duplicadas"]) == (3, 3, 0)
    assert (resumo["inicio"], resumo["fim"]) == ("2026-12-07", "2026-12-10")
    assert (resumo["total_saidas_centavos"], resumo["total_entradas_centavos"]) == (400 + 1395 + 7002, 0)
    assert _contagens(fabrica) == (0, 0, 0)  # a prévia não gravou nada, nem a conta
    with fabrica() as s:
        assert s.query(Conta).count() == 0
    ok = _confirmar(c, dados["token"])
    assert ok.status_code == 200
    assert ok.json() == {"tipo": "extrato", "conta": "conta_itau", "lidas": 3, "novas": 3, "duplicadas": 0}
    assert _contagens(fabrica) == (3, 0, 1)


def test_token_de_uso_unico_e_o_arquivo_nao_duplica():
    c, fabrica, *_ = _montar()
    token = _previa(c, _ofx("98765-4", BASE)).json()["token"]
    assert _confirmar(c, token).status_code == 200
    r = _confirmar(c, token)
    assert r.status_code == 404 and "Envie o arquivo de novo" in r.json()["erro"]
    r2 = _previa(c, _ofx("98765-4", BASE))  # mesmo arquivo de novo: avisa e não duplica
    assert r2.status_code == 422 and "já foi importado" in r2.json()["erro"]
    assert _contagens(fabrica) == (3, 0, 1)


def test_previa_conta_as_novas_e_as_que_ja_existem():
    c, fabrica, *_ = _montar()
    _confirmar(c, _previa(c, _ofx("98765-4", BASE)).json()["token"])
    maior = BASE + [("20261211", "-9.90", "PIX QRS PADARIA 11 12")]
    resumo = _previa(c, _ofx("98765-4", maior)).json()["resumo"]
    assert (resumo["lidas"], resumo["novas"], resumo["duplicadas"]) == (4, 1, 3)


def test_fatura_do_cartao_confere_subtotal_na_previa():
    c, fabrica, *_ = _montar()
    fatura = fatura_exemplo([(SETEMBRO_01, "Mercado Bom Preco", 23.99), (SETEMBRO_01, "Padaria", 8.01)], subtotal=32.0)
    dados = _previa(c, fatura).json()
    resumo = dados["resumo"]
    assert (resumo["tipo"], resumo["tipo_conta"], resumo["conta"], resumo["lidas"], resumo["total_saidas_centavos"]) == ("extrato", "cartao", "cartao_itau", 2, 3200)
    ruim = _previa(c, fatura_exemplo([(SETEMBRO_01, "Loja", 10.0)], subtotal=99.0))
    assert ruim.status_code == 422 and "Subtotal" in ruim.json()["erro"]
    assert _contagens(fabrica) == (0, 0, 0)
    assert _confirmar(c, dados["token"]).json()["conta"] == "cartao_itau"
    with fabrica() as s:
        assert [(x.rotulo, x.tipo) for x in s.scalars(select(Conta))] == [("cartao_itau", "cartao")]


def test_conta_fora_do_env_e_arquivo_invalido_sao_recusados_sem_gravar():
    c, fabrica, *_ = _montar()
    r = _previa(c, _ofx("00000-0", BASE))
    assert r.status_code == 422 and "ANON__CONTA_" in r.json()["erro"]
    r2 = _previa(c, b"<OFX>\n<STMTTRN>\n<DTPOSTED>2026\n</STMTTRN>\n</OFX>")
    assert r2.status_code == 422
    r3 = _previa(c, fatura_exemplo([(SETEMBRO_01, "x", 1.0)], final="0000"))
    assert r3.status_code == 422 and "ANON__CARTAO_" in r3.json()["erro"]
    assert _contagens(fabrica) == (0, 0, 0)


def test_tipo_nao_reconhecido_vazio_e_grande_demais():
    c, *_ = _montar()
    r = _previa(c, b"\x00\x01\x02")
    assert r.status_code == 422 and "Não reconheci" in r.json()["erro"]
    assert _previa(c, b"").status_code == 422
    grande = _previa(c, b"a" * (modulo_upload.LIMITE_BYTES + 1))
    assert grande.status_code == 413 and "20 MiB" in grande.json()["erro"]
    assert _previa(c, b"a" * 100, **{"Content-Length": str(modulo_upload.LIMITE_BYTES + 5)}).status_code in (413, 400, 422)


def test_confirmar_exige_confirmado_true_e_campos_certos():
    c, fabrica, *_ = _montar()
    token = _previa(c, _ofx("98765-4", BASE)).json()["token"]
    for corpo in ({"token": token}, {"token": token, "confirmado": False}, {"token": token, "confirmado": True, "x": 1}, {"token": "curto", "confirmado": True}):
        assert c.post("/api/upload/confirmar", json=corpo).status_code == 422
    assert _contagens(fabrica) == (0, 0, 0)
    assert _confirmar(c, token).status_code == 200  # o token continua valendo (nada o gastou)


def test_cancelar_descarta_a_previa():
    c, fabrica, *_ = _montar()
    token = _previa(c, _ofx("98765-4", BASE)).json()["token"]
    assert c.post("/api/upload/cancelar", json={"token": token, "confirmado": True}).json() == {"ok": True}
    assert _confirmar(c, token).status_code == 404
    assert _contagens(fabrica) == (0, 0, 0)
    assert c.post("/api/upload/cancelar", json={"token": "x" * 20, "confirmado": True}).status_code == 200  # não levanta


def test_previa_vence_em_dez_minutos():
    r = Relogio()
    c, *_ = _montar(relogio=r)
    token = _previa(c, _ofx("98765-4", BASE)).json()["token"]
    r.t += 600
    assert _confirmar(c, token).status_code == 404


def test_no_maximo_tres_previas_esperando():
    c, *_ = _montar()
    for i in range(3):
        assert _previa(c, _ofx("98765-4", [(f"2026120{i + 1}", "-1.00", f"PIX QRS LOJA {i}")])).status_code == 200
    r = _previa(c, _ofx("98765-4", [("20261209", "-1.00", "PIX QRS LOJA 9")]))
    assert r.status_code == 429 and "esperando confirmação" in r.json()["erro"]


def test_sem_anonimizador_nada_e_lido():
    c, fabrica, *_ = _montar(anonimizador=None)
    r = _previa(c, _ofx("98765-4", BASE))
    assert r.status_code == 503 and "ANON__" in r.json()["erro"]


def test_o_servidor_guarda_so_o_anonimizado_e_o_hash_nunca_o_original():
    c, fabrica, *_ = _montar()
    original = _ofx("98765-4", [("20261207", "-4.00", f"PIX TRANSF {CPF} 07 12")])
    token = _previa(c, original).json()["token"]
    _confirmar(c, token)
    with fabrica() as s:
        guardados = " ".join(x.descricao for x in s.scalars(select(Transacao)))
        sha = s.scalar(select(ArquivoImportado.sha256))
    assert CPF not in guardados and "[CPF EDUARDO]" in guardados
    assert sha == hashlib.sha256(original).hexdigest()


def test_nada_do_arquivo_aparece_nas_respostas_de_erro():
    c, *_ = _montar()
    segredo = b"<OFX>\n<ACCTID>98765-4\n<STMTTRN>\n<DTPOSTED>SEGREDO-DO-ARQUIVO\n<TRNAMT>1\n</STMTTRN>\n</OFX>"
    r = _previa(c, segredo)
    assert r.status_code == 422 and "SEGREDO" not in r.text and "98765" not in r.text


# ---------- contratos ----------


def _cab_contrato(apelido="plano_teste", tipo="plano de saúde"):
    return {"X-Grammateus-Apelido": quote(apelido), "X-Grammateus-Tipo": quote(tipo)}


def test_contrato_previa_mostra_paginas_trechos_e_aviso_da_ia_sem_chamar_a_api():
    c, fabrica, llm, embedder = _montar()
    pdf = pdf_com_paginas(3, "Cláusula 1 - texto do contrato falso com bastante conteudo para passar de cinquenta caracteres")
    r = _previa(c, pdf, **_cab_contrato())
    assert r.status_code == 200
    resumo = r.json()["resumo"]
    assert resumo["tipo"] == "contrato" and resumo["apelido"] == "plano_teste" and resumo["tipo_contrato"] == "plano de saúde"
    assert resumo["paginas"] == 3 and resumo["trechos"] >= 1 and resumo["vai_para_a_ia"] is True and resumo["embeddings"] is True
    assert llm.recebidas == []  # a IA só é chamada depois do Confirmar
    assert embedder.recebidos == []  # a API só é chamada depois do Confirmar
    assert _contagens(fabrica) == (0, 0, 0)


def test_contrato_texto_confirmar_grava_ficha_nao_revisada_e_chama_a_ia_com_texto_anonimizado():
    c, fabrica, llm, embedder = _montar()
    token = _previa(c, TEXTO.encode(), **_cab_contrato()).json()["token"]
    ok = _confirmar(c, token)
    assert ok.status_code == 200
    dados = ok.json()
    assert (dados["tipo"], dados["apelido"], dados["com_embeddings"], dados["ficha_revisada"]) == ("contrato", "plano_teste", True, False)
    with fabrica() as s:
        contrato = s.scalar(select(Contrato))
        assert contrato.ficha_revisada is False and contrato.apelido == "plano_teste" and s.query(Trecho).count() == dados["trechos"]
        guardado = " ".join(t.texto for t in s.scalars(select(Trecho)))
    assert CPF not in guardado and "[CPF EDUARDO]" in guardado
    enviado = " ".join(m["content"] for m in llm.recebidas[0])
    assert CPF not in enviado and "[CPF EDUARDO]" in enviado
    assert all(CPF not in t for lote in embedder.recebidos for t in lote)


def test_contrato_apelido_e_tipo_vem_de_cabecalhos_validados():
    c, fabrica, *_ = _montar()
    for apelido, tipo in [("", "x"), ("Maiúsculo", "x"), ("a", "x"), ("ok_apelido", ""), ("ok_apelido", "t" * 41)]:
        r = _previa(c, TEXTO.encode(), **_cab_contrato(apelido, tipo))
        assert r.status_code == 422, (apelido, tipo)
    assert _previa(c, TEXTO.encode()).status_code == 422  # sem cabeçalhos
    assert _contagens(fabrica) == (0, 0, 0)


def test_contrato_sem_ia_configurada_e_recusado_na_previa():
    c, *_ = _montar(llm=None)
    r = _previa(c, TEXTO.encode(), **_cab_contrato())
    assert r.status_code == 503 and "chave da API" in r.json()["erro"]


def test_contrato_ja_importado_ou_apelido_repetido():
    c, *_ = _montar(llm=LLMFalso([resposta_ficha(), resposta_ficha()]))
    _confirmar(c, _previa(c, TEXTO.encode(), **_cab_contrato()).json()["token"])
    r = _previa(c, TEXTO.encode(), **_cab_contrato("outro_apelido"))
    assert r.status_code == 422 and "já foi importado" in r.json()["erro"]
    r2 = _previa(c, (TEXTO + "\nCláusula 9 - extra").encode(), **_cab_contrato())
    assert r2.status_code == 422


def test_ia_que_falha_no_confirmar_nao_grava_nada_e_a_previa_se_consome():
    from grammateus.nucleo.llm import LLMIndisponivel

    class LLMCaido:
        recebidas: list = []

        def conversar(self, *_):
            raise LLMIndisponivel("A API da IA não respondeu.")

    c, fabrica, *_ = _montar(llm=LLMCaido())
    token = _previa(c, TEXTO.encode(), **_cab_contrato()).json()["token"]
    r = _confirmar(c, token)
    assert r.status_code == 502 and "CPF" not in r.text
    assert _contagens(fabrica) == (0, 0, 0)
    assert _confirmar(c, token).status_code == 404


def test_contrato_pdf_sem_texto_e_recusado():
    c, *_ = _montar()
    r = _previa(c, pdf_simples(["oi"]), **_cab_contrato())
    assert r.status_code == 422 and "texto" in r.json()["erro"].lower()


# ---------- acesso e origem ----------


def test_com_login_exigido_o_upload_fica_fechado():
    motor = criar_motor()
    criar_tabelas(motor)
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"))
    app = criar_app(config, criar_fabrica_sessao(motor), hosts_extras=["testserver"], exigir_acesso=True)
    c = TestClient(app)
    assert c.post("/api/upload/previa", content=b"x", headers=OCTET).status_code == 401
    assert c.post("/api/upload/confirmar", json={"token": "x" * 20, "confirmado": True}).status_code == 401


def test_previa_so_aceita_octet_stream_e_mesma_origem():
    c, *_ = _montar()
    ofx = _ofx("98765-4", BASE)
    assert c.post("/api/upload/previa", content=ofx, headers={"Content-Type": "text/plain"}).status_code == 403
    assert c.post("/api/upload/previa", content=ofx, headers={"Content-Type": "multipart/form-data; boundary=x"}).status_code == 403
    assert c.post("/api/upload/previa", content=ofx, headers={"Content-Type": ""}).status_code == 403
    assert _previa(c, ofx, Origin="https://evil.example").status_code == 403
    assert _previa(c, ofx, **{"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert _previa(c, ofx, Origin="http://testserver", **{"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_octet_stream_nao_vale_em_outras_rotas_que_gravam():
    c, *_ = _montar()
    assert c.post("/api/tarefas", content=b'{"texto":"x","confirmado":true}', headers=OCTET).status_code == 403
    assert c.post("/api/upload/confirmar", content=b"{}", headers=OCTET).status_code == 403


def test_limites_exatos_do_cabecalho_ofx_e_do_tamanho():
    assert detectar_tipo(b"a" * 4091 + b"<OFX>") == "extrato_ofx"  # termina no byte 4096
    assert detectar_tipo(b"a" * 4092 + b"<OFX>") == "contrato_texto"  # termina no byte 4097
    c, *_ = _montar()
    exato = _previa(c, b"a" * modulo_upload.LIMITE_BYTES)  # exatamente no teto: passa da checagem de tamanho
    assert exato.status_code == 422 and "20 MiB" not in exato.json()["erro"]
    cabecalho = _previa(c, b"a" * 10, **{"Content-Length": str(modulo_upload.LIMITE_BYTES)})
    assert "20 MiB" not in cabecalho.text
    assert _previa(c, b"").json()["erro"] == "Nenhum arquivo foi enviado."
