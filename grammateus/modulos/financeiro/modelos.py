"""Tabelas do módulo financeiro. Valores em centavos (inteiros), nunca em float."""

from datetime import date

from sqlalchemy import Date, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from grammateus.nucleo.banco import Base


TIPO_CONTA = "conta"
TIPO_CARTAO = "cartao"


class Conta(Base):
    """Uma conta ou cartão, identificada só pelo apelido (ex.: conta_itau)."""

    __tablename__ = "contas"

    id: Mapped[int] = mapped_column(primary_key=True)
    rotulo: Mapped[str] = mapped_column(String(80), unique=True)
    tipo: Mapped[str] = mapped_column(String(10), default=TIPO_CONTA)  # conta ou cartao


class ArquivoImportado(Base):
    """Um arquivo já importado: só o hash, nunca o nome ou o caminho original."""

    __tablename__ = "arquivos_importados"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    conta_id: Mapped[int] = mapped_column(ForeignKey("contas.id"))
    importado_em: Mapped[date] = mapped_column(Date)
    transacoes_lidas: Mapped[int] = mapped_column(Integer)
    transacoes_novas: Mapped[int] = mapped_column(Integer)


class Transacao(Base):
    """Um lançamento do extrato, com a descrição já anonimizada."""

    __tablename__ = "transacoes"
    __table_args__ = (
        # linhas idênticas no mesmo arquivo ganham números de ocorrência diferentes
        UniqueConstraint(
            "conta_id", "data", "valor_centavos", "descricao", "ocorrencia", name="uq_transacao"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    conta_id: Mapped[int] = mapped_column(ForeignKey("contas.id"))
    data: Mapped[date] = mapped_column(Date, index=True)
    valor_centavos: Mapped[int] = mapped_column(Integer)  # negativo = saída
    descricao: Mapped[str] = mapped_column(Text)
    operacao: Mapped[str] = mapped_column(String(40))
    contraparte: Mapped[str | None] = mapped_column(String(120), default=None)
    fitid: Mapped[str | None] = mapped_column(String(40), default=None)
    ocorrencia: Mapped[int] = mapped_column(Integer, default=1)


class Ajuste(Base):
    """Um ajuste do dono feito pelo painel (chave e valor). Vale mais que o .env."""

    __tablename__ = "ajustes"

    chave: Mapped[str] = mapped_column(String(40), primary_key=True)
    valor: Mapped[str] = mapped_column(String(120))


class RegraDoDono(Base):
    """Palavra-chave escolhida pelo dono para uma categoria (vale mais que as regras da casa)."""

    __tablename__ = "regras_do_dono"

    id: Mapped[int] = mapped_column(primary_key=True)
    palavra: Mapped[str] = mapped_column(String(40), unique=True)  # uma palavra, sem acento
    categoria: Mapped[str] = mapped_column(String(40))


TIPO_PONTUAL = "pontual"
TIPO_MENSAL = "mensal"


class GastoPlanejado(Base):
    """Gasto que o dono cadastrou para a projeção: pontual (numa data) ou mensal (todo mês, num dia)."""

    __tablename__ = "gastos_planejados"

    id: Mapped[int] = mapped_column(primary_key=True)
    descricao: Mapped[str] = mapped_column(String(80))  # já anonimizada
    valor_centavos: Mapped[int] = mapped_column(Integer)
    tipo: Mapped[str] = mapped_column(String(10))  # pontual ou mensal
    data: Mapped[date | None] = mapped_column(Date, default=None)  # só no pontual
    dia_do_mes: Mapped[int | None] = mapped_column(Integer, default=None)  # só no mensal


class MetaCategoria(Base):
    """Quanto o dono quer gastar, no máximo, por mês numa categoria."""

    __tablename__ = "metas_categoria"

    categoria: Mapped[str] = mapped_column(String(40), primary_key=True)
    limite_centavos: Mapped[int] = mapped_column(Integer)


class FixoAjustado(Base):
    """Correção do dono na lista de gastos fixos: 'excluir' (não é fixo) ou 'incluir' (é fixo)."""

    __tablename__ = "fixos_ajustados"

    nome: Mapped[str] = mapped_column(String(120), primary_key=True)
    acao: Mapped[str] = mapped_column(String(10))  # excluir ou incluir
    valor_centavos: Mapped[int | None] = mapped_column(Integer, default=None)  # só em 'incluir'
    dia: Mapped[int | None] = mapped_column(Integer, default=None)  # só em 'incluir'


class Reclassificacao(Base):
    """Categoria escolhida pelo dono para um nome (vale mais que as regras automáticas)."""

    __tablename__ = "reclassificacoes"

    id: Mapped[int] = mapped_column(primary_key=True)
    nome: Mapped[str] = mapped_column(String(120), unique=True)  # contraparte, ou operação
    categoria: Mapped[str] = mapped_column(String(40))


class Boleto(Base):
    """Boleto ou conta com vencimento que o dono cadastrou. `pago_em` vazio = ainda a pagar."""

    __tablename__ = "boletos"

    id: Mapped[int] = mapped_column(primary_key=True)
    descricao: Mapped[str] = mapped_column(String(80))  # já anonimizada
    valor_centavos: Mapped[int] = mapped_column(Integer)
    vencimento: Mapped[date] = mapped_column(Date, index=True)
    pago_em: Mapped[date | None] = mapped_column(Date, default=None)


class SaldoAbertura(Base):
    """O saldo de uma conta no FIM do dia `data`. Só o que vem depois dessa data entra na conta do saldo."""

    __tablename__ = "saldos_abertura"

    id: Mapped[int] = mapped_column(primary_key=True)
    conta_id: Mapped[int] = mapped_column(ForeignKey("contas.id"), unique=True)
    data: Mapped[date] = mapped_column(Date)
    saldo_centavos: Mapped[int] = mapped_column(Integer)


class Conciliacao(Base):
    """Uma conferência com o banco: o saldo que o banco mostrou x o que o app tinha calculado."""

    __tablename__ = "conciliacoes"

    id: Mapped[int] = mapped_column(primary_key=True)
    conta_id: Mapped[int] = mapped_column(ForeignKey("contas.id"), index=True)
    data: Mapped[date] = mapped_column(Date)  # o dia a que o saldo do banco se refere (fim do dia)
    saldo_banco_centavos: Mapped[int] = mapped_column(Integer)
    saldo_calculado_centavos: Mapped[int] = mapped_column(Integer)
    diferenca_centavos: Mapped[int] = mapped_column(Integer)  # banco - calculado (o ajuste que fechou a conta)
    criada_em: Mapped[date] = mapped_column(Date)
    desfeita_em: Mapped[date | None] = mapped_column(Date, default=None)


class LancamentoManual(Base):
    """Entrada ou retirada lançada à mão (ou o ajuste de uma conciliação). Mexe no saldo, NÃO nas estatísticas de gasto."""

    __tablename__ = "lancamentos_manuais"

    id: Mapped[int] = mapped_column(primary_key=True)
    conta_id: Mapped[int] = mapped_column(ForeignKey("contas.id"), index=True)
    data: Mapped[date] = mapped_column(Date, index=True)
    valor_centavos: Mapped[int] = mapped_column(Integer)  # negativo = retirada
    motivo: Mapped[str] = mapped_column(String(80))  # já anonimizado
    origem: Mapped[str] = mapped_column(String(10), default="manual")  # manual ou ajuste
    conciliacao_id: Mapped[int | None] = mapped_column(ForeignKey("conciliacoes.id"), default=None)


class SaldoDoBanco(Base):
    """O saldo final que o próprio arquivo OFX informou (só um número e a data), para sugerir a conciliação."""

    __tablename__ = "saldos_do_banco"
    __table_args__ = (UniqueConstraint("conta_id", "data", name="uq_saldo_do_banco"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    conta_id: Mapped[int] = mapped_column(ForeignKey("contas.id"))
    data: Mapped[date] = mapped_column(Date)
    saldo_centavos: Mapped[int] = mapped_column(Integer)
