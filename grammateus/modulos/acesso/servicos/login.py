"""Regra do login: configurar o acesso, entrar (senha + código), validar e encerrar sessões.

'agora' (hora local) e 'epoch' (segundos UTC, para o TOTP) são sempre parâmetros. Quem chama dá o commit
nas funções que só alteram; 'entrar' grava o resultado (falha ou sucesso) porque a contagem de falhas
precisa valer mesmo quando o login é recusado.
"""

import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from grammateus.modulos.acesso.modelos import AcessoSessao, AcessoUsuario
from grammateus.modulos.acesso.servicos import senha_e_totp
from grammateus.nucleo.erros import ErroDeNegocio

HORAS_DA_SESSAO = 12
MAX_SESSOES = 10
FALHAS_ANTES_DO_BLOQUEIO = 5
BLOQUEIO_BASE_SEGUNDOS = 30
BLOQUEIO_MAXIMO_SEGUNDOS = 3600
TAMANHO_DO_CODIGO = senha_e_totp.DIGITOS_TOTP


class AcessoJaConfigurado(ErroDeNegocio):
    """Já existe um acesso configurado."""


class AcessoNaoConfigurado(ErroDeNegocio):
    """Ainda não há acesso configurado (o painel fica fechado)."""


class CredenciaisInvalidas(ErroDeNegocio):
    """Senha ou código errados (a mensagem não diz qual)."""


class AcessoBloqueado(ErroDeNegocio):
    """Falhas demais: o login fica fechado por um tempo."""

    def __init__(self, segundos: int) -> None:
        super().__init__(f"Muitas tentativas. Tente de novo em {segundos} segundos.")
        self.segundos = segundos


def _usuario(sessao: Session) -> AcessoUsuario | None:
    return sessao.scalar(select(AcessoUsuario).where(AcessoUsuario.id == 1))


def configurado(sessao: Session) -> bool:
    """Há um acesso configurado?"""
    return _usuario(sessao) is not None


def configurar(sessao: Session, senha: str, segredo: str, codigo: str, agora: datetime, epoch: float) -> None:
    """Cria o acesso. Só vale se o 'codigo' do app autenticador conferir (prova que o 2FA foi cadastrado)."""
    if configurado(sessao):
        raise AcessoJaConfigurado("O acesso já está configurado. Para trocar, use scripts.redefinir_acesso.")
    senha_e_totp.conferir_senha_nova(senha)
    passo = senha_e_totp.verificar_totp(segredo, codigo, epoch, 0)
    if passo is None:
        raise CredenciaisInvalidas("O código do app autenticador não confere. Confira o segredo e a hora do celular.")
    sessao.add(
        AcessoUsuario(
            id=1,
            senha_hash=senha_e_totp.hash_senha(senha),
            totp_segredo=segredo,
            totp_ultimo_passo=passo,  # o código usado no cadastro não serve para entrar
            criado_em=agora,
        )
    )


def redefinir(sessao: Session) -> None:
    """Apaga o acesso e todas as sessões (comando local do dono). Depois, configurar de novo."""
    sessao.execute(delete(AcessoSessao))
    sessao.execute(delete(AcessoUsuario))


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _segundos_de_bloqueio(falhas: int) -> int:
    excesso = falhas - FALHAS_ANTES_DO_BLOQUEIO
    return min(BLOQUEIO_MAXIMO_SEGUNDOS, BLOQUEIO_BASE_SEGUNDOS * 2 ** max(0, excesso))


def entrar(sessao: Session, senha: str, codigo: str, agora: datetime, epoch: float) -> str:
    """Confere senha E código. Devolve o token da sessão (vai no cookie). Grava o resultado (commit)."""
    usuario = _usuario(sessao)
    if usuario is None:
        raise AcessoNaoConfigurado("O acesso ainda não foi configurado.")
    if usuario.bloqueado_ate is not None and usuario.bloqueado_ate > agora:
        raise AcessoBloqueado(max(1, int((usuario.bloqueado_ate - agora).total_seconds()) + 1))
    senha_ok = senha_e_totp.verificar_senha(senha, usuario.senha_hash)
    passo = senha_e_totp.verificar_totp(usuario.totp_segredo, codigo, epoch, usuario.totp_ultimo_passo)
    if not senha_ok or passo is None:  # as duas conferências já rodaram: o tempo não diz qual errou
        usuario.falhas += 1
        if usuario.falhas >= FALHAS_ANTES_DO_BLOQUEIO:
            usuario.bloqueado_ate = agora + timedelta(seconds=_segundos_de_bloqueio(usuario.falhas))
        sessao.commit()
        raise CredenciaisInvalidas("Credenciais inválidas.")
    usuario.falhas = 0
    usuario.bloqueado_ate = None
    usuario.totp_ultimo_passo = passo
    token = secrets.token_urlsafe(32)
    sessao.execute(delete(AcessoSessao).where(AcessoSessao.expira_em <= agora))
    excedentes = sessao.scalars(
        select(AcessoSessao).order_by(AcessoSessao.criada_em.desc(), AcessoSessao.id.desc()).offset(MAX_SESSOES - 1)
    ).all()
    for velha in excedentes:  # no máximo MAX_SESSOES abertas: a mais antiga cai
        sessao.delete(velha)
    sessao.add(
        AcessoSessao(token_hash=_hash_token(token), criada_em=agora, expira_em=agora + timedelta(hours=HORAS_DA_SESSAO))
    )
    sessao.commit()
    return token


def validar_sessao(sessao: Session, token: str | None, agora: datetime) -> bool:
    """O token do cookie corresponde a uma sessão ainda válida?"""
    if not token:
        return False
    achada = sessao.scalar(select(AcessoSessao).where(AcessoSessao.token_hash == _hash_token(token)))
    return achada is not None and achada.expira_em > agora


def sair(sessao: Session, token: str | None) -> None:
    """Encerra a sessão deste navegador."""
    if token:
        sessao.execute(delete(AcessoSessao).where(AcessoSessao.token_hash == _hash_token(token)))


def sair_de_todas(sessao: Session) -> int:
    """Encerra todas as sessões. Devolve quantas havia."""
    quantas = sessao.scalar(select(func.count()).select_from(AcessoSessao))
    sessao.execute(delete(AcessoSessao))
    return int(quantas)
