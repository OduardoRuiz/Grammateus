"""Testes do anonimizador. Todos os dados aqui são FALSOS."""

import unicodedata

import pytest

from grammateus.nucleo.anonimizador import (
    Anonimizador,
    SemValoresRegistrados,
    ValorInvalido,
    VazamentoDetectado,
)

CPF = "111.444.777-35"
NOME = "Beltrano Álvares de Tal"
TELEFONE = "(11) 91234-5678"
ENDERECO = "Rua das Flores, 123"

VALORES = {
    "cpf_titular": CPF,
    "nome_titular": f"{NOME}|Beltrano de Tal",
    "telefone_celular": TELEFONE,
    "endereco_casa": f"{ENDERECO}|R. das Flores 123",
}


@pytest.fixture
def anon() -> Anonimizador:
    return Anonimizador(VALORES)


# ---------- variações de formato ----------


@pytest.mark.parametrize(
    "texto",
    [
        "CPF 111.444.777-35 do titular",
        "CPF 11144477735 do titular",
        "CPF 111 444 777 35 do titular",
        "CPF 111.444.\n777-35 do titular",
        "CPF 111 444 777 35 do titular",
        "CPF １１１.４４４.７７７-３５ do titular",
    ],
)
def test_cpf_em_varios_formatos(anon, texto):
    resultado = anon.anonimizar(texto)
    assert resultado == "CPF [CPF TITULAR] do titular"


@pytest.mark.parametrize(
    "texto",
    [
        "Beltrano Álvares de Tal",
        "BELTRANO ALVARES DE TAL",
        "beltrano  alvares\nde   tal",
        unicodedata.normalize("NFD", "Beltrano Álvares de Tal"),
        "Beltrano-\nAlvares de Tal",
    ],
)
def test_nome_em_varios_formatos(anon, texto):
    assert anon.anonimizar(f"Cliente: {texto}.") == "Cliente: [NOME TITULAR]."


def test_nome_com_acento_decomposto_nao_deixa_acento_solto(anon):
    texto = unicodedata.normalize("NFD", "Beltrano Álvares de Tal") + " pagou"
    assert anon.anonimizar(texto) == "[NOME TITULAR] pagou"


@pytest.mark.parametrize(
    "texto",
    [
        "(11) 91234-5678",
        "11 91234-5678",
        "11912345678",
        "+55 11 91234-5678",
        "5511912345678",
        "91234-5678",
    ],
)
def test_telefone_em_varios_formatos(anon, texto):
    resultado = anon.anonimizar(f"Tel {texto} ok")
    # um "(" ou "+" colado no começo pode sobrar: não é dado pessoal
    assert resultado.replace("(", "").replace("+", "") == "Tel [TELEFONE CELULAR] ok"


@pytest.mark.parametrize(
    "texto",
    ["Rua das Flores, 123", "RUA DAS FLORES 123", "R. das Flores 123", "rua  das flores,123"],
)
def test_endereco_em_varios_formatos(anon, texto):
    assert anon.anonimizar(f"Mora na {texto}, centro") == "Mora na [ENDERECO CASA], centro"


def test_troca_todas_as_ocorrencias():
    anon = Anonimizador({"cpf_titular": CPF})
    texto = f"{CPF} e de novo {CPF}"
    assert anon.anonimizar(texto) == "[CPF TITULAR] e de novo [CPF TITULAR]"


def test_valor_mais_longo_vence_o_mais_curto():
    anon = Anonimizador({"nome_completo": "Fulano de Tal Souza", "nome_curto": "Fulano de Tal"})
    assert anon.anonimizar("Fulano de Tal Souza") == "[NOME COMPLETO]"
    assert anon.anonimizar("Fulano de Tal") == "[NOME CURTO]"


def test_nome_terminado_em_letra_acentuada_decomposta():
    anon = Anonimizador({"nome_titular": "Fulano Sá"})
    texto = unicodedata.normalize("NFD", "Fulano Sá") + " pagou"
    assert anon.anonimizar(texto) == "[NOME TITULAR] pagou"


