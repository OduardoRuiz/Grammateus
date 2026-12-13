"""Testes do gerador de OFX falso. O OFX abaixo já é inventado."""

from scripts.ofx_para_falso import main, numeros_longos_restantes, tornar_falso

OFX = """OFXHEADER:100
DATA:OFXSGML
CHARSET:1252
<OFX>
<BANKMSGSRSV1><STMTTRNRS><STMTRS>
<BANKACCTFROM>
<BANKID>0341
<BRANCHID>4321
<ACCTID>98765-4
<ACCTTYPE>CHECKING
</BANKACCTFROM>
<BANKTRANLIST>
<DTSTART>20260101120000[-3:BRT]
<DTEND>20260107120000[-3:BRT]
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260102120000[-3:BRT]
<TRNAMT>-123.45
<FITID>20260102001
<MEMO>PIX TRANSF BELTRANO F02/01
</STMTTRN>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20260103120000[-3:BRT]
<TRNAMT>2000.00
<FITID>20260103002
<NAME>SALARIO EMPRESA FICTICIA
</STMTTRN>
</BANKTRANLIST>
<LEDGERBAL><BALAMT>1000.50
</LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1>
</OFX>
"""


def test_conta_e_identificadores_somem():
    falso = tornar_falso(OFX)
    for original in ("98765", "4321", "0341", "20260102001", "BELTRANO", "FICTICIA"):
        assert original not in falso


def test_mantem_estrutura_e_datas():
    falso = tornar_falso(OFX)
    assert falso.count("<STMTTRN>") == 2
    assert "<TRNTYPE>DEBIT" in falso and "<TRNTYPE>CREDIT" in falso
    assert "<DTPOSTED>20260102120000[-3:BRT]" in falso
    assert "<ACCTTYPE>CHECKING" in falso


def test_mantem_o_formato_da_conta():
    assert "<ACCTID>99999-9" in tornar_falso(OFX)
    assert "<BANKID>9999" in tornar_falso(OFX)


def test_texto_mantem_so_a_primeira_palavra():
    falso = tornar_falso(OFX)
    assert "<MEMO>PIX XXXXXX XXXXXXXX X99/99" in falso
    assert "<NAME>SALARIO XXXXXXX XXXXXXXX\n" in falso


def test_valores_sao_escalados_e_mantem_sinal():
    falso = tornar_falso(OFX)
    assert "<TRNAMT>-45.68" in falso  # 123.45 * 0.37
    assert "<TRNAMT>740.00" in falso
    assert "<BALAMT>370.19" in falso


def test_valor_com_virgula_e_milhar():
    falso = tornar_falso("<TRNAMT>-1.234,50\n")
    assert falso == "<TRNAMT>-456,77\n"


def test_valor_invalido_vira_zero():
    assert tornar_falso("<TRNAMT>abc\n") == "<TRNAMT>0.00\n"


def test_fitid_vira_serie_sem_repetir_e_repete_o_igual():
    falso = tornar_falso("<FITID>AAA\n<FITID>BBB\n<FITID>AAA\n")
    assert falso == "<FITID>F000001\n<FITID>F000002\n<FITID>F000001\n"


def test_tags_em_minusculas_e_formato_xml():
    falso = tornar_falso("<acctid>12345</acctid><memo>PIX JOAO</memo>")
    assert falso == "<acctid>99999</acctid><memo>PIX XXXX</memo>"


def test_detecta_numero_longo_fora_de_datas():
    assert numeros_longos_restantes("<DTPOSTED>20260102120000\n") == 0
    assert numeros_longos_restantes("<MEMO>CPF 11144477735\n") == 1
    assert numeros_longos_restantes(tornar_falso(OFX)) == 0
    # números inventados pelo script (só 9) não contam
    assert numeros_longos_restantes("<CHECKNUM>99999999999\n<ACCTID>9999999999\n") == 0
    assert numeros_longos_restantes("<CHECKNUM>99999999990\n") == 1


def test_main_grava_arquivo_falso(tmp_path, capsys):
    entrada = tmp_path / "real.ofx"
    saida = tmp_path / "falso.ofx"
    entrada.write_bytes(OFX.replace("BELTRANO", "BELTRANÃO").encode("latin-1"))
    assert main([str(entrada), str(saida)]) == 0
    assert "BELTRAN" not in saida.read_text(encoding="latin-1")
    assert "Pronto" in capsys.readouterr().out


def test_main_preserva_acentos_em_latin1(tmp_path):
    entrada = tmp_path / "real.ofx"
    saida = tmp_path / "falso.ofx"
    entrada.write_bytes("<MEMO>AÇÃO TESTE\n".encode("latin-1"))
    assert main([str(entrada), str(saida)]) == 0
    assert saida.read_bytes() == "<MEMO>AÇÃO XXXXX\n".encode("latin-1")


def test_main_nao_sobrescreve_a_entrada(tmp_path):
    arquivo = tmp_path / "real.ofx"
    arquivo.write_text(OFX, encoding="latin-1")
    assert main([str(arquivo), str(arquivo)]) == 2
    assert arquivo.read_text(encoding="latin-1") == OFX


def test_main_sem_argumentos_mostra_uso(capsys):
    assert main([]) == 2
    assert "Uso" in capsys.readouterr().out


def test_main_avisa_se_sobrar_numero_longo(tmp_path, capsys):
    entrada = tmp_path / "real.ofx"
    entrada.write_text("<OFX>\n<TRNAMT>1.00\n<OBS>12345678901\n", encoding="latin-1")
    assert main([str(entrada), str(tmp_path / "falso.ofx")]) == 0
    assert "ATENÇÃO" in capsys.readouterr().out
