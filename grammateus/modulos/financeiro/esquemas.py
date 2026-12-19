"""Formatos validados (Pydantic): leitura de extrato e respostas das consultas."""

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TransacaoLida(BaseModel):
    """Um lançamento lido do arquivo, ainda com o texto original (não anonimizado)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    data: date
    valor_centavos: int
    memo: str = Field(repr=False)  # pode ter dado pessoal: nunca aparece em logs
    fitid: str | None = None


class FaturaLida(BaseModel):
    """O que se leu da fatura do cartão. Saída (compra) é negativa, como no extrato."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    cartao_bruto: str = Field(repr=False)  # final do cartão, só em memória
    transacoes: list[TransacaoLida]
    subtotal_centavos: int | None = None  # o "Subtotal" impresso na fatura, se houver


class ExtratoLido(BaseModel):
    """O que se leu do arquivo: a conta bruta e os lançamentos."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    conta_bruta: str = Field(repr=False)  # só em memória, nunca é gravada
    transacoes: list[TransacaoLida]
    saldo_final_centavos: int | None = None  # LEDGERBAL do OFX (só o número)
    saldo_final_em: date | None = None


# ---------- consultas de gastos ----------


class Periodo(BaseModel):
    """Intervalo de datas, com início e fim INCLUSIVOS."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    inicio: date = Field(description="Primeiro dia, formato AAAA-MM-DD")
    fim: date = Field(description="Último dia (incluído), formato AAAA-MM-DD")

    @model_validator(mode="after")
    def _conferir_ordem(self) -> "Periodo":
        """O fim não pode vir antes do início."""
        if self.fim < self.inicio:
            raise ValueError("o fim do período não pode ser antes do início")
        return self


class ResumoPeriodo(BaseModel):
    """Totais do período, em centavos positivos. A fatura do cartão fica separada."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    periodo: Periodo
    gastos_centavos: int
    fatura_paga_centavos: int  # a que ainda conta no total
    saiu_total_centavos: int
    entradas_centavos: int
    # paga, mas já detalhada pelas compras do cartão do mesmo mês: fora do total
    fatura_ja_detalhada_centavos: int


class GastoLinha(BaseModel):
    """Um gasto individual (descrição já anonimizada)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    data: date
    valor_centavos: int
    operacao: str
    contraparte: str | None
    descricao: str


class DiaTotal(BaseModel):
    """Quanto saiu num dia (só dias com saída aparecem)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    data: date
    total_centavos: int


class NomeTotal(BaseModel):
    """Total gasto com uma pessoa ou loja no período."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    nome: str
    total_centavos: int
    quantidade: int


class GastosCom(BaseModel):
    """Resultado de 'quanto gastei com fulano': total e quais nomes casaram."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    total_centavos: int
    quantidade: int
    nomes: list[NomeTotal]


# ---------- mentor financeiro ----------


class GastoFixo(BaseModel):
    """Gasto que se repete todo mês, detectado pelo código (regra automática)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    nome: str
    valor_esperado_centavos: int
    dia_tipico: int
    pago_no_mes_centavos: int
    pendente: bool


class SituacaoMes(BaseModel):
    """Onde o mês está em relação ao limite, calculado até 'hoje'."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    periodo: Periodo
    hoje: date
    limite_centavos: int
    gasto_ate_hoje_centavos: int
    fixos_pendentes: list[GastoFixo]
    fixos_pendentes_centavos: int
    restante_centavos: int
    dias_restantes: int
    por_dia_centavos: int
    projecao_fim_do_mes_centavos: int
    projecao_acima_do_limite: bool


# ---------- categorias e comparações ----------


class CategoriaTotal(BaseModel):
    """Total gasto numa categoria no período."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    categoria: str
    total_centavos: int
    quantidade: int


class MesComparado(BaseModel):
    """Totais de um mês (ou da parte dele usada na comparação)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    janela: Periodo
    gastos_centavos: int
    fatura_centavos: int
    saiu_total_centavos: int


class CategoriaVariacao(BaseModel):
    """Uma categoria neste mês contra a média dos meses anteriores."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    categoria: str
    atual_centavos: int
    media_anterior_centavos: int
    variacao_percentual: int | None
    acima_do_normal: bool


class ComparacaoMes(BaseModel):
    """O mês contra a média dos meses anteriores que têm dados."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mes: Periodo
    atual: MesComparado
    anteriores: list[MesComparado]
    media_saiu_total_centavos: int | None
    variacao_percentual: int | None
    categorias: list[CategoriaVariacao]