def test_telefone_registrado_com_codigo_do_pais_acha_as_formas_sem_ele():
    anon = Anonimizador({"telefone_celular": "+55 11 91234-5678"})
    assert anon.anonimizar("a 11912345678 b") == "a [TELEFONE CELULAR] b"
    assert anon.anonimizar("a (11) 91234-5678 b").replace("(", "") == "a [TELEFONE CELULAR] b"
    assert anon.anonimizar("a 91234-5678 b") == "a [TELEFONE CELULAR] b"


def test_rotulo_em_maiusculas_tambem_valida_o_tipo():
    with pytest.raises(ValorInvalido):
        Anonimizador({"CPF_TITULAR": "12345678"})


def test_dois_valores_colados_por_letra_que_vira_duas():
    """'ß' vira 'ss': o fim de um valor e o começo do outro caem na mesma letra."""
    anon = Anonimizador({"nome_a": "abcs", "nome_b": "sdef"})
    assert anon.anonimizar("abcßdef") == "[NOME A][NOME B]"


# ---------- CPF mascarado ----------


@pytest.mark.parametrize(
    "texto", ["***.444.777-**", "•••.444.777-••", "XXX.444.777-XX", "***444777**", "*** 444 777 **"]
)
def test_cpf_mascarado_vira_o_marcador(anon, texto):
    assert anon.anonimizar(f"Doc {texto} fim") == "Doc [CPF TITULAR] fim"


def test_cpf_mascarado_de_outra_pessoa_nao_e_trocado(anon):
    texto = "Doc ***.123.456-** fim"
    assert anon.anonimizar(texto) == texto


def test_verificar_acusa_cpf_mascarado(anon):
    with pytest.raises(VazamentoDetectado):
        anon.verificar_sem_vazamento("x ***.444.777-** x")


# ---------- nome combinado: "nomes+sobrenomes" ----------

NOME_COMBINADO = "Beltrano Álvaro+de Tal Souza"


@pytest.fixture
def anon_nome() -> Anonimizador:
    return Anonimizador({"nome_titular": NOME_COMBINADO})


@pytest.mark.parametrize(
    "texto",
    [
        "Beltrano Tal",
        "Álvaro Souza",
        "BELTRANO ALVARO DE TAL SOUZA",
        "Beltrano de Tal",
        "Tal Beltrano",
        "TAL SOUZA ALVARO",
        "alvaro   de tal souza",
    ],
)
def test_nome_combinado_acha_as_combinacoes(anon_nome, texto):
    assert anon_nome.anonimizar(f"PIX {texto} ok") == "PIX [NOME TITULAR] ok"


@pytest.mark.parametrize(
    "texto",
    ["Beltrano", "Álvaro", "Tal", "Souza", "Beltrano Álvaro", "Tal Souza", "Beltrano Silva",
     "Maria Tal Pereira"],
)  # fmt: skip
def test_nome_combinado_nao_pega_so_nome_nem_so_sobrenome(anon_nome, texto):
    """Só nome ou só sobrenome pega terceiros (que o dono quer manter)."""
    assert anon_nome.anonimizar(f"PIX {texto} ok") == f"PIX {texto} ok"


def test_nome_combinado_aceita_variacao_extra_com_barra():
    anon = Anonimizador({"nome_titular": f"{NOME_COMBINADO}|Fulaninho Tal"})
    assert anon.anonimizar("Fulaninho Tal") == "[NOME TITULAR]"
    assert anon.anonimizar("Beltrano Tal") == "[NOME TITULAR]"


@pytest.mark.parametrize(
    "valor",
    [
        "Beltrano+Tal+Souza",  # dois "+"
        "Beltrano+",  # sem sobrenome
        "+Tal Souza",  # sem nome
        "Beltrano de+Tal",  # conectivo solto
        "A+Wu",  # curto demais
        "Aaaa Bbbb Cccc Dddd Eeee Ffff+Gggg Hhhh Iiii Jjjj Kkkk Llll",  # combinações demais
        "A B C D F G H I J+Tal",  # nomes demais (9)
    ],
)
def test_nome_combinado_invalido_recusa(valor):
    with pytest.raises(ValorInvalido):
        Anonimizador({"nome_titular": valor})


