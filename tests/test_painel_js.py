"""Os scripts do painel dividem o mesmo escopo global: um nome declarado em dois arquivos quebra o segundo."""

import re
from pathlib import Path

PASTA = Path(__file__).resolve().parent.parent / "grammateus" / "painel" / "estaticos"
DECLARACAO = re.compile(r"^(?:async\s+)?(?:function\s+(\w+)|(?:const|let|var|class)\s+(\w+))", re.MULTILINE)
# a página de entrada (entrar.html) tem os seus próprios scripts e não divide o escopo com o painel
SEPARADOS = {"entrar.js"}


def _scripts_do_painel() -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(PASTA.glob("*.js")) if p.name not in SEPARADOS}


def _nomes_globais(texto: str) -> list[str]:
    if "\n(() => {" in texto:  # embrulhado numa função: nada vaza para o escopo global
        return []
    return [a or b for a, b in DECLARACAO.findall(texto)]


def test_nenhum_nome_global_e_declarado_em_dois_scripts_do_painel():
    donos: dict[str, list[str]] = {}
    for arquivo, texto in _scripts_do_painel().items():
        for nome in _nomes_globais(texto):
            donos.setdefault(nome, []).append(arquivo)
    repetidos = {nome: arquivos for nome, arquivos in donos.items() if len(arquivos) > 1}
    assert repetidos == {}


def test_todo_script_do_painel_esta_na_pagina():
    html = (PASTA / "index.html").read_text(encoding="utf-8")
    for arquivo in _scripts_do_painel():
        assert f'src="/estaticos/{arquivo}"' in html, arquivo


def test_o_detector_acha_uma_colisao_de_verdade():
    assert _nomes_globais("const a = 1;\nfunction b() {}\nasync function c() {}\nlet d;") == ["a", "b", "c", "d"]
    assert _nomes_globais('"use strict";\n(() => {\nconst a = 1;\n})();\n') == []
