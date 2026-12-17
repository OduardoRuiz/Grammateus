"""Formatos validados (Pydantic) do módulo de contratos, inclusive o que vem do LLM."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MULTA_NENHUMA = "nenhuma"
MULTA_FIXA = "valor_fixo"
MULTA_PERCENTUAL = "percentual_do_restante"


class Carencia(BaseModel):
    """Prazo de carência de um tipo de procedimento, contado em dias a partir do início."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    procedimento: str = Field(min_length=2, max_length=120)
    dias: int = Field(ge=0, le=3650)


class Ficha(BaseModel):
    """Os dados do contrato que viram cálculo. É extraída por IA e REVISADA pelo dono à mão."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    inicio: date
    vigencia_meses: int | None = Field(default=None, ge=1, le=600, description="Meses de vigência; vazio se indeterminada")
    mensalidade_centavos: int | None = Field(default=None, ge=0)
    multa_tipo: Literal["nenhuma", "valor_fixo", "percentual_do_restante"] = MULTA_NENHUMA
    multa_valor_centavos: int | None = Field(default=None, ge=0, description="Para valor_fixo")
    multa_percentual: int | None = Field(
        default=None, ge=0, le=100, description="Para percentual_do_restante: % das mensalidades que faltam"
    )
    aviso_previo_dias: int = Field(default=0, ge=0, le=365)
    carencias: list[Carencia] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def _multa_coerente(self) -> "Ficha":
        """Cada tipo de multa exige os campos que ele usa."""
        if self.multa_tipo == MULTA_FIXA and self.multa_valor_centavos is None:
            raise ValueError("multa_valor_centavos é obrigatório quando multa_tipo é valor_fixo")
        if self.multa_tipo == MULTA_PERCENTUAL and (
            self.multa_percentual is None or self.mensalidade_centavos is None or self.vigencia_meses is None
        ):
            raise ValueError(
                "percentual_do_restante exige multa_percentual, mensalidade_centavos e vigencia_meses"
            )
        return self


class ResultadoCarencia(BaseModel):
    """Resposta de carencia_cumprida."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    procedimento: str
    prazo_dias: int
    cumprida: bool
    liberada_em: date
    dias_que_faltam: int


class ResultadoCancelamento(BaseModel):
    """Resposta de custo_cancelamento. Tudo em centavos; 'passos' explica a conta."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    multa_centavos: int
    aviso_previo_centavos: int
    total_centavos: int
    meses_restantes: int | None
    fora_da_vigencia: bool
    passos: list[str]


class ResultadoImportacaoContrato(BaseModel):
    """O que a importação devolve (só contagens e o apelido)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    apelido: str
    trechos: int
    com_embeddings: bool
