"""Passkey (WebAuthn): entrar com Face ID / Touch ID, só com a biblioteca `cryptography` que já temos.

Aceita só ES256 (ECDSA P-256), que é o que o iPhone usa. Exige verificação do usuário (o Face ID de fato),
confere o endereço do site (origem e rpId), o desafio de uso único e o contador. NÃO confere a 'atestação'
(quem fabricou o aparelho): é um painel de um dono só, então basta provar que a chave é a que ele cadastrou.
Nada aqui grava o desafio no disco: ele vive na memória, por poucos minutos, e vale uma vez.
"""

import base64
import hashlib
import json
import secrets
import struct
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from grammateus.nucleo.erros import ErroDeNegocio

VALIDADE_DO_DESAFIO = timedelta(minutes=5)
MAX_DESAFIOS = 10
MAX_PASSKEYS = 10
MAX_TAMANHO = 8192  # teto de qualquer coisa que o navegador manda
PROFUNDIDADE_MAXIMA = 6
MAX_ITENS = 64
FLAG_PRESENTE = 0x01
FLAG_VERIFICADO = 0x04
FLAG_CREDENCIAL = 0x40
ES256 = -7
CURVA_P256 = 1
CHAVE_EC2 = 2


class PasskeyInvalida(ErroDeNegocio):
    """A passkey não passou na conferência (a mensagem nunca diz o motivo exato)."""


class PasskeyIndisponivel(ErroDeNegocio):
    """Passkey não está ligada (falta PASSKEY_ORIGEM no .env)."""

    status_http = 503


def b64u(dados: bytes) -> str:
    """base64 'url safe' sem o preenchimento '=' (formato do WebAuthn)."""
    return base64.urlsafe_b64encode(dados).rstrip(b"=").decode()


def desb64u(texto: str) -> bytes:
    """Inverso de `b64u`. Texto mal formado vira PasskeyInvalida."""
    if not isinstance(texto, str) or len(texto) > MAX_TAMANHO:
        raise PasskeyInvalida("Passkey recusada.")
    try:
        return base64.b64decode(texto + "=" * (-len(texto) % 4), altchars=b"-_", validate=True)
    except ValueError:
        raise PasskeyInvalida("Passkey recusada.") from None


# ---------------- CBOR mínimo (só o que o WebAuthn usa) ----------------


def _cbor(dados: bytes, pos: int, nivel: int) -> tuple[Any, int]:
    """Lê um item CBOR em `pos`. Devolve (valor, próxima posição). Recusa o que o WebAuthn não usa."""
    if nivel > PROFUNDIDADE_MAXIMA or pos >= len(dados):
        raise PasskeyInvalida("Passkey recusada.")
    inicial = dados[pos]
    tipo, info = inicial >> 5, inicial & 0x1F
    pos += 1
    if info < 24:
        valor = info
    elif info in (24, 25, 26, 27):
        tamanho = 1 << (info - 24)
        if pos + tamanho > len(dados):
            raise PasskeyInvalida("Passkey recusada.")
        valor = int.from_bytes(dados[pos : pos + tamanho], "big")
        pos += tamanho
    else:  # 28-30 reservados, 31 = tamanho indefinido: não usamos
        raise PasskeyInvalida("Passkey recusada.")
    if tipo == 0:
        return valor, pos
    if tipo == 1:
        return -1 - valor, pos
    if tipo in (2, 3):
        if pos + valor > len(dados):
            raise PasskeyInvalida("Passkey recusada.")
        bruto = dados[pos : pos + valor]
        try:
            return (bruto if tipo == 2 else bruto.decode()), pos + valor
        except UnicodeDecodeError:
            raise PasskeyInvalida("Passkey recusada.") from None
    if tipo == 4:
        if valor > MAX_ITENS:
            raise PasskeyInvalida("Passkey recusada.")
        itens = []
        for _ in range(valor):
            item, pos = _cbor(dados, pos, nivel + 1)
            itens.append(item)
        return itens, pos
    if tipo == 5:
        if valor > MAX_ITENS:
            raise PasskeyInvalida("Passkey recusada.")
        mapa: dict[Any, Any] = {}
        for _ in range(valor):
            chave, pos = _cbor(dados, pos, nivel + 1)
            item, pos = _cbor(dados, pos, nivel + 1)
            if not isinstance(chave, (int, str)) or chave in mapa:
                raise PasskeyInvalida("Passkey recusada.")
            mapa[chave] = item
        return mapa, pos
    if tipo == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], pos
    raise PasskeyInvalida("Passkey recusada.")  # etiquetas (6), decimais, etc.


def cbor_ler(dados: bytes, pos: int = 0) -> tuple[Any, int]:
    """Lê um item CBOR de `dados` a partir de `pos`."""
    if len(dados) > MAX_TAMANHO:
        raise PasskeyInvalida("Passkey recusada.")
    return _cbor(dados, pos, 0)


# ---------------- desafios (memória, uso único) ----------------


class Desafios:
    """Desafios emitidos e ainda não usados. Vale uma vez, por 5 minutos, e há um teto de pendentes."""

    def __init__(self) -> None:
        self._pendentes: dict[str, tuple[str, datetime]] = {}

    def emitir(self, finalidade: str, agora: datetime) -> str:
        """Cria um desafio novo (base64url) para 'registro' ou 'login'."""
        self._limpar(agora)
        while len(self._pendentes) >= MAX_DESAFIOS:  # o mais antigo cai
            del self._pendentes[next(iter(self._pendentes))]
        desafio = b64u(secrets.token_bytes(32))
        self._pendentes[desafio] = (finalidade, agora + VALIDADE_DO_DESAFIO)
        return desafio

    def usar(self, desafio: str, finalidade: str, agora: datetime) -> bool:
        """Gasta o desafio. Falso se não existe, é de outra finalidade ou venceu."""
        self._limpar(agora)
        achado = self._pendentes.pop(desafio, None)
        return achado is not None and achado[0] == finalidade

    def _limpar(self, agora: datetime) -> None:
        for chave in [c for c, (_, validade) in self._pendentes.items() if validade <= agora]:
            del self._pendentes[chave]


