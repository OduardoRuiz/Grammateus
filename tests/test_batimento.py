"""Sinal de vida do bot e o comando que o vigia chama. Tudo FALSO."""

from pathlib import Path

import pytest

from grammateus.canais import batimento
from grammateus.canais.batimento import Batedor, gravar_batimento, ler_batimento
from grammateus.nucleo.config import Configuracao
from scripts import saude


def test_grava_e_le_sem_deixar_temporario(tmp_path):
    caminho = tmp_path / "b.txt"
    gravar_batimento(caminho, 1797600000.9)
    assert caminho.read_text() == "1797600000\n" and ler_batimento(caminho) == 1797600000
    assert [p.name for p in tmp_path.iterdir()] == ["b.txt"]
    gravar_batimento(caminho, 1797600100)
    assert ler_batimento(caminho) == 1797600100


def test_le_arquivo_que_nao_existe_ou_estragado(tmp_path):
    assert ler_batimento(tmp_path / "nada.txt") is None
    (tmp_path / "ruim.txt").write_text("abc", encoding="ascii")
    assert ler_batimento(tmp_path / "ruim.txt") is None
    assert ler_batimento(tmp_path) is None  # é uma pasta


def test_batedor_grava_no_maximo_a_cada_30_segundos(tmp_path):
    b = Batedor(tmp_path / "b.txt")
    assert b.bater(1000) is True
    assert b.bater(1029.9) is False and ler_batimento(tmp_path / "b.txt") == 1000
    assert b.bater(1030) is True and ler_batimento(tmp_path / "b.txt") == 1030


def test_batedor_nao_derruba_o_bot_se_o_disco_falha(tmp_path):
    b = Batedor(tmp_path / "pasta_que_nao_existe" / "b.txt")
    assert b.bater(1000) is False  # sem exceção
    assert b.bater(1001) is False  # e tenta de novo na volta seguinte (não marcou como gravado)


def test_caminho_fica_em_pasta_dados():
    assert batimento.caminho_do_batimento(Path("C:/x")) == Path("C:/x") / "batimento.txt"


def _config(pasta: Path) -> Configuracao:
    return Configuracao(_env_file=None, pasta_dados=pasta)


def test_saude_ok_parado_e_sem_batimento(tmp_path, capsys):
    cfg = _config(tmp_path)
    assert saude.main([], cfg, lambda: 5000) == 1
    assert capsys.readouterr().out.strip() == "PARADO sem_batimento agora=5000"
    gravar_batimento(tmp_path / "batimento.txt", 4958)
    assert saude.main([], cfg, lambda: 5000) == 0
    assert capsys.readouterr().out.strip() == "OK idade=42 agora=5000"
    assert saude.main([], cfg, lambda: 4958 + 300) == 0  # exatamente 5 minutos ainda vale
    capsys.readouterr()
    assert saude.main([], cfg, lambda: 4958 + 301) == 1
    assert capsys.readouterr().out.strip() == "PARADO idade=301 agora=5259"


def test_saude_relogio_para_tras_nao_da_idade_negativa(tmp_path, capsys):
    gravar_batimento(tmp_path / "batimento.txt", 5000)
    assert saude.main([], _config(tmp_path), lambda: 4990) == 0
    assert capsys.readouterr().out.strip() == "OK idade=0 agora=4990"


def test_saude_uso_errado_e_sem_dado_pessoal(tmp_path, capsys):
    assert saude.main(["x"], _config(tmp_path), lambda: 1) == 2
    gravar_batimento(tmp_path / "batimento.txt", 1)
    saude.main([], _config(tmp_path), lambda: 2)
    saida = capsys.readouterr().out
    assert str(tmp_path) not in saida  # nunca mostra caminhos


@pytest.mark.parametrize("idade,codigo", [(0, 0), (299, 0), (300, 0), (301, 1), (10000, 1)])
def test_limites_da_idade(tmp_path, idade, codigo):
    gravar_batimento(tmp_path / "batimento.txt", 100000)
    assert saude.main([], _config(tmp_path), lambda: 100000 + idade) == codigo


def test_laco_do_bot_bate_e_continua_mesmo_se_o_disco_falha(tmp_path):
    from datetime import date

    from grammateus.canais.telegram import BotTelegram
    from grammateus.nucleo.anonimizador import Anonimizador
    from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
    from llm_falso import LLMFalso
    from test_telegram import DONO, TelegramFalso

    motor = criar_motor()
    criar_tabelas(motor)
    fabrica = criar_fabrica_sessao(motor)
    bot = BotTelegram(TelegramFalso(), LLMFalso([]), Anonimizador({"CPF_EDUARDO": "111.444.777-35"}), DONO, fabrica,
                      _config(tmp_path), hoje=lambda: date(2026, 12, 18))  # fmt: skip
    restantes = iter([True, False])
    bot.rodar(lambda: next(restantes), lambda s: None)
    assert ler_batimento(tmp_path / "batimento.txt") is not None
    quebrado = BotTelegram(TelegramFalso(), LLMFalso([]), Anonimizador({"CPF_EDUARDO": "111.444.777-35"}), DONO, fabrica,
                           _config(tmp_path / "nao_existe"), hoje=lambda: date(2026, 12, 18))  # fmt: skip
    restantes = iter([True, False])
    quebrado.rodar(lambda: next(restantes), lambda s: None)  # não levanta
