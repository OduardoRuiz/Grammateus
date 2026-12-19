"""Passkey (Face ID): CBOR, desafios, cadastro, login, rotas e configuração. Chaves e respostas FALSAS, geradas aqui."""

import hashlib
import json
import struct
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from grammateus.modulos.acesso.modelos import AcessoPasskey
from grammateus.modulos.acesso.servicos import login, passkey
from grammateus.modulos.acesso.servicos.passkey import Desafios, PasskeyInvalida, Site, b64u, cbor_ler
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida
from grammateus.painel.app import criar_app
from tests.test_painel_acesso import SEGREDO, SENHA, Relogio

ORIGEM = "https://painel.exemplo.ts.net"
SITE = Site(ORIGEM, "painel.exemplo.ts.net")
AGORA = datetime(2026, 12, 18, 10, 0)
CRED = bytes(range(32))
JSON_ = {"Content-Type": "application/json"}


# ---------- um codificador CBOR mínimo, só para montar respostas falsas ----------


def _cabeca(tipo: int, n: int) -> bytes:
    if n < 24:
        return bytes([tipo << 5 | n])
    for info, tamanho in ((24, 1), (25, 2), (26, 4), (27, 8)):
        if n < 1 << (8 * tamanho):
            return bytes([tipo << 5 | info]) + n.to_bytes(tamanho, "big")
    raise ValueError


def cbor(v) -> bytes:
    if v is True:
        return b"\xf5"
    if v is False:
        return b"\xf4"
    if v is None:
        return b"\xf6"
    if isinstance(v, int):
        return _cabeca(0, v) if v >= 0 else _cabeca(1, -1 - v)
    if isinstance(v, bytes):
        return _cabeca(2, len(v)) + v
    if isinstance(v, str):
        b = v.encode()
        return _cabeca(3, len(b)) + b
    if isinstance(v, list):
        return _cabeca(4, len(v)) + b"".join(cbor(i) for i in v)
    if isinstance(v, dict):
        return _cabeca(5, len(v)) + b"".join(cbor(k) + cbor(i) for k, i in v.items())
    raise TypeError(v)


# ---------- aparelho falso ----------