# ---------- endereço: gera as variações sozinho ----------


@pytest.fixture
def anon_endereco() -> Anonimizador:
    return Anonimizador({"endereco_casa": "Alameda dos Ipês 210"})


@pytest.mark.parametrize(
    "texto",
    [
        "Alameda dos Ipês, 210",
        "AL. DOS IPES Nº 210",
        "Av. dos Ipês n 210",
        "Rua dos Ipês, 210",
        "Travessa dos Ipes numero 210",
        "dos ipes 210",
    ],
)
def test_endereco_gera_as_variacoes(anon_endereco, texto):
    assert anon_endereco.anonimizar(f"Mora na {texto}, centro") == "Mora na [ENDERECO CASA], centro"


def test_endereco_ignora_o_complemento(anon_endereco):
    assert anon_endereco.anonimizar("Rua dos Ipês, 210 - apto 4") == "[ENDERECO CASA] - apto 4"


def test_endereco_com_numero_no_nome_da_rua():
    anon = Anonimizador({"endereco_casa": "Rua 7 de Setembro, 100"})
    assert anon.anonimizar("R. 7 de Setembro 100") == "[ENDERECO CASA]"


def test_endereco_registrado_com_n_antes_do_numero():
    anon = Anonimizador({"endereco_casa": "Rua dos Ipês nº 210"})
    assert anon.anonimizar("Rua dos Ipês 210") == "[ENDERECO CASA]"
    assert anon.anonimizar("Rua dos Ipês, nº 210") == "[ENDERECO CASA]"


def test_endereco_sem_numero():
    anon = Anonimizador({"endereco_casa": "Praça Sem Nome"})
    assert anon.anonimizar("Praça Sem Nome") == "[ENDERECO CASA]"
    # sem número não se inventa "nº": a letra solta depois fica no texto
    assert anon.anonimizar("Praça Sem Nome N") == "[ENDERECO CASA] N"


def test_endereco_com_outro_numero_ou_so_a_rua_nao_e_trocado(anon_endereco):
    """Só rua+número é registrado. Para trocar só a rua, registre-a com '|'."""
    assert anon_endereco.anonimizar("Rua dos Ipês, 211") == "Rua dos Ipês, 211"
    assert anon_endereco.anonimizar("Rua dos Ipês") == "Rua dos Ipês"


@pytest.mark.parametrize("valor", ["Rua 210", "Rua", "210", "..."])
def test_endereco_invalido_recusa(valor):
    with pytest.raises(ValorInvalido):
        Anonimizador({"endereco_casa": valor})


# ---------- nome abreviado, como em faturas: 'Fulano E R Silva' ----------


@pytest.fixture
def anon_abreviado() -> Anonimizador:
    return Anonimizador({"nome_dono": "Beltrano Álvaro+de Tal Souza"})


@pytest.mark.parametrize(
    "texto",
    [
        "Beltrano A T Souza",  # iniciais do meio, sobrenome do fim inteiro
        "Beltrano A Souza",
        "Beltrano T Souza",
        "Beltrano Á. T. Souza",  # pontos e acento na inicial
        "BELTRANO A DE T SOUZA",  # 'de' junto do sobrenome
        "T Souza Beltrano A",  # ordem invertida (sobrenome primeiro)
        "Beltrano Álvaro T Souza",  # um nome inteiro e as outras iniciais
        "Beltrano Álvaro de Tal Souza",  # nome completo continua valendo
    ],
)
def test_nome_abreviado_e_trocado(anon_abreviado, texto):
    assert anon_abreviado.anonimizar(f"Titular: {texto}.") == "Titular: [NOME DONO]."