# ---------------- conferências comuns ----------------


@dataclass(frozen=True)
class Site:
    """O endereço do painel: a origem (https://host) e o rpId (só o host)."""

    origem: str
    rp_id: str


def _dados_do_cliente(cliente_json: bytes, tipo: str, site: Site) -> str:
    """Confere o clientDataJSON (tipo, origem, sem cross-origin) e devolve o desafio que ele traz."""
    try:
        dados = json.loads(cliente_json)
    except (ValueError, UnicodeDecodeError):
        raise PasskeyInvalida("Passkey recusada.") from None
    if (
        not isinstance(dados, dict)
        or dados.get("type") != tipo
        or dados.get("origin") != site.origem
        or dados.get("crossOrigin") is True
        or not isinstance(dados.get("challenge"), str)
    ):
        raise PasskeyInvalida("Passkey recusada.")
    return dados["challenge"]


def _auth_data(auth: bytes, site: Site) -> tuple[int, int]:
    """Confere o início do authData (site certo, presença e verificação do usuário). Devolve (flags, contador)."""
    if len(auth) < 37 or auth[:32] != hashlib.sha256(site.rp_id.encode()).digest():
        raise PasskeyInvalida("Passkey recusada.")
    flags = auth[32]
    if not flags & FLAG_PRESENTE or not flags & FLAG_VERIFICADO:  # exige o Face ID de verdade
        raise PasskeyInvalida("Passkey recusada.")
    return flags, struct.unpack(">I", auth[33:37])[0]


def _chave_publica_cose(cose: Any) -> ec.EllipticCurvePublicKey:
    """Monta a chave pública a partir da chave COSE (só ES256 / P-256)."""
    if (
        not isinstance(cose, dict)
        or cose.get(1) != CHAVE_EC2
        or cose.get(3) != ES256
        or cose.get(-1) != CURVA_P256
        or not isinstance(cose.get(-2), bytes)
        or not isinstance(cose.get(-3), bytes)
        or len(cose[-2]) != 32
        or len(cose[-3]) != 32
    ):
        raise PasskeyInvalida("Passkey recusada.")
    try:
        numeros = ec.EllipticCurvePublicNumbers(
            int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-3], "big"), ec.SECP256R1()
        )
        return numeros.public_key()
    except ValueError:  # ponto fora da curva
        raise PasskeyInvalida("Passkey recusada.") from None


def chave_para_texto(chave: ec.EllipticCurvePublicKey) -> str:
    """A chave pública em base64url do DER."""
    return b64u(chave.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))


def chave_de_texto(texto: str) -> ec.EllipticCurvePublicKey:
    """Inverso de `chave_para_texto`."""
    chave = serialization.load_der_public_key(desb64u(texto))
    if not isinstance(chave, ec.EllipticCurvePublicKey):
        raise PasskeyInvalida("Passkey recusada.")
    return chave


# ---------------- registro ----------------


@dataclass(frozen=True)
class NovaPasskey:
    """O que sai de um registro conferido, pronto para gravar."""

    credencial_id: str
    chave_publica: str
    contador: int


def conferir_registro(
    desafios: Desafios, site: Site, cliente_json: bytes, atestacao: bytes, agora: datetime
) -> NovaPasskey:
    """Confere o que o aparelho mandou ao cadastrar. Não grava nada."""
    desafio = _dados_do_cliente(cliente_json, "webauthn.create", site)
    if not desafios.usar(desafio, "registro", agora):
        raise PasskeyInvalida("Passkey recusada.")
    objeto, fim = cbor_ler(atestacao)
    if fim != len(atestacao) or not isinstance(objeto, dict) or not isinstance(objeto.get("authData"), bytes):
        raise PasskeyInvalida("Passkey recusada.")
    auth = objeto["authData"]
    flags, contador = _auth_data(auth, site)
    if not flags & FLAG_CREDENCIAL or len(auth) < 55:
        raise PasskeyInvalida("Passkey recusada.")
    tamanho_id = struct.unpack(">H", auth[53:55])[0]
    if not 16 <= tamanho_id <= 256 or 55 + tamanho_id > len(auth):
        raise PasskeyInvalida("Passkey recusada.")
    credencial = auth[55 : 55 + tamanho_id]
    cose, _ = cbor_ler(auth, 55 + tamanho_id)  # o que vier depois (extensões) é ignorado
    return NovaPasskey(b64u(credencial), chave_para_texto(_chave_publica_cose(cose)), contador)


# ---------------- login ----------------


def conferir_login(
    desafios: Desafios,
    site: Site,
    chave: ec.EllipticCurvePublicKey,
    contador_guardado: int,
    cliente_json: bytes,
    auth: bytes,
    assinatura: bytes,
    agora: datetime,
) -> int:
    """Confere a assinatura do login. Devolve o contador novo (a gravar). Não grava nada."""
    desafio = _dados_do_cliente(cliente_json, "webauthn.get", site)
    if not desafios.usar(desafio, "login", agora):
        raise PasskeyInvalida("Passkey recusada.")
    _, contador = _auth_data(auth, site)
    if (contador or contador_guardado) and contador <= contador_guardado:  # aparelho clonado ou resposta repetida
        raise PasskeyInvalida("Passkey recusada.")
    try:
        chave.verify(assinatura, auth + hashlib.sha256(cliente_json).digest(), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise PasskeyInvalida("Passkey recusada.") from None
    return contador