class Aparelho:
    """Faz o papel do iPhone: tem a chave privada e monta as respostas do WebAuthn."""

    def __init__(self, site: Site = SITE, credencial: bytes = CRED) -> None:
        self.site, self.credencial = site, credencial
        self.chave = ec.generate_private_key(ec.SECP256R1())
        self.contador = 0

    def cose(self, alg: int = -7, curva: int = 1, x: bytes | None = None) -> bytes:
        n = self.chave.public_key().public_numbers()
        return cbor({1: 2, 3: alg, -1: curva, -2: x or n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")})

    def auth_registro(self, flags: int = 0x45, rp: str | None = None, cose: bytes | None = None, id_: bytes | None = None,
                      tamanho: int | None = None) -> bytes:  # fmt: skip
        ident = self.credencial if id_ is None else id_
        rp_hash = hashlib.sha256((rp or self.site.rp_id).encode()).digest()
        return (rp_hash + bytes([flags]) + struct.pack(">I", self.contador) + bytes(16)
                + struct.pack(">H", len(ident) if tamanho is None else tamanho) + ident + (self.cose() if cose is None else cose))  # fmt: skip

    def registro(self, desafio: str, tipo="webauthn.create", origem=None, extra=None, **auth) -> tuple[bytes, bytes]:
        cliente = {"type": tipo, "challenge": desafio, "origin": origem or self.site.origem, **(extra or {})}
        cliente_json = json.dumps(cliente).encode()
        objeto = cbor({"fmt": "none", "attStmt": {}, "authData": self.auth_registro(**auth)})
        return cliente_json, objeto

    def login(self, desafio: str, flags: int = 0x05, contador: int | None = None, tipo="webauthn.get", origem=None,
              rp: str | None = None, assinar_com=None) -> tuple[bytes, bytes, bytes]:  # fmt: skip
        self.contador = self.contador + 1 if contador is None else contador
        auth = hashlib.sha256((rp or self.site.rp_id).encode()).digest() + bytes([flags]) + struct.pack(">I", self.contador)
        cliente_json = json.dumps({"type": tipo, "challenge": desafio, "origin": origem or self.site.origem}).encode()
        sig = (assinar_com or self.chave).sign(auth + hashlib.sha256(cliente_json).digest(), ec.ECDSA(hashes.SHA256()))
        return cliente_json, auth, sig


# ---------- CBOR ----------


@pytest.mark.parametrize("valor", [0, 1, 23, 24, 255, 256, 65535, 65536, 2**32 - 1, 2**32, -1, -24, -25, -1000,
                                   b"", b"\x00\xff", "", "olá", [], [1, "a", [b"x"]], {}, {1: 2, "k": [3]}, True, False, None])  # fmt: skip
def test_cbor_ida_e_volta(valor):
    dados = cbor(valor)
    assert cbor_ler(dados) == (valor, len(dados))


def test_cbor_le_a_partir_de_uma_posicao_e_diz_onde_acabou():
    dados = b"\xff" + cbor({1: 2}) + b"sobra"
    assert cbor_ler(dados, 1) == ({1: 2}, 1 + len(cbor({1: 2})))


@pytest.mark.parametrize(
    "dados",
    [b"", b"\x18", b"\x19\x01", b"\x44abc", b"\x63ab", b"\x82\x01",  # truncados
     b"\x5f\x41a\xff", b"\x9f\x01\xff", b"\xbf\xff",  # tamanho indefinido
     b"\xc1\x01",  # etiqueta
     b"\xf9\x3c\x00", b"\xfb" + bytes(8), b"\xf7",  # float / undefined
     b"\x62\xff\xfe",  # utf-8 inválido
     b"\x98\x41" + b"\x00" * 65,  # 65 itens: passa do teto
     b"\xa2\x01\x01\x01\x02",  # chave repetida
     b"\xa1\x41a\x01",  # chave que não é int nem texto
     b"\x81" * 8 + b"\x00",  # fundo demais
     b"\x1c", b"\x1e"],  # info reservado
)  # fmt: skip
def test_cbor_recusa_o_que_o_webauthn_nao_usa(dados):
    with pytest.raises(PasskeyInvalida):
        cbor_ler(dados)


def test_cbor_aceita_a_profundidade_maxima_e_recusa_dados_enormes():
    assert cbor_ler(b"\x81" * 6 + b"\x00")[0] == [[[[[[0]]]]]]
    with pytest.raises(PasskeyInvalida):
        cbor_ler(b"\x81" * 7 + b"\x00")  # 7 níveis: passa do teto
    mapa6 = {1: {1: {1: {1: {1: {1: 0}}}}}}  # 6 níveis de mapa
    assert cbor_ler(cbor(mapa6))[0] == mapa6
    with pytest.raises(PasskeyInvalida):
        cbor_ler(cbor({1: mapa6}))  # 7 níveis
    cbor_ler(b"\x59\x1f\xfd" + b"a" * 0x1FFD)  # 8192 bytes no total: cabe
    with pytest.raises(PasskeyInvalida):
        cbor_ler(b"\x00" * 8193)


def test_cbor_aceita_64_itens_e_recusa_65():
    assert len(cbor_ler(cbor(list(range(64))))[0]) == 64
    assert len(cbor_ler(cbor({i: i for i in range(64)}))[0]) == 64
    with pytest.raises(PasskeyInvalida):
        cbor_ler(cbor(list(range(65))))
    with pytest.raises(PasskeyInvalida):
        cbor_ler(cbor({i: i for i in range(65)}))


def test_base64url_e_recusa_lixo():
    assert b64u(b"\xfb\xff") == "-_8" and passkey.desb64u("-_8") == b"\xfb\xff"
    assert passkey.desb64u("A" * 8192) == bytes(6144)  # no teto exato
    for ruim in ("a", "***", "é", 5, "A" * 8193):
        with pytest.raises(PasskeyInvalida):
            passkey.desb64u(ruim)


# ---------- desafios ----------


def test_desafio_vale_uma_vez_e_so_para_a_finalidade():
    d = Desafios()
    a = d.emitir("login", AGORA)
    assert d.usar(a, "registro", AGORA) is False  # finalidade errada gasta o desafio
    assert d.usar(a, "login", AGORA) is False
    b = d.emitir("login", AGORA)
    assert d.usar(b, "login", AGORA) is True and d.usar(b, "login", AGORA) is False
    assert d.usar("inventado", "login", AGORA) is False


def test_desafio_vence_em_cinco_minutos_exatos():
    d = Desafios()
    a, b = d.emitir("login", AGORA), d.emitir("login", AGORA)
    assert d.usar(a, "login", AGORA + timedelta(minutes=4, seconds=59)) is True
    assert d.usar(b, "login", AGORA + timedelta(minutes=5)) is False
    assert len(a) == 43 and a != b  # 32 bytes em base64url


def test_so_ha_dez_desafios_pendentes_o_mais_antigo_cai():
    d = Desafios()
    todos = [d.emitir("login", AGORA) for _ in range(11)]
    assert d.usar(todos[0], "login", AGORA) is False
    assert all(d.usar(x, "login", AGORA) for x in todos[1:])


# ---------- cadastro (serviço puro) ----------


def _registrar(ap: Aparelho, desafios: Desafios, **kw):
    desafio = kw.pop("desafio", None) or desafios.emitir("registro", AGORA)
    cliente, objeto = ap.registro(desafio, **kw)
    return passkey.conferir_registro(desafios, SITE, cliente, objeto, AGORA)


def test_cadastro_bom_devolve_id_chave_e_contador():
    ap, d = Aparelho(), Desafios()
    nova = _registrar(ap, d)
    assert nova.credencial_id == b64u(CRED) and nova.contador == 0
    assert passkey.chave_de_texto(nova.chave_publica).public_numbers() == ap.chave.public_key().public_numbers()


def test_cadastro_guarda_o_contador_inicial():
    ap, d = Aparelho(), Desafios()
    ap.contador = 7
    assert _registrar(ap, d).contador == 7


@pytest.mark.parametrize(
    "mudanca",
    [
        {"tipo": "webauthn.get"},
        {"origem": "https://outro.site"},
        {"origem": ORIGEM + "/"},
        {"extra": {"crossOrigin": True}},
        {"rp": "outro.exemplo.ts.net"},
        {"flags": 0x41},  # sem verificação do usuário (sem Face ID)
        {"flags": 0x44},  # sem presença
        {"flags": 0x05},  # sem dados da credencial
        {"id_": b"curto"},  # id curto demais
        {"id_": bytes(300)},  # id longo demais
        {"tamanho": 40},  # o tamanho declarado passa do fim
        {"cose": b""},
    ],
)
def test_cadastro_recusa(mudanca):
    with pytest.raises(PasskeyInvalida):
        _registrar(Aparelho(), Desafios(), **mudanca)


def test_cadastro_recusa_chave_que_nao_e_es256_p256_ou_esta_fora_da_curva():
    ap = Aparelho()
    n = ap.chave.public_key().public_numbers()
    ruins = [ap.cose(alg=-257), ap.cose(curva=2), ap.cose(x=b"\x01" * 32), ap.cose(x=b"\x01" * 31),
             cbor({1: 3, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}),
             cbor({1: 2, 3: -7, -1: 1, -2: "texto", -3: n.y.to_bytes(32, "big")}), cbor([1, 2])]  # fmt: skip
    for cose in ruins:
        with pytest.raises(PasskeyInvalida):
            _registrar(ap, Desafios(), cose=cose)


def test_cadastro_recusa_cada_campo_da_chave_errado_sozinho():
    ap = Aparelho()
    n = ap.chave.public_key().public_numbers()
    x, y = n.x.to_bytes(32, "big"), n.y.to_bytes(32, "big")
    bom = {1: 2, 3: -7, -1: 1, -2: x, -3: y}
    ruins = [{**bom, 1: 3}, {**bom, 3: -257}, {**bom, -1: 2}, {**bom, -2: "x" * 32}, {**bom, -3: "y" * 32},
             {**bom, -2: x[:31]}, {**bom, -3: y[:31]}, {**bom, -2: x + b"0"}, {**bom, -3: y + b"0"}]  # fmt: skip
    ruins += [{k: v for k, v in bom.items() if k != campo} for campo in bom]  # um campo faltando
    for cose in ruins:
        with pytest.raises(PasskeyInvalida):
            _registrar(ap, Desafios(), cose=cbor(cose))
    assert _registrar(ap, Desafios(), cose=cbor(bom)).contador == 0  # o bom passa


@pytest.mark.parametrize("tamanho, vale", [(15, False), (16, True), (256, True), (257, False)])
def test_tamanho_do_id_da_credencial(tamanho, vale):
    ap = Aparelho()
    if vale:
        assert _registrar(ap, Desafios(), id_=bytes(tamanho)).credencial_id == b64u(bytes(tamanho))
    else:
        with pytest.raises(PasskeyInvalida):
            _registrar(ap, Desafios(), id_=bytes(tamanho))


def test_cadastro_com_authdata_curto_demais():
    ap, d = Aparelho(), Desafios()
    cliente, _ = ap.registro(d.emitir("registro", AGORA))
    curto = hashlib.sha256(SITE.rp_id.encode()).digest() + bytes([0x45]) + bytes(4)  # 37 bytes, com o flag de credencial
    for auth in (curto, curto + bytes(18)):  # 37 e 55 bytes: faltam id e chave
        with pytest.raises(PasskeyInvalida):
            passkey.conferir_registro(d, SITE, cliente, cbor({"authData": auth}), AGORA)


def test_cadastro_recusa_desafio_errado_repetido_ou_de_login():
    ap, d = Aparelho(), Desafios()
    with pytest.raises(PasskeyInvalida):
        _registrar(ap, d, desafio="inventado")
    desafio = d.emitir("registro", AGORA)
    _registrar(ap, d, desafio=desafio)
    with pytest.raises(PasskeyInvalida):
        _registrar(ap, d, desafio=desafio)  # repetido
    with pytest.raises(PasskeyInvalida):
        _registrar(ap, d, desafio=d.emitir("login", AGORA))


def test_cadastro_recusa_lixo_no_cliente_e_na_atestacao():
    ap, d = Aparelho(), Desafios()
    for cliente in (b"nao e json", b"[]", json.dumps({"type": "webauthn.create"}).encode(), b"\xff\xfe"):
        with pytest.raises(PasskeyInvalida):
            passkey.conferir_registro(d, SITE, cliente, b"", AGORA)
    desafio = d.emitir("registro", AGORA)
    cliente, objeto = ap.registro(desafio)
    for ruim in (b"", objeto + b"\x00", cbor([1]), cbor({"fmt": "none"}), cbor({"authData": "texto"})):
        with pytest.raises(PasskeyInvalida):
            passkey.conferir_registro(d, SITE, cliente, ruim, AGORA)


# ---------- login (serviço puro) ----------


def _guardada(ap: Aparelho, contador: int = 0):
    return passkey.chave_de_texto(passkey.chave_para_texto(ap.chave.public_key())), contador


def test_login_bom_devolve_o_contador_novo():
    ap, d = Aparelho(), Desafios()
    chave, guardado = _guardada(ap)
    cliente, auth, sig = ap.login(d.emitir("login", AGORA))
    assert passkey.conferir_login(d, SITE, chave, guardado, cliente, auth, sig, AGORA) == 1


@pytest.mark.parametrize(
    "mudanca",
    [{"tipo": "webauthn.create"}, {"origem": "https://outro.site"}, {"rp": "outro.exemplo.ts.net"},
     {"flags": 0x01}, {"flags": 0x04}],  # fmt: skip
)
def test_login_recusa(mudanca):
    ap, d = Aparelho(), Desafios()
    chave, guardado = _guardada(ap)
    cliente, auth, sig = ap.login(d.emitir("login", AGORA), **mudanca)
    with pytest.raises(PasskeyInvalida):
        passkey.conferir_login(d, SITE, chave, guardado, cliente, auth, sig, AGORA)


def test_login_recusa_assinatura_de_outra_chave_ou_adulterada_ou_lixo():
    ap, d = Aparelho(), Desafios()
    chave, guardado = _guardada(ap)
    cliente, auth, sig = ap.login(d.emitir("login", AGORA), assinar_com=ec.generate_private_key(ec.SECP256R1()))
    with pytest.raises(PasskeyInvalida):
        passkey.conferir_login(d, SITE, chave, guardado, cliente, auth, sig, AGORA)
    cliente, auth, sig = ap.login(d.emitir("login", AGORA))
    for ruim in ((cliente, auth + b"x", sig), (cliente.replace(b"get", b"get "), auth, sig), (cliente, auth, sig[:-1]),
                 (cliente, auth, b"")):  # fmt: skip
        with pytest.raises(PasskeyInvalida):
            passkey.conferir_login(d, SITE, chave, guardado, *ruim, AGORA)
    assert d.usar("x", "login", AGORA) is False  # (o desafio acima já foi gasto na 1ª tentativa ruim)


def test_login_recusa_desafio_inventado_repetido_ou_de_cadastro():
    ap, d = Aparelho(), Desafios()
    chave, guardado = _guardada(ap)
    for desafio in ("inventado", d.emitir("registro", AGORA)):
        cliente, auth, sig = ap.login(desafio)
        with pytest.raises(PasskeyInvalida):
            passkey.conferir_login(d, SITE, chave, guardado, cliente, auth, sig, AGORA)
    cliente, auth, sig = ap.login(d.emitir("login", AGORA))
    passkey.conferir_login(d, SITE, chave, guardado, cliente, auth, sig, AGORA)
    with pytest.raises(PasskeyInvalida):
        passkey.conferir_login(d, SITE, chave, guardado, cliente, auth, sig, AGORA)  # a mesma resposta de novo


def test_contador_tem_de_subir_mas_zero_com_zero_vale():
    ap, d = Aparelho(), Desafios()
    chave, _ = _guardada(ap)
    cliente, auth, sig = ap.login(d.emitir("login", AGORA), contador=0)
    assert passkey.conferir_login(d, SITE, chave, 0, cliente, auth, sig, AGORA) == 0  # iCloud costuma mandar sempre 0
    for guardado, novo in ((5, 5), (5, 4), (5, 0), (1, 0)):
        cliente, auth, sig = ap.login(d.emitir("login", AGORA), contador=novo)
        with pytest.raises(PasskeyInvalida):
            passkey.conferir_login(d, SITE, chave, guardado, cliente, auth, sig, AGORA)
    cliente, auth, sig = ap.login(d.emitir("login", AGORA), contador=6)
    assert passkey.conferir_login(d, SITE, chave, 5, cliente, auth, sig, AGORA) == 6


def test_chave_guardada_que_nao_e_ec_e_recusada():
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization

    rsa_pub = rsa.generate_private_key(65537, 2048).public_key()
    der = rsa_pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    with pytest.raises(PasskeyInvalida):
        passkey.chave_de_texto(b64u(der))


# ---------- com o banco (login.py) ----------


@pytest.fixture
def banco():
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    relogio = Relogio()
    with fabrica() as s:
        login.configurar(s, SENHA, SEGREDO, relogio.codigo(), relogio.agora, relogio.epoch)
        s.commit()
    return fabrica, relogio


def _cadastrar(sessao, ap: Aparelho, desafios: Desafios, agora, apelido="iPhone"):
    cliente, objeto = ap.registro(desafios.emitir("registro", agora))
    login.registrar_passkey(sessao, desafios, SITE, apelido, cliente, objeto, agora)
    sessao.commit()


def test_cadastra_lista_e_apaga(banco):
    fabrica, r = banco
    ap, d = Aparelho(), Desafios()
    with fabrica() as s:
        _cadastrar(s, ap, d, r.agora, apelido="  iPhone   do  dono ")
        (p,) = login.listar_passkeys(s)
        assert (p.apelido, p.credencial_id, p.contador, p.criada_em) == ("iPhone do dono", b64u(CRED), 0, r.agora)
        login.apagar_passkey(s, p.id + 99)  # não existe: não faz nada
        assert len(login.listar_passkeys(s)) == 1
        login.apagar_passkey(s, p.id)
        assert login.listar_passkeys(s) == []


def test_apelido_de_1_a_40_caracteres(banco):
    fabrica, r = banco
    with fabrica() as s:
        for apelido in ("", "   ", "x" * 41):
            ap, d = Aparelho(), Desafios()
            cliente, objeto = ap.registro(d.emitir("registro", r.agora))
            with pytest.raises(PasskeyInvalida, match="apelido"):
                login.registrar_passkey(s, d, SITE, apelido, cliente, objeto, r.agora)
            login.registrar_passkey(s, d, SITE, "ok", cliente, objeto, r.agora)  # os dados eram bons: só o apelido falhou
            login.apagar_passkey(s, login.listar_passkeys(s)[0].id)
        _cadastrar(s, Aparelho(), Desafios(), r.agora, apelido="x")  # 1 caractere vale
        _cadastrar(s, Aparelho(credencial=b"\x07" * 32), Desafios(), r.agora, apelido="x" * 40)  # 40 também


def test_cadastro_nao_repete_aparelho_e_vai_ate_dez(banco):
    fabrica, r = banco
    with fabrica() as s:
        ap, d = Aparelho(), Desafios()
        _cadastrar(s, ap, d, r.agora)
        with pytest.raises(PasskeyInvalida, match="já está cadastrado"):
            _cadastrar(s, ap, d, r.agora)
        for i in range(9):  # com a primeira, são 10 (o teto)
            _cadastrar(s, Aparelho(credencial=bytes([i + 1]) * 32), d, r.agora)
        assert len(login.listar_passkeys(s)) == 10
        with pytest.raises(PasskeyInvalida, match="Limite de 10 passkeys"):
            _cadastrar(s, Aparelho(credencial=b"\xaa" * 32), d, r.agora)
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as vazio:
        with pytest.raises(login.AcessoNaoConfigurado):
            _cadastrar(vazio, Aparelho(), Desafios(), r.agora)


def _entrar(sessao, ap, desafios, agora, **kw):
    cliente, auth, sig = ap.login(desafios.emitir("login", agora), **kw)
    return login.entrar_com_passkey(sessao, desafios, SITE, b64u(ap.credencial), cliente, auth, sig, agora)


def test_entrar_com_passkey_abre_sessao_e_grava_o_contador(banco):
    fabrica, r = banco
    ap, d = Aparelho(), Desafios()
    with fabrica() as s:
        _cadastrar(s, ap, d, r.agora)
        token = _entrar(s, ap, d, r.agora)
        assert login.validar_sessao(s, token, r.agora) and login.listar_passkeys(s)[0].contador == 1
        assert login.validar_sessao(s, token, r.agora + timedelta(hours=login.HORAS_DA_SESSAO)) is False
        _entrar(s, ap, d, r.agora)
        assert login.listar_passkeys(s)[0].contador == 2


def test_passkey_recusada_conta_falha_bloqueia_e_o_sucesso_zera(banco):
    fabrica, r = banco
    ap, d = Aparelho(), Desafios()
    with fabrica() as s:
        _cadastrar(s, ap, d, r.agora)
        for _ in range(login.FALHAS_ANTES_DO_BLOQUEIO - 1):
            with pytest.raises(login.CredenciaisInvalidas):
                _entrar(s, ap, d, r.agora, flags=0x01)
        _entrar(s, ap, d, r.agora)  # ainda não bloqueou: entra e zera
        for _ in range(login.FALHAS_ANTES_DO_BLOQUEIO):
            with pytest.raises(login.CredenciaisInvalidas):
                _entrar(s, ap, d, r.agora, assinar_com=ec.generate_private_key(ec.SECP256R1()))
        with pytest.raises(login.AcessoBloqueado) as erro:  # bloqueado: nem a passkey certa entra
            _entrar(s, ap, d, r.agora)
        assert erro.value.segundos == 31  # 30 s de bloqueio, arredondando para cima
        with pytest.raises(login.AcessoBloqueado):
            _entrar(s, ap, d, r.agora + timedelta(seconds=29, microseconds=500_000))
        _entrar(s, ap, d, r.agora + timedelta(seconds=30))  # no instante exato o bloqueio acaba


def test_passkey_desconhecida_e_acesso_nao_configurado(banco):
    fabrica, r = banco
    ap, d = Aparelho(), Desafios()
    with fabrica() as s:
        with pytest.raises(login.CredenciaisInvalidas):
            _entrar(s, ap, d, r.agora)  # nenhuma cadastrada
    motor = criar_motor()
    criar_tabelas(motor)
    with criar_fabrica_sessao(motor)() as vazio:
        with pytest.raises(login.AcessoNaoConfigurado):
            _entrar(vazio, ap, d, r.agora)


def test_redefinir_o_acesso_apaga_as_passkeys(banco):
    fabrica, r = banco
    with fabrica() as s:
        _cadastrar(s, Aparelho(), Desafios(), r.agora)
        login.redefinir(s)
        s.commit()
        assert s.query(AcessoPasskey).count() == 0


# ---------- rotas do painel ----------


def _painel(origem: str = ORIGEM, exigir: bool = True):
    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    relogio = Relogio()
    with fabrica() as s:
        login.configurar(s, SENHA, SEGREDO, relogio.codigo(), relogio.agora, relogio.epoch)
        s.commit()
    relogio.avancar(30)
    config = Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), passkey_origem=origem)
    app = criar_app(config, fabrica, hosts_extras=["testserver"], exigir_acesso=exigir,
                    agora=lambda: relogio.agora, epoch=lambda: relogio.epoch)  # fmt: skip
    c = TestClient(app, follow_redirects=False)
    return c, relogio


