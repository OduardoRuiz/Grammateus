"""Porta de entrada do painel: login (senha + código do app autenticador) e proteção das rotas.

Com `exigir=True` (o modo normal), tudo fica fechado sem uma sessão válida (cookie HttpOnly,
SameSite=Strict, 12 horas). Sem acesso configurado, nada abre (falha fechada). Também recusa pedido
que GRAVA (POST etc.) vindo de outro site ou fora do formato JSON. Nada aqui registra senha, código
ou token em log.
"""

from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import sessionmaker

from grammateus.modulos.acesso.servicos import login, passkey
from grammateus.nucleo.erros import ErroDeNegocio

COOKIE = "grammateus_sessao"
SEGUNDOS_DA_SESSAO = login.HORAS_DA_SESSAO * 3600
PUBLICOS = frozenset(
    {
        "/entrar",
        "/api/acesso/estado",
        "/api/acesso/entrar",
        "/api/acesso/passkey/desafio-login",
        "/api/acesso/passkey/entrar",
        "/estaticos/entrar.js",
        "/estaticos/painel.css",
        "/estaticos/logo.svg",
    }
)
METODOS_DE_LEITURA = frozenset({"GET", "HEAD", "OPTIONS"})
CORPO_BINARIO = frozenset({"/api/upload/previa"})  # o envio de arquivo vai como application/octet-stream
ORIGENS_ACEITAS = frozenset({"same-origin", "none"})


class EntradaLogin(BaseModel):
    """O que o formulário de entrada manda."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    senha: str = Field(min_length=1, max_length=login.senha_e_totp.MAX_SENHA)
    codigo: str = Field(pattern=r"^\d{6}$")


class _Texto64(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class EntradaPasskeyLogin(_Texto64):
    """O que o navegador devolve ao entrar com Face ID (tudo em base64url)."""

    id: str = Field(min_length=1, max_length=400)
    dados_do_autenticador: str = Field(min_length=1, max_length=passkey.MAX_TAMANHO)
    dados_do_cliente: str = Field(min_length=1, max_length=passkey.MAX_TAMANHO)
    assinatura: str = Field(min_length=1, max_length=passkey.MAX_TAMANHO)


class EntradaPasskeyRegistro(_Texto64):
    """O que o navegador devolve ao cadastrar a passkey."""

    apelido: str = Field(min_length=1, max_length=80)
    dados_do_cliente: str = Field(min_length=1, max_length=passkey.MAX_TAMANHO)
    atestacao: str = Field(min_length=1, max_length=passkey.MAX_TAMANHO)
    confirmado: Literal[True]


class ReferenciaDePasskey(_Texto64):
    id: int = Field(ge=1)
    confirmado: Literal[True]


class EntradaVazia(BaseModel):
    """Corpo sem campos (ex.: sair)."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def pedido_suspeito(requisicao: Request, hosts: list[str]) -> bool:
    """Um pedido que GRAVA só vale se vier da própria página: JSON (ou binário no envio de arquivo), origem conhecida, mesmo site."""
    if requisicao.method in METODOS_DE_LEITURA:
        return False
    tipo = requisicao.headers.get("content-type", "").lower()
    if not tipo.startswith("application/json") and not (
        requisicao.url.path in CORPO_BINARIO and tipo.startswith("application/octet-stream")
    ):
        return True
    origem = requisicao.headers.get("origin")
    if origem is not None and (urlsplit(origem).hostname or "") not in hosts:
        return True
    site = requisicao.headers.get("sec-fetch-site")
    return site is not None and site not in ORIGENS_ACEITAS