@pytest.mark.parametrize(
    "texto",
    [
        "B A T Souza",  # todos os nomes abreviados: não vale
        "Beltrano A T S",  # todos os sobrenomes abreviados: não vale
    ],
)
def test_nome_todo_abreviado_nao_e_trocado(anon_abreviado, texto):
    assert anon_abreviado.anonimizar(texto) == texto


def test_nome_abreviado_e_vazamento_se_nao_trocado(anon_abreviado):
    with pytest.raises(VazamentoDetectado):
        anon_abreviado.verificar_sem_vazamento("fatura de Beltrano A T Souza")


def test_sobrenomes_em_ordem_trocada_nao_sao_trocados(anon_abreviado):
    assert anon_abreviado.anonimizar("Souza T Beltrano A") == "Souza T Beltrano A"


def test_nome_abreviado_nao_pega_terceiros(anon_abreviado):
    for texto in ("Beltrano B T Souza", "Fulano A T Souza", "Beltrano A T Silva"):
        assert anon_abreviado.anonimizar(texto) == texto


def test_muitos_nomes_com_iniciais_estouram_o_limite_em_vez_de_enfraquecer():
    with pytest.raises(ValorInvalido, match="combinações demais"):
        Anonimizador({"nome_dono": "Aaaa Bbbb Cccc Dddd+Eeee Ffff Gggg Hhhh"})


# ---------- conta, agência e cartão: números curtos, só isolados ----------


@pytest.fixture
def anon_conta() -> Anonimizador:
    return Anonimizador({"conta_itau": "98765-4", "cartao_principal": "5678"})


@pytest.mark.parametrize("texto", ["98765-4", "987654", "98765", "0098765-4", "00987654", "00 98765-4"])
def test_conta_em_varios_formatos(anon_conta, texto):
    assert anon_conta.anonimizar(f"TED para conta {texto} ok") == "TED para conta [CONTA ITAU] ok"


def test_final_do_cartao_isolado_e_trocado(anon_conta):
    assert anon_conta.anonimizar("Cartão final 5678 pago") == "Cartão final [CARTAO PRINCIPAL] pago"


@pytest.mark.parametrize(
    "texto",
    ["R$ 1.987.654,00", "protocolo 1234567890", "valor 15.678,90", "fatura 56789", "cod 10987654"],
)
def test_numero_curto_colado_em_outros_digitos_nao_e_trocado(anon_conta, texto):
    assert anon_conta.anonimizar(texto) == texto


def test_registrado_com_zeros_acha_no_texto_sem_zeros():
    anon = Anonimizador({"conta_itau": "0098765-4"})
    assert anon.anonimizar("conta 98765-4") == "conta [CONTA ITAU]"
    assert anon.anonimizar("conta 98765") == "conta [CONTA ITAU]"  # sem zeros e sem dígito
    assert anon.anonimizar("conta 987654") == "conta [CONTA ITAU]"


def test_variacao_curta_demais_nao_vira_chave():
    anon = Anonimizador({"conta_itau": "00123-4"})  # sem zeros e sem dígito sobraria "123"
    assert anon.anonimizar("ref 123 ok") == "ref 123 ok"
    assert anon.anonimizar("conta 1234") == "conta [CONTA ITAU]"


def test_numero_colado_antes_nao_impede_o_isolado_depois(anon_conta):
    texto = "cod 10987654 e conta 98765-4"
    assert anon_conta.anonimizar(texto) == "cod 10987654 e conta [CONTA ITAU]"


def test_verificar_numero_isolado_e_vazamento_mas_colado_nao(anon_conta):
    with pytest.raises(VazamentoDetectado):
        anon_conta.verificar_sem_vazamento("conta 98765-4")
    anon_conta.verificar_sem_vazamento("R$ 1.987.654,00")


@pytest.mark.parametrize("valor", ["abc", "123", "12 34 x", ""])
def test_conta_invalida_recusa(valor):
    with pytest.raises(ValorInvalido):
        Anonimizador({"conta_itau": valor})