def _entrar_com_senha(c, r):
    return c.post("/api/acesso/entrar", json={"senha": SENHA, "codigo": r.codigo()})


def _cadastrar_pelo_painel(c, ap: Aparelho, apelido="iPhone"):
    desafio = c.post("/api/acesso/passkey/desafio-registro", json={}).json()["desafio"]
    cliente, objeto = ap.registro(desafio)
    return c.post("/api/acesso/passkey/registrar",
                  json={"apelido": apelido, "dados_do_cliente": b64u(cliente), "atestacao": b64u(objeto), "confirmado": True})  # fmt: skip


def _login_pelo_painel(c, ap: Aparelho, **kw):
    desafio = c.post("/api/acesso/passkey/desafio-login", json={}).json()["desafio"]
    cliente, auth, sig = ap.login(desafio, **kw)
    return c.post("/api/acesso/passkey/entrar", json={"id": b64u(ap.credencial), "dados_do_autenticador": b64u(auth),
                                                      "dados_do_cliente": b64u(cliente), "assinatura": b64u(sig)})  # fmt: skip


def test_ciclo_completo_cadastrar_sair_e_entrar_com_face_id():
    c, r = _painel()
    assert _entrar_com_senha(c, r).status_code == 200
    ap = Aparelho()
    d = c.post("/api/acesso/passkey/desafio-registro", json={}).json()
    assert d["rp_id"] == "painel.exemplo.ts.net" and d["ja_cadastradas"] == [] and len(d["desafio"]) >= 43
    cadastro = _cadastrar_pelo_painel(c, ap)
    assert cadastro.status_code == 200 and cadastro.json() == {"ok": True}
    (p,) = c.get("/api/acesso/passkeys").json()["passkeys"]
    assert p["apelido"] == "iPhone" and "chave" not in str(p)
    assert c.post("/api/acesso/passkey/desafio-registro", json={}).json()["ja_cadastradas"] == [b64u(CRED)]
    c.post("/api/acesso/sair", json={})
    assert c.get("/api/acesso/passkeys").status_code == 401
    estado = c.get("/api/acesso/estado").json()
    assert estado["passkey"] is True and estado["autenticado"] is False
    r.avancar(1)
    resposta = _login_pelo_painel(c, ap)
    assert resposta.status_code == 200 and resposta.json() == {"ok": True}
    assert "httponly" in resposta.headers["set-cookie"].lower()
    assert c.get("/api/acesso/estado").json()["autenticado"] is True
    assert c.get("/api/acesso/passkeys").status_code == 200


