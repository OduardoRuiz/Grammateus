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


def test_limite_mensal_padrao_e_nao_definido():
    config = _config(pasta_dados=PASTA_FORA)
    assert config.limite_mensal is None and config.limite_mensal_centavos is None


@pytest.mark.parametrize(
    "texto, centavos",
    [("4500", 450000), ("4500,50", 450050), ("4500.50", 450050), (" 0,01 ", 1), ("1234567.89", 123456789)],
)
def test_limite_mensal_em_reais_vira_centavos(texto, centavos):
    config = _config(pasta_dados=PASTA_FORA, limite_mensal=texto)
    assert config.limite_mensal_centavos == centavos


@pytest.mark.parametrize("texto", ["", "   "])
def test_limite_mensal_vazio_significa_nao_definido(texto):
    assert _config(pasta_dados=PASTA_FORA, limite_mensal=texto).limite_mensal_centavos is None


@pytest.mark.parametrize("texto", ["0", "0,00", "-5", "abc", "10,123", "NaN", "Infinity"])
def test_limite_mensal_invalido_recusa(texto):
    with pytest.raises(Exception):
        _config(pasta_dados=PASTA_FORA, limite_mensal=texto)


def test_limite_mensal_vem_do_ambiente(monkeypatch):
    monkeypatch.setenv("PASTA_DADOS", str(PASTA_FORA))
    monkeypatch.setenv("LIMITE_MENSAL", "4500,00")
    assert Configuracao(_env_file=None).limite_mensal_centavos == 450000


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


def test_carregar_configuracao_sem_pasta_dados_diz_o_que_falta(monkeypatch, tmp_path):
    """Sem PASTA_DADOS, a mensagem é clara e não mostra nenhum valor."""
    from grammateus.nucleo import config as modulo

    monkeypatch.delenv("PASTA_DADOS", raising=False)
    monkeypatch.setattr(modulo, "RAIZ_PROJETO", tmp_path)  # sem .env por perto
    monkeypatch.setitem(modulo.Configuracao.model_config, "env_file", tmp_path / ".env")
    with pytest.raises(modulo.ConfiguracaoInvalida, match="falta definir PASTA_DADOS no .env"):
        modulo.carregar_configuracao()


def test_carregar_configuracao_valor_invalido_nao_repete_o_valor(monkeypatch, tmp_path):
    from grammateus.nucleo import config as modulo

    monkeypatch.setenv("PASTA_DADOS", str(tmp_path))
    monkeypatch.setenv("MISTRAL_MODELO", "ok")
    monkeypatch.setenv("PAINEL_HOSTS", "a")
    monkeypatch.setenv("LIMITE_MENSAL", "abc-segredo")
    monkeypatch.setitem(modulo.Configuracao.model_config, "env_file", tmp_path / ".env")
    with pytest.raises(modulo.ConfiguracaoInvalida) as e:
        modulo.carregar_configuracao()
    assert "LIMITE_MENSAL" in str(e.value) and "segredo" not in str(e.value)


def test_campos_novos_vazios_sao_nao_definidos():
    c = Configuracao(_env_file=None, pasta_dados=PASTA_FORA, backup_senha="", backup_destino=" ", telegram_token="", telegram_usuario="")
    assert (c.backup_senha, c.backup_destino, c.telegram_token, c.telegram_usuario) == (None, None, None, None)
    assert c.mistral_modelo_embeddings == "mistral-embed"


def test_campos_novos_preenchidos():
    c = Configuracao(
        _env_file=None, pasta_dados=PASTA_FORA, backup_senha="s" * 12, backup_destino="C:/bk",
        telegram_token="1:abc", telegram_usuario="42", mistral_modelo_embeddings="outro",
    )  # fmt: skip
    assert c.backup_senha.get_secret_value() == "s" * 12 and c.backup_destino == Path("C:/bk")
    assert c.telegram_token.get_secret_value() == "1:abc" and c.telegram_usuario == 42
    assert c.mistral_modelo_embeddings == "outro"


def test_segredos_novos_nao_aparecem_na_representacao():
    c = Configuracao(_env_file=None, pasta_dados=PASTA_FORA, backup_senha="senha-super-secreta", telegram_token="1:token-secreto")
    assert "secret" not in repr(c) and "secreta" not in repr(c) and "secreto" not in repr(c)
