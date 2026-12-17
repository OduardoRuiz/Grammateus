"""Limites exatos do módulo de contratos (números escritos por extenso de propósito)."""

import pytest

from grammateus.modulos.contratos.servicos import calculos
from grammateus.modulos.contratos.servicos.leitura import ContratoIlegivel, ler_contrato
from grammateus.modulos.contratos.servicos.trechos import dividir
from tests.contrato_falso import pdf_com_paginas

# ---------- palavras ----------


def test_palavras_tira_acento_plural_e_letras_soltas():
    assert calculos._palavras("Ressonância Magnética") == {"ressonancia", "magnetica"}
    assert calculos._palavras("exames de sangue") == {"exame", "de", "sangue"}
    assert calculos._palavras("gás") == {"gas"}  # 3 letras: o 's' final fica
    assert calculos._palavras("dois") == {"doi"}  # 4 letras: tira o 's' do plural
    assert calculos._palavras("a rx b") == {"rx"}  # letra solta some; 2 letras ficam


# ---------- leitura ----------


def _texto(tamanho: int) -> bytes:
    return b"a" * tamanho


def test_texto_com_exatamente_50_caracteres_passa_e_com_49_nao():
    assert ler_contrato(_texto(50), ".txt") == "a" * 50
    with pytest.raises(ContratoIlegivel, match="Quase não há texto"):
        ler_contrato(_texto(49), ".txt")


def test_arquivo_de_exatamente_20_mib_passa_e_com_1_byte_a_mais_nao():
    vinte_mib = 20 * 1024 * 1024
    linha = b"a" * 1023 + b"\n"
    conteudo = linha * (vinte_mib // len(linha))
    assert len(conteudo) == vinte_mib
    assert ler_contrato(conteudo, ".md")
    with pytest.raises(ContratoIlegivel, match="grande demais"):
        ler_contrato(conteudo + b"a", ".md")


def test_pdf_com_300_paginas_passa_e_com_301_nao():
    assert "Pagina 299" in ler_contrato(pdf_com_paginas(300, "Pagina"), ".pdf")
    with pytest.raises(ContratoIlegivel, match="páginas demais"):
        ler_contrato(pdf_com_paginas(301, "Pagina"), ".pdf")


# ---------- trechos ----------


def test_paragrafo_de_exatamente_1200_fica_inteiro_e_com_1201_e_cortado():
    assert [len(t.texto) for t in dividir("b" * 1200)] == [1200]
    assert [len(t.texto) for t in dividir("b" * 1201)] == [1200, 1]


def test_dois_paragrafos_que_somam_1200_ficam_juntos_e_1201_separam():
    assert len(dividir("c" * 599 + "\n\n" + "d" * 599)) == 1  # 599 + 2 + 599 = 1200
    assert len(dividir("c" * 599 + "\n\n" + "d" * 600)) == 2  # 1201