def test_login_com_passkey_errada_da_401_com_mensagem_igual():
    c, r = _painel()
    _entrar_com_senha(c, r)
    ap = Aparelho()
    _cadastrar_pelo_painel(c, ap)
    c.post("/api/acesso/sair", json={})
    ruim = _login_pelo_painel(c, ap, flags=0x01)
    assert ruim.status_code == 401 and ruim.json() == {"erro": "Credenciais inválidas."}
    assert _login_pelo_painel(c, Aparelho(credencial=b"\x09" * 32)).json() == ruim.json()  # desconhecida: igual
    assert c.get("/api/acesso/estado").json()["autenticado"] is False


def test_corpo_de_login_malformado_e_recusado():
    c, r = _painel()
    desafio = c.post("/api/acesso/passkey/desafio-login", json={}).json()["desafio"]
    base = {"id": "x", "dados_do_autenticador": "***", "dados_do_cliente": "***", "assinatura": "***"}
    assert c.post("/api/acesso/passkey/entrar", json=base).status_code == 401  # base64 inválido
    assert c.post("/api/acesso/passkey/entrar", json={**base, "extra": 1}).status_code == 422
    assert c.post("/api/acesso/passkey/entrar", json={**base, "assinatura": ""}).status_code == 422
    assert c.post("/api/acesso/passkey/entrar", json={"id": "x"}).status_code == 422
    assert desafio


