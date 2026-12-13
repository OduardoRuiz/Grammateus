"""Escreve valores em reais para a resposta (ex.: 'R$ 1.234,56')."""


def formatar_reais(centavos: int) -> str:
    """Converte centavos inteiros em texto, com ponto de milhar e vírgula decimal."""
    sinal = "-" if centavos < 0 else ""
    reais, resto = divmod(abs(centavos), 100)
    return f"{sinal}R$ {reais:,}".replace(",", ".") + f",{resto:02d}"
