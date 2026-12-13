"""Configuração do projeto: lê o .env e valida os valores."""

from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

RAIZ_PROJETO = Path(__file__).resolve().parents[2]


class ConfiguracaoInvalida(Exception):
    """Algum valor do .env não pode ser usado."""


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
    def caminho_banco(self) -> Path:
        """Arquivo do banco SQLite."""
        return self.pasta_dados / "banco.sqlite"

    @property
    def pasta_entrada(self) -> Path:
        """Pasta onde ficam os arquivos a importar (única que o anonimizador lê)."""
        return self.pasta_dados / "entrada"