def test_cadastrar_so_logado_e_com_confirmacao():
    c, r = _painel()
    assert c.post("/api/acesso/passkey/desafio-registro", json={}).status_code == 401
    assert c.post("/api/acesso/passkey/registrar", json={}).status_code == 401
    assert c.post("/api/acesso/passkey/apagar", json={"id": 1, "confirmado": True}).status_code == 401
    _entrar_com_senha(c, r)
    corpo = {"apelido": "x", "dados_do_cliente": "AA", "atestacao": "AA"}
    assert c.post("/api/acesso/passkey/registrar", json=corpo).status_code == 422
    assert c.post("/api/acesso/passkey/registrar", json={**corpo, "confirmado": False}).status_code == 422
    assert c.post("/api/acesso/passkey/apagar", json={"id": 1}).status_code == 422
    assert c.post("/api/acesso/passkey/apagar", json={"id": 0, "confirmado": True}).status_code == 422


def test_cadastro_com_resposta_ruim_da_422_e_nao_grava():
    c, r = _painel()
    _entrar_com_senha(c, r)
    ap = Aparelho()
    desafio = c.post("/api/acesso/passkey/desafio-registro", json={}).json()["desafio"]
    cliente, objeto = ap.registro(desafio, flags=0x41)  # sem Face ID
    resposta = c.post("/api/acesso/passkey/registrar", json={"apelido": "x", "dados_do_cliente": b64u(cliente),
                                                             "atestacao": b64u(objeto), "confirmado": True})  # fmt: skip
    assert resposta.status_code == 422 and c.get("/api/acesso/passkeys").json()["passkeys"] == []


