"""Gera uma cópia FALSA de um extrato OFX, mantendo só a estrutura.

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python scripts\\ofx_para_falso.py entrada.ofx saida_falsa.ofx

Troca conta, ids, nomes e valores por dados inventados. Não imprime o conteúdo.
Datas e nomes de tags ficam como estão, para eu ver o formato do seu banco.
"""

import re
import sys
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

FATOR_VALOR = Decimal("0.37")  # valores viram 37% do original (sinal mantido)
TEXTO = {"NAME", "MEMO"}
VALOR = {"TRNAMT", "BALAMT"}
PADRAO = re.compile(
    r"<(BANKID|BRANCHID|ACCTID|FITID|CHECKNUM|REFNUM|NAME|MEMO|TRNAMT|BALAMT)>([^<\r\n]*)",
    re.IGNORECASE,
)


def _forma(valor: str) -> str:
    """Mantém o formato: dígito vira 9 e letra vira X."""
    return re.sub(r"[^\W\d_]", "X", re.sub(r"\d", "9", valor))


def _texto_falso(valor: str) -> str:
    """Mantém só a primeira palavra (ex.: PIX, COMPRA); o resto vira X e 9."""
    primeira, separador, resto = valor.partition(" ")
    return primeira + separador + _forma(resto)


def _valor_falso(valor: str) -> str:
    """Multiplica o valor por um fator fixo, mantendo o separador decimal."""
    limpo = valor.strip()
    separador = "," if "," in limpo else "."
    if separador == ",":
        limpo = limpo.replace(".", "").replace(",", ".")
    try:
        novo = (Decimal(limpo) * FATOR_VALOR).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation:
        return "0" + separador + "00"
    return f"{novo:.2f}".replace(".", separador)


def tornar_falso(texto: str) -> str:
    """Devolve o OFX com os dados pessoais trocados por dados inventados."""
    ids: dict[str, str] = {}

    def trocar(achado: re.Match[str]) -> str:
        tag, valor = achado.group(1), achado.group(2)
        nome = tag.upper()
        if nome == "FITID":  # cada id vira um número de série (mantém a unicidade)
            novo = ids.setdefault(valor, f"F{len(ids) + 1:06d}")
        elif nome in TEXTO:
            novo = _texto_falso(valor)
        elif nome in VALOR:
            novo = _valor_falso(valor)
        else:
            novo = _forma(valor)
        return f"<{tag}>{novo}"

    return PADRAO.sub(trocar, texto)


def numeros_longos_restantes(texto: str) -> int:
    """Conta números de 9+ dígitos fora das linhas de data (possível CPF/conta)."""
    total = 0
    for linha in texto.splitlines():
        if "<DT" in linha.upper():
            continue
        # números só de 9 são os que o próprio script inventou
        total += sum(1 for n in re.findall(r"\d{9,}", linha) if set(n) != {"9"})
    return total


def main(argumentos: list[str]) -> int:
    """Lê o arquivo de entrada e grava a cópia falsa."""
    if len(argumentos) != 2:
        print("Uso: ofx_para_falso.py entrada.ofx saida_falsa.ofx")
        return 2
    entrada, saida = Path(argumentos[0]), Path(argumentos[1])
    if entrada.resolve() == saida.resolve():
        print("A saída não pode ser o mesmo arquivo da entrada.")
        return 2
    falso = tornar_falso(entrada.read_bytes().decode("latin-1"))
    saida.write_bytes(falso.encode("latin-1", errors="replace"))
    restantes = numeros_longos_restantes(falso)
    print(f"Pronto: {saida}")
    if restantes:
        print(f"ATENÇÃO: sobraram {restantes} número(s) longo(s). Confira o arquivo antes de me mandar.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
