"""Ferramentas de contratos que a IA pode chamar. A IA fala pelo APELIDO do contrato (nunca id).

Cálculos só com ficha REVISADA pelo dono. A busca no texto sempre devolve a cláusula e lembra
que não substitui conferir o contrato.
"""

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from grammateus.modulos.contratos.modelos import Contrato  # noqa: F401 - garante a criação das tabelas
from grammateus.modulos.contratos.servicos import busca, calculos, fichas
from grammateus.modulos.financeiro.servicos.formato import formatar_reais
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import Ferramenta, RegistroFerramentas

RESSALVA = (
    "Resposta com base no texto do contrato já anonimizado e na ficha revisada. "
    "Não substitui conferir o contrato nem falar com a empresa."
)


class ArgsSemParametros(BaseModel):
    """Ferramenta sem argumentos."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class ArgsContrato(BaseModel):
    """Argumentos de custo_cancelamento e ficha_do_contrato: o apelido do contrato."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    contrato: str = Field(min_length=2, max_length=40, description="Apelido do contrato (ex.: plano_saude)")


class ArgsCarencia(ArgsContrato):
    """Argumentos de carencia_cumprida."""

    procedimento: str = Field(min_length=2, max_length=120, description="Procedimento (ex.: parto, consulta)")


class ArgsBuscarNoContrato(ArgsContrato):
    """Argumentos de buscar_no_contrato."""

    pergunta: str = Field(min_length=3, max_length=300)
    limite: int = Field(default=busca.LIMITE_PADRAO, ge=1, le=busca.LIMITE_MAXIMO)


_NUMERO_DA_CLAUSULA = re.compile(r"^\s*(cl[áa]usula|artigo|art\.|se[çc][ãa]o|cap[ií]tulo)\s*\d+(\.\d+)*", re.IGNORECASE)


def rotulo_da_clausula(titulo: str | None) -> str | None:
    """'Cláusula 8 - Da rescisão' -> 'Cláusula 8' (o que a IA precisa citar). Sem título: None."""
    if not titulo:
        return None
    achado = _NUMERO_DA_CLAUSULA.match(titulo)
    return achado.group(0).strip() if achado else titulo.strip()


def _dinheiro(centavos: int) -> dict[str, Any]:
    return {"centavos": centavos, "texto": formatar_reais(centavos)}


def _listar_contratos(contexto: Contexto, _args: ArgsSemParametros) -> dict[str, Any]:
    from sqlalchemy import select

    linhas = contexto.sessao.scalars(select(Contrato).order_by(Contrato.apelido)).all()
    return {
        "contratos": [
            {"apelido": c.apelido, "tipo": c.tipo, "ficha_revisada": c.ficha_revisada, "importado_em": c.importado_em.isoformat()}
            for c in linhas
        ]
    }


def _ficha_do_contrato(contexto: Contexto, args: ArgsContrato) -> dict[str, Any]:
    contrato, ficha = fichas.ficha_revisada(contexto.sessao, args.contrato)
    return {"contrato": contrato.apelido, "ficha": ficha.model_dump(mode="json"), "aviso": RESSALVA}


def _carencia_cumprida(contexto: Contexto, args: ArgsCarencia) -> dict[str, Any]:
    contrato, ficha = fichas.ficha_revisada(contexto.sessao, args.contrato)
    r = calculos.carencia_cumprida(ficha, args.procedimento, contexto.hoje)
    return {"contrato": contrato.apelido, **r.model_dump(mode="json"), "aviso": RESSALVA}


def _custo_cancelamento(contexto: Contexto, args: ArgsContrato) -> dict[str, Any]:
    contrato, ficha = fichas.ficha_revisada(contexto.sessao, args.contrato)
    r = calculos.custo_cancelamento(ficha, contexto.hoje)
    return {
        "contrato": contrato.apelido,
        "multa": _dinheiro(r.multa_centavos),
        "aviso_previo": _dinheiro(r.aviso_previo_centavos),
        "total": _dinheiro(r.total_centavos),
        "meses_restantes": r.meses_restantes,
        "fora_da_vigencia": r.fora_da_vigencia,
        "passos": r.passos,
        "aviso": RESSALVA,
    }


def _buscar_no_contrato(contexto: Contexto, args: ArgsBuscarNoContrato) -> dict[str, Any]:
    achados = busca.buscar(contexto.sessao, contexto.embeddings, args.contrato, args.pergunta, args.limite)
    return {
        "trechos": [
            {"clausula": a.clausula or "(sem título)", "texto": a.texto, "semelhanca": round(a.semelhanca, 3)} for a in achados
        ],
        "citar": sorted({r for a in achados if (r := rotulo_da_clausula(a.clausula))}),
        "como_responder": "Cite a cláusula de cada trecho usado. Se os trechos não responderem, diga que não achou.",
        "aviso": RESSALVA,
    }


FERRAMENTAS: tuple[Ferramenta, ...] = (
    Ferramenta(
        nome="listar_contratos",
        descricao="Lista os contratos guardados (apelido, tipo, se a ficha já foi revisada).",
        argumentos=ArgsSemParametros,
        funcao=_listar_contratos,
    ),
    Ferramenta(
        nome="ficha_do_contrato",
        descricao="Mostra a ficha revisada de um contrato (início, vigência, multa, aviso prévio, carências).",
        argumentos=ArgsContrato,
        funcao=_ficha_do_contrato,
    ),
    Ferramenta(
        nome="carencia_cumprida",
        descricao="Diz se a carência de um procedimento já foi cumprida hoje e quando libera.",
        argumentos=ArgsCarencia,
        funcao=_carencia_cumprida,
    ),
    Ferramenta(
        nome="custo_cancelamento",
        descricao="Quanto custaria cancelar o contrato hoje (multa e aviso prévio), com a conta explicada.",
        argumentos=ArgsContrato,
        funcao=_custo_cancelamento,
    ),
    Ferramenta(
        nome="buscar_no_contrato",
        descricao=(
            "Busca no texto do contrato os trechos que respondem uma pergunta aberta. "
            "Sempre cite a cláusula devolvida."
        ),
        argumentos=ArgsBuscarNoContrato,
        funcao=_buscar_no_contrato,
    ),
)


def registrar_ferramentas(registro: RegistroFerramentas) -> None:
    """Registra as ferramentas de contratos no registro do chat."""
    for ferramenta in FERRAMENTAS:
        registro.registrar(ferramenta)
