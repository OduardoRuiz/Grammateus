"""Senha com hash forte (scrypt) e código de 6 dígitos do app autenticador (TOTP, RFC 6238).

Só biblioteca padrão. Nada aqui registra senha, segredo ou código em log.
"""

import base64
import hashlib
import hmac
import os
import secrets
import struct

MIN_SENHA = 12
MAX_SENHA = 200
SCRYPT_N_LOG2 = 14  # 16 MiB de memória: cabe folgado na caixa de ~970 MB
SCRYPT_R = 8
SCRYPT_P = 1
PASSO_TOTP = 30  # segundos
DIGITOS_TOTP = 6
JANELA_TOTP = 1  # aceita o passo anterior e o seguinte (relógios um pouco fora)


class SenhaFraca(Exception):
    """A senha não cumpre o mínimo."""


def _b64(dados: bytes) -> str:
    return base64.b64encode(dados).decode()


def conferir_senha_nova(senha: str) -> None:
    """Mínimo de 12 caracteres (e um teto para não gastar CPU com texto gigante)."""
    if len(senha) < MIN_SENHA:
        raise SenhaFraca(f"A senha precisa ter pelo menos {MIN_SENHA} caracteres.")
    if len(senha) > MAX_SENHA:
        raise SenhaFraca(f"A senha pode ter no máximo {MAX_SENHA} caracteres.")


def hash_senha(senha: str) -> str:
    """Gera 'scrypt$N$r$p$sal$hash' (os parâmetros ficam junto, para poder subir depois)."""
    conferir_senha_nova(senha)
    sal = os.urandom(16)
    h = hashlib.scrypt(senha.encode(), salt=sal, n=2**SCRYPT_N_LOG2, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N_LOG2}${SCRYPT_R}${SCRYPT_P}${_b64(sal)}${_b64(h)}"


def verificar_senha(senha: str, guardado: str) -> bool:
    """Compara em tempo constante. Hash malformado ou senha absurda: False (nunca levanta)."""
    try:
        formato, n_log2, r, p, sal, esperado = guardado.split("$")
        if formato != "scrypt" or len(senha) > MAX_SENHA:
            return False
        h = hashlib.scrypt(
            senha.encode(), salt=base64.b64decode(sal), n=2 ** int(n_log2), r=int(r), p=int(p), dklen=32
        )
        return hmac.compare_digest(h, base64.b64decode(esperado))
    except (ValueError, TypeError):
        return False


def gerar_segredo_totp() -> str:
    """Segredo de 20 bytes em base32 (32 letras), como os apps autenticadores esperam."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def codigo_totp(segredo: str, passo: int) -> str:
    """O código de 6 dígitos de um passo de 30 s (HMAC-SHA1, como Google Authenticator e Aegis)."""
    chave = base64.b32decode(segredo, casefold=True)
    h = hmac.new(chave, struct.pack(">Q", passo), "sha1").digest()
    deslocamento = h[-1] & 0x0F
    numero = (struct.unpack(">I", h[deslocamento : deslocamento + 4])[0] & 0x7FFFFFFF) % 10**DIGITOS_TOTP
    return f"{numero:0{DIGITOS_TOTP}d}"


def verificar_totp(segredo: str, codigo: str, epoch: float, ultimo_passo: int) -> int | None:
    """Devolve o passo aceito, ou None. Um passo já usado (ou mais antigo) nunca vale de novo."""
    atual = int(epoch // PASSO_TOTP)
    aceito = None
    for passo in range(atual - JANELA_TOTP, atual + JANELA_TOTP + 1):
        confere = hmac.compare_digest(codigo_totp(segredo, passo), codigo)  # testa todos (tempo constante)
        if confere and passo > ultimo_passo:
            aceito = passo
    return aceito


def uri_otpauth(segredo: str, conta: str = "dono", emissor: str = "Grammateus") -> str:
    """Endereço otpauth:// (alguns apps aceitam colar; o segredo em texto também serve)."""
    return f"otpauth://totp/{emissor}:{conta}?secret={segredo}&issuer={emissor}&digits={DIGITOS_TOTP}&period={PASSO_TOTP}"
