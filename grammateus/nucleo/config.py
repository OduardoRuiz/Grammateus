"""Configuração do projeto: lê o .env e valida os valores."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

RAIZ_PROJETO = Path(__file__).resolve().parents[2]


class ConfiguracaoInvalida(Exception):
    """Algum valor do .env não pode ser usado."""


@dataclass(frozen=True)
class ConfigAvisos:
    """As escolhas dos avisos proativos (o que está ligado, em quais marcas avisar, quando ficar em silêncio)."""

    limite: bool
    resumo_semanal: bool
    contratos: bool
    extrato: bool
    percentuais: tuple[int, ...]
    dias_contratos: tuple[int, ...]
    dias_extrato: int
    silencio_inicio: int
    silencio_fim: int
    acima_do_normal: bool = True
    boletos: bool = True
    conciliacao: bool = True
    dias_conciliacao: int = 14


class Configuracao(BaseSettings):
    """Valores que vêm do .env (ou de variáveis de ambiente)."""

    # O .env é procurado na raiz do projeto, não na pasta de onde o comando roda.
    model_config = SettingsConfigDict(
        env_file=RAIZ_PROJETO / ".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
    )

    pasta_dados: Path
    # Valores pessoais a anonimizar: ANON__<TIPO>_<ROTULO>=valor1|valor2
    anon: dict[str, str] = Field(default_factory=dict)
    mistral_chave_api: SecretStr | None = None
    mistral_modelo: str = "mistral-small-latest"
    mistral_url_base: str = "https://api.mistral.ai/v1"
    mistral_modelo_embeddings: str = "mistral-embed"
    # Backup criptografado: senha (12+ caracteres) e a pasta de destino (vazios = não configurado).
    backup_senha: SecretStr | None = None
    backup_destino: Path | None = None
    # Telegram (atalho): token do bot e o SEU id numérico (só ele é atendido).
    telegram_token: SecretStr | None = None
    telegram_usuario: int | None = None
    # Limite de gastos do mês, em reais (ex.: 4500 ou 4500,50). Vazio = não definido.
    limite_mensal: Decimal | None = None
    # Dia do mês em que a fatura do cartão fecha (a projeção de gastos usa isto).
    dia_fechamento_cartao: int = Field(default=3, ge=1, le=28)
    # Endereço HTTPS do painel para a passkey/Face ID (ex.: https://pc.tailXXXX.ts.net). Vazio = passkey desligada.
    # A passkey fica presa a este endereço: ao mudar de máquina, cadastre de novo.
    passkey_origem: str = ""
    # Nomes pelos quais o painel aceita ser chamado, além de localhost (ex.: o nome do
    # Tailscale), separados por vírgula. Protege contra páginas de terceiros no navegador.
    painel_hosts: str = ""
    # Fuso dos horários (lembretes, "hoje"). Nome da lista IANA; vazio = America/Sao_Paulo.
    fuso_horario: str = "America/Sao_Paulo"
    # Avisos proativos pelo Telegram (cada um pode ser desligado). Sem horário de silêncio de 22h às 7h.
    aviso_limite: bool = True
    aviso_resumo_semanal: bool = True
    aviso_contratos: bool = True
    aviso_extrato: bool = True
    aviso_limite_percentuais: str = "80,100"
    aviso_contratos_dias: str = "60,30"
    aviso_acima_do_normal: bool = True
    aviso_boletos: bool = True
    aviso_conciliacao: bool = True
    aviso_conciliacao_dias: int = Field(default=14, ge=1, le=365)
    aviso_extrato_dias: int = Field(default=7, ge=1, le=365)
    aviso_silencio_inicio: int = Field(default=22, ge=0, le=23)
    aviso_silencio_fim: int = Field(default=7, ge=0, le=23)

    @field_validator("fuso_horario")
    @classmethod
    def _fuso_valido(cls, valor: str) -> str:
        """O fuso tem que existir (no Windows, precisa do pacote tzdata)."""
        valor = valor.strip() or "America/Sao_Paulo"
        try:
            ZoneInfo(valor)
        except (ZoneInfoNotFoundError, ValueError):
            raise ConfiguracaoInvalida(
                "FUSO_HORARIO inválido: use um nome como America/Sao_Paulo (no Windows, instale o pacote tzdata)."
            ) from None
        return valor

    @field_validator("aviso_limite_percentuais", "aviso_contratos_dias")
    @classmethod
    def _lista_de_inteiros(cls, valor: str) -> str:
        """Números inteiros de 1 a 1000 separados por vírgula (ex.: 80,100)."""
        try:
            numeros = [int(x) for x in valor.split(",") if x.strip()]
        except ValueError:
            numeros = []
        if not numeros or any(not 1 <= n <= 1000 for n in numeros):
            raise ConfiguracaoInvalida("AVISO_LIMITE_PERCENTUAIS e AVISO_CONTRATOS_DIAS: use números de 1 a 1000 separados por vírgula.")
        return ",".join(str(n) for n in sorted(set(numeros)))

    @property
    def avisos(self) -> "ConfigAvisos":
        """As escolhas dos avisos proativos, já em números."""
        return ConfigAvisos(
            limite=self.aviso_limite,
            resumo_semanal=self.aviso_resumo_semanal,
            contratos=self.aviso_contratos,
            extrato=self.aviso_extrato,
            percentuais=tuple(int(x) for x in self.aviso_limite_percentuais.split(",")),
            dias_contratos=tuple(int(x) for x in self.aviso_contratos_dias.split(",")),
            dias_extrato=self.aviso_extrato_dias,
            silencio_inicio=self.aviso_silencio_inicio,
            silencio_fim=self.aviso_silencio_fim,
            acima_do_normal=self.aviso_acima_do_normal,
            boletos=self.aviso_boletos,
            conciliacao=self.aviso_conciliacao,
            dias_conciliacao=self.aviso_conciliacao_dias,
        )

    @property
    def fuso(self) -> ZoneInfo:
        """O fuso configurado."""
        return ZoneInfo(self.fuso_horario)

    def agora_local(self) -> datetime:
        """Agora no fuso configurado, sem informação de fuso (é assim que os horários ficam no banco)."""
        return datetime.now(self.fuso).replace(tzinfo=None)

    def hoje_local(self) -> date:
        """A data de hoje no fuso configurado."""
        return self.agora_local().date()

    @field_validator("backup_senha", "backup_destino", "telegram_token", "telegram_usuario", mode="before")
    @classmethod
    def _vazio_vira_nao_definido(cls, valor: Any) -> Any:
        """Uma linha 'CHAVE=' vazia no .env quer dizer 'não definido'."""
        if isinstance(valor, str) and not valor.strip():
            return None
        return valor

    @field_validator("passkey_origem")
    @classmethod
    def _origem_da_passkey(cls, valor: str) -> str:
        """Só https://host (sem caminho) ou http://localhost; vazio desliga a passkey."""
        valor = valor.strip().rstrip("/")
        if not valor:
            return ""
        partes = urlsplit(valor)
        https = partes.scheme == "https" and bool(partes.hostname)
        local = partes.scheme == "http" and partes.hostname in ("localhost", "127.0.0.1")
        if not (https or local) or partes.path or partes.query or partes.fragment or partes.username:
            raise ConfiguracaoInvalida("PASSKEY_ORIGEM deve ser https://nome-do-painel (sem caminho).")
        return valor

    @field_validator("limite_mensal", mode="before")
    @classmethod
    def _limite_vazio_ou_com_virgula(cls, valor: Any) -> Any:
        """Aceita vírgula decimal e trata texto vazio como 'não definido'."""
        if isinstance(valor, str):
            valor = valor.strip().replace(",", ".")
            return valor or None
        return valor

    @field_validator("limite_mensal")
    @classmethod
    def _limite_valido(cls, valor: Decimal | None) -> Decimal | None:
        """O limite deve ser positivo e ter no máximo 2 casas decimais (NaN e infinito o Pydantic já recusa)."""
        if valor is None:
            return None
        if valor <= 0 or valor != valor.quantize(Decimal("0.01")):
            raise ConfiguracaoInvalida("LIMITE_MENSAL deve ser um valor positivo com até 2 casas decimais.")
        return valor

    @field_validator("pasta_dados")
    @classmethod
    def _pasta_fora_do_projeto(cls, valor: Path) -> Path:
        """Recusa pasta relativa ou dentro do projeto (evita dados no git)."""
        if not valor.is_absolute():
            raise ConfiguracaoInvalida("PASTA_DADOS deve ser um caminho absoluto.")
        if valor.resolve().is_relative_to(RAIZ_PROJETO):
            raise ConfiguracaoInvalida("PASTA_DADOS deve ficar fora do projeto.")
        return valor

    @property
    def hosts_do_painel(self) -> list[str]:
        """Os nomes extras do painel, sem espaços e sem vazios."""
        return [h.strip() for h in self.painel_hosts.split(",") if h.strip()]

    @property
    def limite_mensal_centavos(self) -> int | None:
        """O limite do mês em centavos inteiros, ou None se não foi definido."""
        if self.limite_mensal is None:
            return None
        return int(self.limite_mensal * 100)

    @property
    def caminho_banco(self) -> Path:
        """Arquivo do banco SQLite."""
        return self.pasta_dados / "banco.sqlite"

    @property
    def pasta_entrada(self) -> Path:
        """Pasta onde ficam os arquivos a importar (única que o anonimizador lê)."""
        return self.pasta_dados / "entrada"


def carregar_configuracao() -> Configuracao:
    """Lê o .env. Se faltar ou estiver errado, diz QUAIS campos (nunca os valores)."""
    try:
        return Configuracao()
    except ValidationError as erro:
        campos = sorted({str(e["loc"][0]).upper() for e in erro.errors() if e["loc"]})
        faltando = sorted({str(e["loc"][0]).upper() for e in erro.errors() if e["type"] == "missing"})
        if faltando:
            raise ConfiguracaoInvalida(f"falta definir {', '.join(faltando)} no .env.") from None
        raise ConfiguracaoInvalida(f"valor inválido no .env: {', '.join(campos)}.") from None