def instalar_acesso(
    app: FastAPI,
    fabrica: sessionmaker,
    hosts: list[str],
    pasta_estaticos: Any,
    agora: Callable[[], datetime],
    epoch: Callable[[], float],
    exigir: bool,
    passkey_origem: str = "",
) -> None:
    """Registra as rotas de login e o guarda. Deve ser chamado ANTES dos outros middlewares."""
    desafios = passkey.Desafios()
    partes = urlsplit(passkey_origem) if passkey_origem else None
    site = passkey.Site(passkey_origem, partes.hostname or "") if partes else None

    def site_ou_erro() -> passkey.Site:
        if site is None:
            raise passkey.PasskeyIndisponivel("A passkey está desligada (falta PASSKEY_ORIGEM no .env).")
        return site

    def autenticado(requisicao: Request) -> bool:
        with fabrica() as sessao:
            return login.validar_sessao(sessao, requisicao.cookies.get(COOKIE), agora())

    def segura(requisicao: Request) -> bool:
        return requisicao.url.scheme == "https" or requisicao.headers.get("x-forwarded-proto") == "https"

    @app.middleware("http")
    async def guarda(requisicao: Request, proximo: Callable) -> Response:
        if pedido_suspeito(requisicao, hosts):
            return JSONResponse({"erro": "pedido recusado"}, status_code=403)
        if exigir and requisicao.url.path not in PUBLICOS and not autenticado(requisicao):
            if requisicao.url.path == "/":
                return RedirectResponse("/entrar", status_code=303)
            return JSONResponse({"erro": "não autenticado"}, status_code=401)
        return await proximo(requisicao)

    @app.get("/entrar", include_in_schema=False)
    def pagina_de_entrada() -> FileResponse:
        return FileResponse(pasta_estaticos / "entrar.html")

    @app.get("/api/acesso/estado")
    def estado(requisicao: Request) -> dict[str, bool]:
        with fabrica() as sessao:
            return {
                "exigido": exigir,
                "passkey": site is not None and bool(login.listar_passkeys(sessao)),
                "configurado": login.configurado(sessao),
                "autenticado": (not exigir) or login.validar_sessao(sessao, requisicao.cookies.get(COOKIE), agora()),
            }

    @app.exception_handler(ErroDeNegocio)
    async def erro_de_negocio(_: Request, erro: ErroDeNegocio) -> JSONResponse:
        """Erro com nome (as mensagens nunca trazem dados): vira JSON com o status certo (padrão 422)."""
        if isinstance(erro, login.AcessoBloqueado):
            return JSONResponse({"erro": str(erro), "segundos": erro.segundos}, status_code=429)
        if isinstance(erro, login.CredenciaisInvalidas):
            return JSONResponse({"erro": "Credenciais inválidas."}, status_code=401)
        if isinstance(erro, login.AcessoNaoConfigurado):
            return JSONResponse({"erro": str(erro)}, status_code=503)
        return JSONResponse({"erro": str(erro)}, status_code=getattr(erro, "status_http", 422))

    @app.post("/api/acesso/entrar")
    def entrar(entrada: EntradaLogin, requisicao: Request) -> JSONResponse:
        with fabrica() as sessao:
            token = login.entrar(sessao, entrada.senha, entrada.codigo, agora(), epoch())
        resposta = JSONResponse({"ok": True})
        resposta.set_cookie(
            COOKIE, token, max_age=SEGUNDOS_DA_SESSAO, httponly=True, samesite="strict", secure=segura(requisicao), path="/"
        )
        return resposta

    @app.post("/api/acesso/sair")
    def sair(_: EntradaVazia, requisicao: Request) -> JSONResponse:
        with fabrica() as sessao:
            login.sair(sessao, requisicao.cookies.get(COOKIE))
            sessao.commit()
        resposta = JSONResponse({"ok": True})
        resposta.delete_cookie(COOKIE, path="/")
        return resposta

    @app.post("/api/acesso/sair-de-todas")
    def sair_de_todas(_: EntradaVazia) -> JSONResponse:
        with fabrica() as sessao:
            quantas = login.sair_de_todas(sessao)
            sessao.commit()
        resposta = JSONResponse({"encerradas": quantas})
        resposta.delete_cookie(COOKIE, path="/")
        return resposta

    # ---- passkey (Face ID) ----

    def cookie_de_sessao(resposta: JSONResponse, token: str, requisicao: Request) -> JSONResponse:
        resposta.set_cookie(
            COOKIE, token, max_age=SEGUNDOS_DA_SESSAO, httponly=True, samesite="strict", secure=segura(requisicao), path="/"
        )
        return resposta

    @app.post("/api/acesso/passkey/desafio-login")
    def desafio_de_login(_: EntradaVazia) -> dict[str, Any]:
        """Um desafio de uso único para o navegador pedir o Face ID (sem lista de credenciais: o iPhone escolhe)."""
        alvo = site_ou_erro()
        return {"desafio": desafios.emitir("login", agora()), "rp_id": alvo.rp_id}

    @app.post("/api/acesso/passkey/entrar")
    def entrar_com_passkey(entrada: EntradaPasskeyLogin, requisicao: Request) -> JSONResponse:
        alvo = site_ou_erro()
        try:
            cliente, auth, assinatura = (
                passkey.desb64u(entrada.dados_do_cliente),
                passkey.desb64u(entrada.dados_do_autenticador),
                passkey.desb64u(entrada.assinatura),
            )
        except passkey.PasskeyInvalida:
            raise login.CredenciaisInvalidas("Credenciais inválidas.") from None
        with fabrica() as sessao:
            token = login.entrar_com_passkey(sessao, desafios, alvo, entrada.id, cliente, auth, assinatura, agora())
        return cookie_de_sessao(JSONResponse({"ok": True}), token, requisicao)

    @app.post("/api/acesso/passkey/desafio-registro")
    def desafio_de_registro(_: EntradaVazia) -> dict[str, Any]:
        """Desafio para cadastrar um aparelho (só logado). Lista os já cadastrados para o iPhone não repetir."""
        alvo = site_ou_erro()
        with fabrica() as sessao:
            existentes = [p.credencial_id for p in login.listar_passkeys(sessao)]
        return {
            "desafio": desafios.emitir("registro", agora()),
            "rp_id": alvo.rp_id,
            "usuario_id": passkey.b64u(b"dono"),
            "ja_cadastradas": existentes,
        }

    @app.post("/api/acesso/passkey/registrar")
    def registrar_passkey(entrada: EntradaPasskeyRegistro) -> dict[str, bool]:
        alvo = site_ou_erro()
        cliente, atestacao = passkey.desb64u(entrada.dados_do_cliente), passkey.desb64u(entrada.atestacao)
        with fabrica() as sessao:
            try:
                login.registrar_passkey(sessao, desafios, alvo, entrada.apelido, cliente, atestacao, agora())
                sessao.commit()
            except ErroDeNegocio:
                sessao.rollback()
                raise
        return {"ok": True}

    @app.get("/api/acesso/passkeys")
    def listar_passkeys() -> dict[str, Any]:
        with fabrica() as sessao:
            return {
                "ligada": site is not None,
                "passkeys": [
                    {"id": p.id, "apelido": p.apelido, "criada_em": p.criada_em.isoformat(timespec="minutes")}
                    for p in login.listar_passkeys(sessao)
                ],
            }

    @app.post("/api/acesso/passkey/apagar")
    def apagar_passkey(entrada: ReferenciaDePasskey) -> dict[str, bool]:
        with fabrica() as sessao:
            login.apagar_passkey(sessao, entrada.id)
            sessao.commit()
        return {"ok": True}
