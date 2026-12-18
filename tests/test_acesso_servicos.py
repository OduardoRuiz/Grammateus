"""Testes do login (senha + TOTP). Tudo FALSO: senhas e segredos inventados."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from grammateus.modulos.acesso.modelos import AcessoSessao, AcessoUsuario
from grammateus.modulos.acesso.servicos import login, senha_e_totp
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas

SENHA = "senha-falsa-de-teste-1"
SEGREDO_RFC = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # "12345678901234567890" em base32 (RFC 6238)
AGORA = datetime(2026, 12, 18, 10, 0, 0)
EPOCH = 1_800_000_000.0


@pytest.fixture()
def sessao():
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as s:
        yield s


def _codigo(epoch: float, segredo: str = SEGREDO_RFC) -> str:
    return senha_e_totp.codigo_totp(segredo, int(epoch // 30))


def _configurar(sessao, epoch=EPOCH):
    login.configurar(sessao, SENHA, SEGREDO_RFC, _codigo(epoch), AGORA, epoch)
    sessao.commit()


# ---------- TOTP (vetores oficiais da RFC 6238, SHA-1, 6 últimos dígitos) ----------


@pytest.mark.parametrize(
    ("segundos", "esperado"),
    [(59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"), (2000000000, "279037"), (20000000000, "353130")],
)
def test_totp_bate_com_os_vetores_da_rfc(segundos, esperado):
    assert senha_e_totp.codigo_totp(SEGREDO_RFC, segundos // 30) == esperado


def test_segredo_gerado_tem_32_letras_base32_e_nao_repete():
    a, b = senha_e_totp.gerar_segredo_totp(), senha_e_totp.gerar_segredo_totp()
    assert len(a) == 32 and a != b and set(a) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567")


def test_totp_aceita_passo_atual_anterior_e_seguinte_mas_nao_mais_longe():
    atual = int(EPOCH // 30)
    for desvio, vale in [(-2, False), (-1, True), (0, True), (1, True), (2, False)]:
        codigo = senha_e_totp.codigo_totp(SEGREDO_RFC, atual + desvio)
        assert (senha_e_totp.verificar_totp(SEGREDO_RFC, codigo, EPOCH, 0) is not None) is vale


def test_totp_nao_aceita_passo_ja_usado_nem_mais_antigo():
    atual = int(EPOCH // 30)
    codigo = senha_e_totp.codigo_totp(SEGREDO_RFC, atual)
    assert senha_e_totp.verificar_totp(SEGREDO_RFC, codigo, EPOCH, atual) is None
    assert senha_e_totp.verificar_totp(SEGREDO_RFC, codigo, EPOCH, atual + 1) is None
    assert senha_e_totp.verificar_totp(SEGREDO_RFC, codigo, EPOCH, atual - 1) == atual


def test_totp_codigo_errado_ou_estranho():
    for ruim in ("000000", "", "12345", "abcdef", "1234567"):
        assert senha_e_totp.verificar_totp(SEGREDO_RFC, ruim, EPOCH, 0) is None or ruim == _codigo(EPOCH)


def test_uri_otpauth_tem_segredo_e_emissor():
    uri = senha_e_totp.uri_otpauth(SEGREDO_RFC)
    assert uri.startswith("otpauth://totp/Grammateus:dono?") and f"secret={SEGREDO_RFC}" in uri
    assert "digits=6" in uri and "period=30" in uri


# ---------- senha ----------


def test_hash_nao_tem_a_senha_e_muda_a_cada_vez():
    a, b = senha_e_totp.hash_senha(SENHA), senha_e_totp.hash_senha(SENHA)
    assert a != b and SENHA not in a and a.startswith("scrypt$")


def test_verificar_senha_certa_e_errada():
    guardado = senha_e_totp.hash_senha(SENHA)
    assert senha_e_totp.verificar_senha(SENHA, guardado)
    assert not senha_e_totp.verificar_senha(SENHA + "x", guardado)
    assert not senha_e_totp.verificar_senha("", guardado)


def test_verificar_senha_com_hash_quebrado_ou_senha_gigante_nao_levanta():
    for ruim in ("", "lixo", "scrypt$a$b", "md5$14$8$1$AA==$AA==", "scrypt$x$8$1$AA==$AA=="):
        assert senha_e_totp.verificar_senha(SENHA, ruim) is False
    assert senha_e_totp.verificar_senha("x" * 5000, senha_e_totp.hash_senha(SENHA)) is False


def test_senha_curta_ou_longa_demais_e_recusada():
    with pytest.raises(senha_e_totp.SenhaFraca, match="12"):
        senha_e_totp.hash_senha("curta")
    senha_e_totp.conferir_senha_nova("a" * 12)
    senha_e_totp.conferir_senha_nova("a" * 200)
    with pytest.raises(senha_e_totp.SenhaFraca, match="200"):
        senha_e_totp.conferir_senha_nova("a" * 201)


# ---------- configurar ----------


def test_sem_acesso_configurado_entrar_e_recusado(sessao):
    assert not login.configurado(sessao)
    with pytest.raises(login.AcessoNaoConfigurado):
        login.entrar(sessao, SENHA, "123456", AGORA, EPOCH)


def test_configurar_guarda_hash_e_nao_a_senha(sessao):
    _configurar(sessao)
    usuario = sessao.scalar(select(AcessoUsuario))
    assert login.configurado(sessao) and SENHA not in usuario.senha_hash and usuario.totp_segredo == SEGREDO_RFC


def test_configurar_exige_codigo_certo_para_provar_o_cadastro(sessao):
    with pytest.raises(login.CredenciaisInvalidas, match="autenticador"):
        login.configurar(sessao, SENHA, SEGREDO_RFC, "000000", AGORA, EPOCH)
    assert not login.configurado(sessao)


def test_configurar_recusa_senha_fraca_e_segunda_vez(sessao):
    with pytest.raises(senha_e_totp.SenhaFraca):
        login.configurar(sessao, "curta", SEGREDO_RFC, _codigo(EPOCH), AGORA, EPOCH)
    _configurar(sessao)
    with pytest.raises(login.AcessoJaConfigurado):
        login.configurar(sessao, SENHA, SEGREDO_RFC, _codigo(EPOCH + 30), AGORA, EPOCH + 30)


def test_codigo_usado_no_cadastro_nao_serve_para_entrar(sessao):
    _configurar(sessao)
    with pytest.raises(login.CredenciaisInvalidas):
        login.entrar(sessao, SENHA, _codigo(EPOCH), AGORA, EPOCH)
    token = login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    assert token


# ---------- entrar ----------


def test_entrar_certo_devolve_token_e_a_sessao_vale(sessao):
    _configurar(sessao)
    token = login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    assert len(token) >= 40 and login.validar_sessao(sessao, token, AGORA)
    guardada = sessao.scalar(select(AcessoSessao))
    assert token not in guardada.token_hash and len(guardada.token_hash) == 64  # só o hash


def test_codigo_nao_pode_ser_reutilizado(sessao):
    _configurar(sessao)
    codigo = _codigo(EPOCH + 30)
    login.entrar(sessao, SENHA, codigo, AGORA, EPOCH + 30)
    with pytest.raises(login.CredenciaisInvalidas):
        login.entrar(sessao, SENHA, codigo, AGORA, EPOCH + 31)


def test_senha_errada_codigo_errado_e_os_dois_dao_a_mesma_mensagem(sessao):
    _configurar(sessao)
    mensagens = set()
    for senha, codigo in [(SENHA + "x", _codigo(EPOCH + 30)), (SENHA, "000000"), (SENHA + "x", "000000")]:
        with pytest.raises(login.CredenciaisInvalidas) as erro:
            login.entrar(sessao, senha, codigo, AGORA, EPOCH + 30)
        mensagens.add(str(erro.value))
    assert mensagens == {"Credenciais inválidas."}
    assert sessao.scalars(select(AcessoSessao)).all() == []


def test_codigo_certo_com_senha_errada_nao_gasta_o_codigo(sessao):
    _configurar(sessao)
    codigo = _codigo(EPOCH + 30)
    with pytest.raises(login.CredenciaisInvalidas):
        login.entrar(sessao, SENHA + "x", codigo, AGORA, EPOCH + 30)
    assert login.entrar(sessao, SENHA, codigo, AGORA, EPOCH + 30)  # o mesmo código ainda vale


def test_bloqueio_apos_cinco_falhas_com_atraso_crescente(sessao):
    _configurar(sessao)
    for _ in range(4):
        with pytest.raises(login.CredenciaisInvalidas):
            login.entrar(sessao, "errada-errada-1", "000000", AGORA, EPOCH + 30)
    with pytest.raises(login.CredenciaisInvalidas):  # a 5ª falha já bloqueia por 30 s
        login.entrar(sessao, "errada-errada-1", "000000", AGORA, EPOCH + 30)
    with pytest.raises(login.AcessoBloqueado) as bloqueio:
        login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA + timedelta(seconds=10), EPOCH + 40)
    assert 15 <= bloqueio.value.segundos <= 25 and "segundos" in str(bloqueio.value)
    depois = AGORA + timedelta(seconds=31)
    with pytest.raises(login.CredenciaisInvalidas):  # passou o bloqueio; erra de novo: 60 s
        login.entrar(sessao, "errada-errada-1", "000000", depois, EPOCH + 61)
    with pytest.raises(login.AcessoBloqueado) as mais:
        login.entrar(sessao, SENHA, _codigo(EPOCH + 90), depois + timedelta(seconds=1), EPOCH + 90)
    assert mais.value.segundos > 50


def test_bloqueio_nao_deixa_nem_o_login_certo_passar_e_depois_libera(sessao):
    _configurar(sessao)
    for _ in range(5):
        with pytest.raises(login.CredenciaisInvalidas):
            login.entrar(sessao, "errada-errada-1", "000000", AGORA, EPOCH + 30)
    with pytest.raises(login.AcessoBloqueado):
        login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    token = login.entrar(sessao, SENHA, _codigo(EPOCH + 60), AGORA + timedelta(seconds=31), EPOCH + 60)
    assert token and sessao.scalar(select(AcessoUsuario)).falhas == 0


def test_bloqueio_tem_teto_de_uma_hora():
    assert login._segundos_de_bloqueio(5) == 30
    assert login._segundos_de_bloqueio(6) == 60
    assert login._segundos_de_bloqueio(7) == 120
    assert login._segundos_de_bloqueio(60) == 3600


def test_sucesso_zera_as_falhas(sessao):
    _configurar(sessao)
    for _ in range(3):
        with pytest.raises(login.CredenciaisInvalidas):
            login.entrar(sessao, "errada-errada-1", "000000", AGORA, EPOCH + 30)
    login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    assert sessao.scalar(select(AcessoUsuario)).falhas == 0


# ---------- sessão ----------


def test_sessao_vale_12_horas_e_nem_um_segundo_a_mais(sessao):
    _configurar(sessao)
    token = login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    assert login.validar_sessao(sessao, token, AGORA + timedelta(hours=12, seconds=-1))
    assert not login.validar_sessao(sessao, token, AGORA + timedelta(hours=12))
    assert not login.validar_sessao(sessao, token, AGORA + timedelta(days=2))


def test_token_adulterado_vazio_ou_nulo_nao_vale(sessao):
    _configurar(sessao)
    token = login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    for ruim in (token + "x", token[:-1], token.upper(), "", None, "outro"):
        assert not login.validar_sessao(sessao, ruim, AGORA)


def test_sair_encerra_so_aquela_sessao(sessao):
    _configurar(sessao)
    a = login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    b = login.entrar(sessao, SENHA, _codigo(EPOCH + 60), AGORA, EPOCH + 60)
    login.sair(sessao, a)
    sessao.commit()
    assert not login.validar_sessao(sessao, a, AGORA) and login.validar_sessao(sessao, b, AGORA)
    login.sair(sessao, None)  # não levanta


def test_sair_de_todas_conta_e_encerra(sessao):
    _configurar(sessao)
    tokens = [login.entrar(sessao, SENHA, _codigo(EPOCH + 30 * i), AGORA, EPOCH + 30 * i) for i in (1, 2, 3)]
    assert login.sair_de_todas(sessao) == 3
    sessao.commit()
    assert not any(login.validar_sessao(sessao, t, AGORA) for t in tokens)


def test_no_maximo_dez_sessoes_a_mais_antiga_cai(sessao):
    _configurar(sessao)
    tokens = [
        login.entrar(sessao, SENHA, _codigo(EPOCH + 30 * i), AGORA + timedelta(minutes=i), EPOCH + 30 * i)
        for i in range(1, 13)
    ]
    agora = AGORA + timedelta(minutes=13)
    validos = [login.validar_sessao(sessao, t, agora) for t in tokens]
    assert validos.count(True) == login.MAX_SESSOES == 10
    assert validos[:2] == [False, False] and all(validos[2:])


def test_sessao_vencida_e_apagada_no_proximo_login(sessao):
    _configurar(sessao)
    login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    depois = AGORA + timedelta(hours=13)
    login.entrar(sessao, SENHA, _codigo(EPOCH + 60), depois, EPOCH + 60)
    assert len(sessao.scalars(select(AcessoSessao)).all()) == 1


def test_redefinir_apaga_acesso_e_sessoes(sessao):
    _configurar(sessao)
    token = login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    login.redefinir(sessao)
    sessao.commit()
    assert not login.configurado(sessao) and not login.validar_sessao(sessao, token, AGORA)


# ---------- limites exatos (reforço pós-mutação) ----------


def test_bloqueio_vale_ate_o_segundo_exato_e_mostra_os_segundos_certos(sessao):
    _configurar(sessao)
    for _ in range(5):
        with pytest.raises(login.CredenciaisInvalidas):
            login.entrar(sessao, "errada-errada-1", "000000", AGORA, EPOCH + 30)
    ate = AGORA + timedelta(seconds=30)
    with pytest.raises(login.AcessoBloqueado) as dez:  # faltam 20 s exatos
        login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA + timedelta(seconds=10), EPOCH + 30)
    assert dez.value.segundos == 21
    token = login.entrar(sessao, SENHA, _codigo(EPOCH + 30), ate, EPOCH + 30)  # no instante exato, já liberou
    assert token


def test_token_tem_32_bytes_de_sorteio(sessao):
    _configurar(sessao)
    assert len(login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)) == 43


def test_sessao_que_vence_agora_mesmo_e_apagada_no_proximo_login(sessao):
    _configurar(sessao)
    login.entrar(sessao, SENHA, _codigo(EPOCH + 30), AGORA, EPOCH + 30)
    na_hora = AGORA + timedelta(hours=12)  # vence exatamente aqui
    login.entrar(sessao, SENHA, _codigo(EPOCH + 60), na_hora, EPOCH + 60)
    assert len(sessao.scalars(select(AcessoSessao)).all()) == 1


def test_formato_do_hash_e_parametros_do_scrypt():
    formato, n_log2, r, p, sal, h = senha_e_totp.hash_senha(SENHA).split("$")
    assert (formato, n_log2, r, p) == ("scrypt", "14", "8", "1")
    import base64

    assert len(base64.b64decode(sal)) == 16 and len(base64.b64decode(h)) == 32


def test_senha_de_200_caracteres_vale_e_hash_de_outro_formato_nao():
    longa = "a" * 200
    guardado = senha_e_totp.hash_senha(longa)
    assert senha_e_totp.verificar_senha(longa, guardado)
    assert not senha_e_totp.verificar_senha(longa, guardado.replace("scrypt", "outro", 1))
    certo = senha_e_totp.hash_senha(SENHA)
    assert not senha_e_totp.verificar_senha(SENHA, certo.replace("scrypt", "outro", 1))


def test_segredo_em_minusculas_gera_o_mesmo_codigo():
    assert senha_e_totp.codigo_totp(SEGREDO_RFC.lower(), 5) == senha_e_totp.codigo_totp(SEGREDO_RFC, 5)
