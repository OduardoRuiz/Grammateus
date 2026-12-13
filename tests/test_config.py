"""Testes da configuração (.env): valores padrão e recusas."""

from pathlib import Path

import pytest

from grammateus.nucleo.config import RAIZ_PROJETO, Configuracao, ConfiguracaoInvalida

PASTA_FORA = Path("C:/dados_falsos_agente")


def _config(**valores) -> Configuracao:
    """Cria a configuração sem ler o .env de verdade."""
    return Configuracao(_env_file=None, **valores)


def test_valores_padrao_e_caminhos():
    config = _config(pasta_dados=PASTA_FORA)
    assert config.mistral_modelo == "mistral-small-latest"
    assert config.mistral_url_base == "https://api.mistral.ai/v1"
    assert config.mistral_chave_api is None
    assert config.caminho_banco == PASTA_FORA / "banco.sqlite"
    assert config.pasta_entrada == PASTA_FORA / "entrada"


def test_le_variaveis_de_ambiente(monkeypatch):
    monkeypatch.setenv("PASTA_DADOS", str(PASTA_FORA))
    monkeypatch.setenv("MISTRAL_MODELO", "modelo-falso")
    config = Configuracao(_env_file=None)
    assert config.pasta_dados == PASTA_FORA
    assert config.mistral_modelo == "modelo-falso"


def test_sem_pasta_dados_falha(monkeypatch):
    monkeypatch.delenv("PASTA_DADOS", raising=False)
    with pytest.raises(Exception):
        Configuracao(_env_file=None)


def test_recusa_pasta_relativa():
    with pytest.raises(ConfiguracaoInvalida):
        _config(pasta_dados=Path("dados"))


def test_recusa_pasta_dentro_do_projeto():
    with pytest.raises(ConfiguracaoInvalida):
        _config(pasta_dados=RAIZ_PROJETO / "dados")


def test_env_e_procurado_na_raiz_do_projeto():
    assert Configuracao.model_config["env_file"] == RAIZ_PROJETO / ".env"


def test_valores_a_anonimizar_vem_de_variaveis_de_ambiente(monkeypatch):
    monkeypatch.setenv("ANON__CPF_TITULAR", "11144477735")
    monkeypatch.setenv("ANON__NOME_TITULAR", "Fulano de Tal|Fulano D Tal")
    config = _config(pasta_dados=PASTA_FORA)
    assert config.anon == {
        "cpf_titular": "11144477735",
        "nome_titular": "Fulano de Tal|Fulano D Tal",
    }


def test_valores_a_anonimizar_vem_do_arquivo_env(tmp_path, monkeypatch):
    monkeypatch.delenv("PASTA_DADOS", raising=False)
    arquivo = tmp_path / ".env"
    arquivo.write_text(
        f"PASTA_DADOS={PASTA_FORA}\nANON__CPF_TITULAR=111.444.777-35\n"
        "ANON__TELEFONE_CELULAR=11912345678\n",
        encoding="utf-8",
    )
    config = Configuracao(_env_file=arquivo)
    assert config.anon == {
        "cpf_titular": "111.444.777-35",
        "telefone_celular": "11912345678",
    }


def test_sem_valores_a_anonimizar_o_dicionario_e_vazio(monkeypatch):
    for nome in ("ANON__CPF_TITULAR", "ANON__NOME_TITULAR"):
        monkeypatch.delenv(nome, raising=False)
    assert _config(pasta_dados=PASTA_FORA).anon == {}


def test_chave_nao_aparece_no_texto():
    config = _config(pasta_dados=PASTA_FORA, mistral_chave_api="chave-falsa-123")
    assert "chave-falsa-123" not in repr(config)
    assert "chave-falsa-123" not in str(config)
    assert config.mistral_chave_api.get_secret_value() == "chave-falsa-123"