def test_identificar_acha_o_rotulo_pelas_variacoes(anon_conta):
    for valor in ("98765-4", "987654", "98765", "0098765-4"):
        assert anon_conta.identificar(valor, "conta") == "conta_itau"
    assert anon_conta.identificar("5678", "cartao") == "cartao_principal"


def test_identificar_devolve_none_quando_nao_registrado_ou_invalido(anon_conta):
    assert anon_conta.identificar("11111-1", "conta") is None
    assert anon_conta.identificar("abc", "conta") is None
    assert anon_conta.identificar("5678", "conta") is None  # tipo errado


def test_identificar_ambiguo_devolve_none():
    anon = Anonimizador({"conta_a": "12345-6", "conta_b": "12345-7"})
    assert anon.identificar("123456", "conta") == "conta_a"
    assert anon.identificar("12345", "conta") is None


# ---------- o que NÃO deve ser trocado ----------


def test_terceiros_nao_sao_anonimizados(anon):
    texto = "PIX ENVIADO MARIA FICTICIA SOUZA - MERCADO EXEMPLO LTDA 45,90"
    assert anon.anonimizar(texto) == texto


def test_texto_vazio_passa(anon):
    assert anon.anonimizar("") == ""


def test_anonimizar_duas_vezes_da_o_mesmo_resultado(anon):
    uma_vez = anon.anonimizar(f"{NOME} CPF {CPF}")
    assert anon.anonimizar(uma_vez) == uma_vez


# ---------- falha fechada ----------


def test_sem_valores_recusa():
    with pytest.raises(SemValoresRegistrados):
        Anonimizador({})


def test_valor_vazio_recusa():
    with pytest.raises(ValorInvalido):
        Anonimizador({"cpf_titular": CPF, "nome_titular": " | "})


@pytest.mark.parametrize(
    "valores",
    [
        {"cpf_titular": "123"},
        {"cpf_titular": "111.444.777-3A"},
        {"telefone_celular": "1234"},
        {"nome_titular": "Ana"},
    ],
)
def test_valor_invalido_recusa(valores):
    with pytest.raises(ValorInvalido):
        Anonimizador(valores)


def test_rotulo_que_contem_valor_registrado_recusa():
    with pytest.raises(ValorInvalido):
        Anonimizador({"nome_fulano": "Fulano de Tal", "endereco_casa": "Rua Fulano 10|Fulano"})


def test_verificar_acusa_cada_tipo_de_vazamento(anon):
    vazamentos = [
        f"x {CPF} x",
        "x 11144477735 x",
        "x 111 444 777 35 x",
        "x BELTRANO ALVARES DE TAL x",
        "x Beltrano-\nde Tal x",
        "x 5511912345678 x",
        "x rua das flores 123 x",
    ]
    for texto in vazamentos:
        with pytest.raises(VazamentoDetectado):
            anon.verificar_sem_vazamento(texto)


def test_verificar_aceita_texto_limpo_e_marcadores(anon):
    anon.verificar_sem_vazamento("Gasto no MERCADO EXEMPLO de [CPF TITULAR] e [NOME TITULAR]")


def test_marcador_nao_junta_pedacos_de_valor(anon):
    anon.verificar_sem_vazamento("Beltrano[CPF TITULAR]de Tal")


def test_se_a_troca_falhar_a_checagem_aborta(anon, monkeypatch):
    """O valor real não pode sobrar: se a troca não funcionar, nada é devolvido."""
    monkeypatch.setattr(Anonimizador, "_substituir", lambda self, texto: texto)
    with pytest.raises(VazamentoDetectado):
        anon.anonimizar(f"CPF {CPF}")