def test_apagar_pelo_painel_e_o_login_deixa_de_valer():
    c, r = _painel()
    _entrar_com_senha(c, r)
    ap = Aparelho()
    _cadastrar_pelo_painel(c, ap)
    (p,) = c.get("/api/acesso/passkeys").json()["passkeys"]
    apagou = c.post("/api/acesso/passkey/apagar", json={"id": p["id"], "confirmado": True})
    assert apagou.status_code == 200 and apagou.json() == {"ok": True}
    assert c.get("/api/acesso/passkeys").json()["passkeys"] == []
    c.post("/api/acesso/sair", json={})
    assert _login_pelo_painel(c, ap).status_code == 401
    assert c.get("/api/acesso/estado").json()["passkey"] is False


def test_sem_origem_configurada_a_passkey_fica_desligada():
    c, r = _painel(origem="")
    assert c.post("/api/acesso/passkey/desafio-login", json={}).status_code == 503
    assert c.post("/api/acesso/passkey/entrar", json={"id": "x", "dados_do_autenticador": "AA", "dados_do_cliente": "AA",
                                                      "assinatura": "AA"}).status_code == 503  # fmt: skip
    _entrar_com_senha(c, r)
    assert c.post("/api/acesso/passkey/desafio-registro", json={}).status_code == 503
    assert c.get("/api/acesso/passkeys").json() == {"ligada": False, "passkeys": []}
    assert c.get("/api/acesso/estado").json()["passkey"] is False


