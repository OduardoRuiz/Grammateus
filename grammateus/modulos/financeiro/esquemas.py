"""Formatos validados (Pydantic) do que sai da leitura de um extrato."""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class TransacaoLida(BaseModel):
    """Um lançamento lido do arquivo, ainda com o texto original (não anonimizado)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    data: date
    valor_centavos: int
    memo: str = Field(repr=False)  # pode ter dado pessoal: nunca aparece em logs
    fitid: str | None = None


class ExtratoLido(BaseModel):
    """O que se leu do arquivo: a conta bruta e os lançamentos."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conta_bruta: str = Field(repr=False)  # só em memória, nunca é gravada
    transacoes: list[TransacaoLida]