def test_mensagens_de_erro_nao_trazem_valor_nem_texto(anon):
    texto = f"Contrato de {NOME}, CPF {CPF}, tel {TELEFONE}, {ENDERECO}"
    erros = []
    with pytest.raises(VazamentoDetectado) as achado:
        anon.verificar_sem_vazamento(texto)
    erros.append(achado.value)
    for valores in ({"cpf_titular": "123"}, {"nome_titular": "Ana"}):
        with pytest.raises(ValorInvalido) as invalido:
            Anonimizador(valores)
        erros.append(invalido.value)
    proibidos = ["11144477735", "111.444", "Beltrano", "Alvares", "91234", "Flores", "Contrato"]
    for erro in erros:
        mensagem = f"{erro} {erro!r}"
        for trecho in proibidos:
            assert trecho.lower() not in mensagem.lower()


# ---------- bordas e limites (reforço dos testes de mutação) ----------


def _um(rotulo: str, valor: str) -> Anonimizador:
    return Anonimizador({rotulo: valor})


@pytest.mark.parametrize(
    ("rotulo", "valor", "texto"),
    [
        ("cpf_x", "111.444.777-35", "11144477735 e mais"),  # valor logo na posição 0
        ("conta_itau", "98765", "98765 e mais"),
        ("nome_x", "Zelador Bento", "Zelador Bento e mais"),
    ],
)
def test_verificacao_pega_vazamento_na_primeira_posicao(rotulo, valor, texto):
    with pytest.raises(VazamentoDetectado):
        _um(rotulo, valor).verificar_sem_vazamento(texto)


def test_conta_no_comeco_do_texto_e_texto_terminando_em_zero():
    a = _um("conta_itau", "98765")
    assert a.anonimizar("98765 total 100") == "[CONTA ITAU] total 100"
    assert a.anonimizar("0098765") == "[CONTA ITAU]"
    assert a.anonimizar("098765 x") == "[CONTA ITAU] x"  # o zero à esquerda vai junto


def test_conta_colada_em_outro_digito_nao_e_trocada_nem_no_inicio():
    a = _um("conta_itau", "98765")
    assert a.anonimizar("398765") == "398765"
    assert a.anonimizar("987651") == "987651"
    assert a.anonimizar("x98765y") == "x[CONTA ITAU]y"


def test_conta_com_zeros_a_esquerda_antes_de_outro_digito():
    a = _um("conta_itau", "98765")
    assert a.anonimizar("5000098765") == "5000098765"  # zeros colados num dígito: é outro número


@pytest.mark.parametrize("tamanho", [4, 20])
def test_numero_de_conta_aceita_de_4_a_20_digitos(tamanho):
    assert _um("conta_x", "7" * tamanho).anonimizar("a " + "7" * tamanho) == "a [CONTA X]"


@pytest.mark.parametrize("tamanho", [3, 21])
def test_numero_de_conta_recusa_menos_de_4_ou_mais_de_20(tamanho):
    with pytest.raises(ValorInvalido):
        _um("conta_x", "7" * tamanho)


@pytest.mark.parametrize("tamanho", [10, 11, 12, 13])
def test_telefone_aceita_de_10_a_13_digitos(tamanho):
    valor = ("55" + "11912345678")[:tamanho] if tamanho > 11 else "11912345678"[:tamanho]
    _um("telefone_x", valor)


@pytest.mark.parametrize("tamanho", [9, 14])
def test_telefone_recusa_9_ou_14_digitos(tamanho):
    with pytest.raises(ValorInvalido):
        _um("telefone_x", "5" * tamanho)


def test_telefone_fixo_de_10_digitos_acha_sem_ddd_e_com_55():
    a = _um("telefone_fixo", "(11) 3456-7890")
    assert a.anonimizar("ligue 3456-7890") == "ligue [TELEFONE FIXO]"
    assert a.anonimizar("+55 11 3456-7890") == "+[TELEFONE FIXO]"
    assert a.anonimizar("5511 34567890") == "[TELEFONE FIXO]"


def test_celular_de_11_digitos_acha_sem_ddd():
    a = _um("telefone_cel", "(11) 91234-5678")
    assert a.anonimizar("zap 91234-5678") == "zap [TELEFONE CEL]"
    assert a.anonimizar("zap 1234-5678") == "zap 1234-5678"  # só 8 dígitos não basta num celular