def test_rotas_publicas_da_passkey_exigem_json_da_mesma_origem():
    c, _ = _painel()
    assert c.post("/api/acesso/passkey/desafio-login", content="{}", headers={"Content-Type": "text/plain"}).status_code == 403
    assert c.post("/api/acesso/passkey/desafio-login", json={}, headers={"Origin": "https://outro.site"}).status_code == 403


# ---------- configuração ----------


@pytest.mark.parametrize("texto, esperado", [("", ""), ("  ", ""), (ORIGEM, ORIGEM), (ORIGEM + "/", ORIGEM),
                                             ("http://localhost:8765", "http://localhost:8765"), ("http://127.0.0.1", "http://127.0.0.1")])  # fmt: skip
def test_origem_valida(texto, esperado):
    assert Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), passkey_origem=texto).passkey_origem == esperado


@pytest.mark.parametrize("texto", ["http://painel.exemplo.ts.net", "painel.exemplo.ts.net", "https://", ORIGEM + "/painel",
                                   ORIGEM + "?a=1", ORIGEM + "#x", "https://user@painel.exemplo.ts.net", "ftp://x.y"])  # fmt: skip
def test_origem_invalida(texto):
    with pytest.raises((ConfiguracaoInvalida, ValueError)):
        Configuracao(_env_file=None, pasta_dados=Path("C:/dados_falsos_agente"), passkey_origem=texto)
