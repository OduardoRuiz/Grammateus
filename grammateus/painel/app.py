"""Painel SÓ DE LEITURA: entrega os números do módulo financeiro em JSON e serve a página.

Reaproveita as mesmas ferramentas da IA (assim o painel e o chat mostram sempre os mesmos
números), num registro que NÃO tem as ferramentas que gravam. Escuta só em 127.0.0.1 (quem
abre para o celular é o `tailscale serve`) e só aceita os nomes de host permitidos.
"""

from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import sessionmaker
from starlette.middleware.trustedhost import TrustedHostMiddleware

from grammateus.modulos.financeiro.ferramentas import FERRAMENTAS
from grammateus.modulos.financeiro.servicos.consultas import meses_com_dados, periodo_do_mes
from grammateus.modulos.financeiro.servicos.orcamento import LimiteNaoDefinido
from grammateus.nucleo.config import Configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import RegistroFerramentas

PASTA_ESTATICOS = Path(__file__).parent / "estaticos"
HOSTS_LOCAIS = ("localhost", "127.0.0.1")
ITENS_NAS_LISTAS = 8
CABECALHOS_DE_SEGURANCA = {
    # nada de fora da própria página: sem CDN, sem fonte externa, sem script embutido
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",  # dado financeiro não fica guardado no navegador
}
MesConsulta = Annotated[
    str | None, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="Mês no formato AAAA-MM")
]


def _registro_so_leitura() -> RegistroFerramentas:
    """Um registro com as ferramentas que apenas leem (a que grava nem existe aqui)."""
    registro = RegistroFerramentas()
    for ferramenta in FERRAMENTAS:
        if not ferramenta.grava:
            registro.registrar(ferramenta)
    return registro


def _mes_de(dia: date) -> str:
    return f"{dia.year:04d}-{dia.month:02d}"


def _faixa_do_mes(mes: str) -> dict[str, str]:
    periodo = periodo_do_mes(int(mes[:4]), int(mes[5:]))
    return {"inicio": periodo.inicio.isoformat(), "fim": periodo.fim.isoformat()}


def _mentor(registro: RegistroFerramentas, contexto: Contexto) -> dict[str, Any]:
    """O 'quanto posso gastar', ou o motivo de não estar disponível."""
    try:
        return {"disponivel": True, **registro.executar("quanto_posso_gastar", {}, contexto)}
    except LimiteNaoDefinido:
        return {"disponivel": False, "motivo": "Defina LIMITE_MENSAL no .env para ver o mentor."}


def _visao_do_mes(registro: RegistroFerramentas, contexto: Contexto, mes: str) -> dict[str, Any]:
    """Tudo o que a tela mostra de um mês. O mentor e os fixos só existem para o mês de hoje."""
    faixa = _faixa_do_mes(mes)
    mes_atual = mes == _mes_de(contexto.hoje)
    executar = registro.executar
    return {
        "hoje": contexto.hoje.isoformat(),
        "mes": mes,
        "e_mes_atual": mes_atual,
        "resumo": executar("total_do_mes", {"mes": mes}, contexto),
        "categorias": executar("gastos_por_categoria", faixa, contexto),
        "comparacao": executar("comparar_com_meses_anteriores", {"mes": mes}, contexto),
        "maiores_gastos": executar("maiores_gastos", {**faixa, "limite": ITENS_NAS_LISTAS}, contexto),
        "com_quem": executar("com_quem_mais_gastei", {**faixa, "limite": ITENS_NAS_LISTAS}, contexto),
        "por_dia": executar("gastos_por_dia", faixa, contexto),
        "limite_centavos": contexto.config.limite_mensal_centavos,
        "mentor": _mentor(registro, contexto) if mes_atual else None,
        "fixos": executar("gastos_fixos", {}, contexto) if mes_atual else None,
    }


def criar_app(
    config: Configuracao,
    fabrica: sessionmaker,
    hoje: Callable[[], date] = date.today,
    hosts_extras: list[str] | None = None,
) -> FastAPI:
    """Monta o painel. 'hoje' é injetado (os testes fixam a data)."""
    app = FastAPI(title="Grammateus", docs_url=None, redoc_url=None, openapi_url=None)
    registro = _registro_so_leitura()
    permitidos = [*HOSTS_LOCAIS, *config.hosts_do_painel, *(hosts_extras or [])]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=permitidos)

    @app.middleware("http")
    async def cabecalhos(requisicao: Request, proximo: Callable) -> Any:
        resposta = await proximo(requisicao)
        resposta.headers.update(CABECALHOS_DE_SEGURANCA)
        return resposta

    @app.exception_handler(RequestValidationError)
    async def parametro_invalido(_: Request, erro: RequestValidationError) -> JSONResponse:
        """Diz QUAL parâmetro está errado, sem repetir o valor recebido."""
        campos = sorted({str(e["loc"][-1]) for e in erro.errors()})
        return JSONResponse({"erro": "parâmetro inválido", "campos": campos}, status_code=422)

    def contexto_da_requisicao() -> Iterator[Contexto]:
        with fabrica() as sessao:
            yield Contexto(sessao=sessao, hoje=hoje(), config=config)

    Ctx = Annotated[Contexto, Depends(contexto_da_requisicao)]

    @app.get("/api/mes")
    def api_mes(contexto: Ctx, mes: MesConsulta = None) -> dict[str, Any]:
        """A visão completa de um mês (o de hoje, se 'mes' não vier)."""
        return _visao_do_mes(registro, contexto, mes or _mes_de(contexto.hoje))

    @app.get("/api/historico")
    def api_historico(contexto: Ctx) -> dict[str, Any]:
        """Quanto saiu e entrou em cada mês que tem dados (mais o mês de hoje)."""
        meses = sorted({*meses_com_dados(contexto.sessao), _mes_de(contexto.hoje)})
        itens = []
        for mes in meses:
            resumo = registro.executar("total_do_mes", {"mes": mes}, contexto)
            itens.append({"mes": mes, "saiu_total": resumo["saiu_total"], "entradas": resumo["entradas"]})
        return {"hoje": contexto.hoje.isoformat(), "meses": itens}

    @app.get("/", include_in_schema=False)
    def pagina() -> FileResponse:
        return FileResponse(PASTA_ESTATICOS / "index.html")

    app.mount("/estaticos", StaticFiles(directory=PASTA_ESTATICOS), name="estaticos")
    return app