def test_telefone_com_55_na_frente_acha_o_numero_local():
    fixo = _um("telefone_fixo", "55 11 3456-7890")  # 12 dígitos
    assert fixo.anonimizar("ligue 3456-7890") == "ligue [TELEFONE FIXO]"
    assert fixo.anonimizar("ligue 11 3456-7890") == "ligue [TELEFONE FIXO]"
    cel = _um("telefone_cel", "55 11 91234-5678")  # 13 dígitos
    assert cel.anonimizar("zap 91234-5678") == "zap [TELEFONE CEL]"
    assert cel.anonimizar("zap 11 91234-5678") == "zap [TELEFONE CEL]"


def test_nomes_com_exatamente_8_palavras_passam_e_9_nao():
    from grammateus.nucleo.anonimizador import _formas_das_palavras

    assert len(_formas_das_palavras("a b c d f g h i", "x")) == 8
    with pytest.raises(ValorInvalido, match="nomes demais"):
        _formas_das_palavras("a b c d f g h i j", "x")


def test_nome_curto_de_4_letras_passa_e_de_3_nao():
    assert _um("nome_x", "Al+Bo").anonimizar("oi Al Bo") == "oi [NOME X]"  # chave com 4 letras
    with pytest.raises(ValorInvalido):
        _um("nome_x", "Al+B")


def test_nome_alem_do_completo_acha_cada_nome_com_o_sobrenome():
    a = _um("nome_x", "Ana Maria+Souza")
    assert a.anonimizar("Ana Souza") == "[NOME X]"
    assert a.anonimizar("Maria Souza") == "[NOME X]"
    assert a.anonimizar("Ana Maria Souza") == "[NOME X]"
    assert a.anonimizar("Ana sozinha") == "Ana sozinha"  # só o nome não basta


def test_valor_de_4_caracteres_de_texto_livre_passa_e_de_3_nao():
    assert _um("apelido_x", "ABCD").anonimizar("oi abcd") == "oi [APELIDO X]"
    with pytest.raises(ValorInvalido):
        _um("apelido_x", "ABC")


def test_rotulo_com_mais_de_um_underscore_usa_so_o_primeiro_como_tipo():
    a = _um("cpf_eduardo_silva", "111.444.777-35")
    assert a.anonimizar("cpf ***.444.777-** ok") == "cpf [CPF EDUARDO SILVA] ok"  # a máscara só existe para tipo cpf
    assert a.identificar("111.444.777-35", "cpf") == "cpf_eduardo_silva"


def test_endereco_so_com_logradouro_longo_e_aceito():
    assert _um("endereco_x", "Alameda").anonimizar("moro na alameda") == "moro na [ENDERECO X]"


def test_endereco_com_numero_no_comeco_do_nome_da_rua():
    a = _um("endereco_x", "Rua 7 de Setembro 100")
    assert a.anonimizar("Rua 7 de Setembro, nº 100") == "[ENDERECO X]"
    assert a.anonimizar("R. 7 de Setembro 100") == "[ENDERECO X]"


def test_endereco_com_numero_depois_do_nome_aceita_n_e_numero():
    a = _um("endereco_x", "Rua Azul 10")
    assert a.anonimizar("Rua Azul nº 10") == "[ENDERECO X]"
    assert a.anonimizar("R. Azul, n 10") == "[ENDERECO X]"
    assert a.anonimizar("Av Azul numero 10") == "[ENDERECO X]"


def test_endereco_que_ja_traz_o_n_antes_do_numero():
    a = _um("endereco_x", "Rua Azul n 10")
    assert a.anonimizar("Rua Azul, 10") == "[ENDERECO X]"
    assert a.anonimizar("Rua Azul nº 10") == "[ENDERECO X]"


def test_endereco_com_rua_de_uma_letra_n():
    assert _um("endereco_x", "Rua N 100").anonimizar("moro na Rua N 100") == "moro na [ENDERECO X]"
