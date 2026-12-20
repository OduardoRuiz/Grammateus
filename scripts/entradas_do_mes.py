"""Lista no terminal as ENTRADAS (valores positivos, sem estorno do cartão) de um mês, só leitura, dos dados já anonimizados.

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.entradas_do_mes            # mês atual
    .\\.venv\\Scripts\\python -m scripts.entradas_do_mes 2026-11    # outro mês (AAAA-MM)
"""

import re
import sqlite3
import sys

from grammateus.modulos.financeiro.servicos.memo import OPERACAO_ESTORNO_CARTAO
from grammateus.nucleo.config import ConfiguracaoInvalida, carregar_configuracao

USO = "Uso: python -m scripts.entradas_do_mes [AAAA-MM]"


def _reais(centavos: int) -> str:
    """12345 -> 'R$ 123,45'."""
    texto = f"{centavos / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {texto}"


def main(argumentos: list[str]) -> int:
    """Devolve 0 se listou, 2 se o uso está errado, 1 se não deu."""
    if len(argumentos) > 1 or (argumentos and not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", argumentos[0])):
        print(USO)
        return 2
    try:
        config = carregar_configuracao()
        mes = argumentos[0] if argumentos else config.agora_local().strftime("%Y-%m")
        con = sqlite3.connect(f"file:{config.caminho_banco.as_posix()}?mode=ro", uri=True)
        linhas = con.execute(
            "select t.data, c.rotulo, t.valor_centavos, t.descricao from transacoes t join contas c on c.id = t.conta_id "
            "where t.valor_centavos > 0 and t.operacao != ? and substr(t.data, 1, 7) = ? order by t.data, t.id",
            (OPERACAO_ESTORNO_CARTAO, mes),
        ).fetchall()
        con.close()
    except (ConfiguracaoInvalida, sqlite3.Error) as erro:
        print(f"Não consegui ler: {type(erro).__name__}")
        return 1
    print(f"Entradas de {mes}: {len(linhas)}")
    for data, conta, valor, descricao in linhas:
        print(f"{data}  {_reais(valor):>14}  {conta:<12} {descricao}")
    print(f"Total: {_reais(sum(x[2] for x in linhas))}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
