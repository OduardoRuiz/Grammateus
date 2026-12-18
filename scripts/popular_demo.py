"""Cria um banco de DEMONSTRAÇÃO com 12 meses de dados inventados (nada é seu).

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.popular_demo            # cria
    .\\.venv\\Scripts\\python -m scripts.popular_demo --refazer  # apaga o de demonstração e recria

O banco fica em PASTA_DADOS/demo/banco_demo.sqlite, separado do banco real (que nunca é
tocado). Usa os importadores de verdade (OFX e fatura xlsx), então testa o caminho todo,
inclusive a anonimização. Os dados são sempre os mesmos para a mesma data de "hoje".
"""

import calendar
import random
import sys
from datetime import date

from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from grammateus.modulos.financeiro.servicos.consultas import meses_anteriores
from grammateus.modulos.financeiro.servicos.importacao import importar_ofx
from grammateus.modulos.financeiro.servicos.importacao_cartao import importar_fatura
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.migracoes import migrar
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao
from scripts.dados_falsos import fatura_exemplo, montar_ofx, serial_excel

MESES_COMPLETOS = 12
SEM_CARTAO_NOS_PRIMEIROS = 3  # os meses mais antigos ficam sem fatura do cartão, para exercitar a regra
ANON_DEMO = {"conta_demo": "98765-4", "cartao_demo": "7777", "nome_demo": "Beltrano Álvaro+de Tal Souza"}
USO = "Uso: python -m scripts.popular_demo [--refazer]"

Compra = tuple[date, str, int]  # dia, descrição, centavos (compra positiva; crédito negativo)
LancamentoBanco = tuple[date, int, str]  # dia, centavos (saída negativa), memo


class ResultadoDemo(BaseModel):
    """Contagens do que foi criado (sem valores)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    meses: int
    lancamentos_banco: int
    lancamentos_cartao: int


def _dia(ano: int, mes: int, dia: int) -> date:
    """O dia pedido, ou o último do mês se ele não existir (31 em abril)."""
    return date(ano, mes, min(dia, calendar.monthrange(ano, mes)[1]))


def _mes_anterior(ano: int, mes: int) -> tuple[int, int]:
    return (ano - 1, 12) if mes == 1 else (ano, mes - 1)


def _compras_do_cartao(ano: int, mes: int) -> list[Compra]:
    """As compras do cartão do mês: assinaturas fixas, gastos variáveis e um ou outro fora do comum."""
    sorteio = random.Random(f"demo-cartao-{ano}-{mes:02d}")
    compras: list[Compra] = [
        (_dia(ano, mes, 5), "Spotify Stockholm", 3190),
        (_dia(ano, mes, 9), "Apple.com/Bill", 1990),
        (_dia(ano, mes, 12), "Netflix Com", 5590),
    ]
    compras += [(_dia(ano, mes, sorteio.randint(1, 28)), "Uber *Trip", sorteio.randint(1200, 4500)) for _ in range(sorteio.randint(4, 8))]
    compras += [(_dia(ano, mes, sorteio.randint(1, 28)), "Ifood *Restaurante", sorteio.randint(2500, 9000)) for _ in range(sorteio.randint(3, 6))]
    compras += [(_dia(ano, mes, sorteio.randint(1, 28)), "Petz Digital", sorteio.randint(6000, 27000)) for _ in range(sorteio.randint(1, 2))]
    if mes % 2 == 0:
        compras.append((_dia(ano, mes, sorteio.randint(1, 28)), "Cinema Center", sorteio.randint(5000, 9000)))
    if mes % 3 == 1:
        compras.append((_dia(ano, mes, sorteio.randint(1, 28)), "Loja Eletro Top", sorteio.randint(59900, 89900)))  # fora do comum
    if mes % 4 == 2:
        compras.append((_dia(ano, mes, 20), "Estorno Petz Digital", -2500))
    if mes % 3 == 0:
        compras.append((_dia(ano, mes, 15), "Pagamento Com Saldo", -sorteio.randint(1000, 5000)))  # o importador ignora
    return sorted(compras, key=lambda c: c[0])


def _total_do_cartao(ano: int, mes: int) -> int:
    """Soma das compras (sem o 'Pagamento Com Saldo'), em centavos: é o que a fatura cobra."""
    return sum(valor for _, descricao, valor in _compras_do_cartao(ano, mes) if not descricao.startswith("Pagamento"))


def _lancamentos_do_banco(ano: int, mes: int) -> list[LancamentoBanco]:
    """O extrato do mês: salário, contas fixas, gastos variáveis, transferências e a fatura."""
    sorteio = random.Random(f"demo-banco-{ano}-{mes:02d}")

    def com_data(dia: date, memo: str) -> str:
        return f"{memo} {dia:%d %m}"

    def quando() -> date:
        return _dia(ano, mes, sorteio.randint(1, 28))

    lanc: list[LancamentoBanco] = [
        (_dia(ano, mes, 5), 680000, "TED SALARIO EMPRESA ALFA"),
        (_dia(ano, mes, 8), -52000, "PAG BOLETO CONDOMINIO VISTA"),
        (_dia(ano, mes, 10), -185000, com_data(_dia(ano, mes, 10), "PIX TRANSF IMOBILIARIA SOL")),
        (_dia(ano, mes, 15), -sorteio.randint(16500, 21500), "PAG BOLETO ENEL"),
        (_dia(ano, mes, 18), -sorteio.randint(6000, 14500), "PAG BOLETO COMGAS"),
        (_dia(ano, mes, 20), -11990, "DA INTERNET FIBRA"),
        (_dia(ano, mes, 22), -8990, "DA SEGURO VIDA SOL"),
    ]  # fmt: skip
    lojas = ("MERCADO BOM", "SUPERMERCADO CENTRAL", "PADARIA ESTRELA")
    for _ in range(sorteio.randint(6, 9)):
        dia = quando()
        lanc.append((dia, -sorteio.randint(1800, 32000), com_data(dia, f"PIX QRS {sorteio.choice(lojas)}")))
    for _ in range(sorteio.randint(1, 3)):
        lanc.append((quando(), -sorteio.randint(2500, 18000), "DA FARMACIA SOL"))
    for _ in range(sorteio.randint(2, 4)):
        dia = quando()
        lanc.append((dia, -sorteio.randint(9000, 22000), com_data(dia, "PIX QRS POSTO IPIRANGA")))
    pessoas = ("FLAVIO", "MARIA SILVA", "JOAO PEREIRA")
    for _ in range(sorteio.randint(2, 4)):
        dia = quando()
        lanc.append((dia, -sorteio.randint(2000, 30000), com_data(dia, f"PIX TRANSF {sorteio.choice(pessoas)}")))
    if mes % 4 == 0:
        lanc.append((_dia(ano, mes, 25), -sorteio.randint(3000, 9000), "JUROS LIMITE DA CONTA"))
        lanc.append((_dia(ano, mes, 25), -sorteio.randint(100, 600), "IOF"))
    if mes % 5 == 0:  # transferência para si mesmo: o nome (abreviado) precisa ser anonimizado
        lanc.append((_dia(ano, mes, 3), -50000, com_data(_dia(ano, mes, 3), "PIX TRANSF BELTRANO A T SOUZA")))
    if mes % 6 == 0:
        lanc.append((_dia(ano, mes, 12), 4500, com_data(_dia(ano, mes, 12), "DEV PIX MARIA SILVA")))
    ano_ant, mes_ant = _mes_anterior(ano, mes)
    lanc.append((_dia(ano, mes, 14), -_total_do_cartao(ano_ant, mes_ant), "FATURA PAGA"))
    return sorted(lanc, key=lambda x: x[0])


def _meses_do_demo(hoje: date) -> list[tuple[int, int]]:
    """Os 12 meses completos antes de 'hoje' (do mais antigo ao mais novo) e o mês de hoje."""
    anteriores = [(p.inicio.year, p.inicio.month) for p in reversed(meses_anteriores(hoje, MESES_COMPLETOS))]
    return [*anteriores, (hoje.year, hoje.month)]


def _fatura_do_mes(ano: int, mes: int, hoje: date) -> bytes | None:
    """A fatura xlsx do mês (só até 'hoje'), ou None se ainda não houve compra."""
    compras = [c for c in _compras_do_cartao(ano, mes) if c[0] <= hoje]
    if not compras:
        return None
    subtotal = sum(v for _, d, v in compras if not d.startswith("Pagamento"))
    lancamentos = [(serial_excel(dia), descricao, valor / 100) for dia, descricao, valor in compras]
    return fatura_exemplo(lancamentos, final="7777", subtotal=subtotal / 100)


def popular(sessao: Session, hoje: date) -> ResultadoDemo:
    """Importa 13 meses de extrato e (a partir do 4º mês) de fatura. Quem chama faz o commit."""
    anonimizador = Anonimizador(ANON_DEMO)
    meses = _meses_do_demo(hoje)
    banco = cartao = 0
    for posicao, (ano, mes) in enumerate(meses):
        lanc = [x for x in _lancamentos_do_banco(ano, mes) if x[0] <= hoje]
        banco += importar_ofx(sessao, anonimizador, montar_ofx("98765-4", lanc), hoje).novas
        fatura = _fatura_do_mes(ano, mes, hoje) if posicao >= SEM_CARTAO_NOS_PRIMEIROS else None
        if fatura is not None:
            cartao += importar_fatura(sessao, anonimizador, fatura, hoje).novas
    return ResultadoDemo(meses=len(meses), lancamentos_banco=banco, lancamentos_cartao=cartao)


def main(argumentos: list[str], config: Configuracao | None = None, hoje: date | None = None) -> int:
    """Cria o banco de demonstração. Devolve 0 se deu certo, 1 se não, 2 se uso errado."""
    if any(a != "--refazer" for a in argumentos) or len(argumentos) > 1:
        print(USO)
        return 2
    sessao = motor = None
    try:
        config = config or carregar_configuracao()
        caminho = config.pasta_dados / "demo" / "banco_demo.sqlite"
        if caminho.exists():
            if not argumentos:
                print("Não criei nada: o banco de demonstração já existe. Use --refazer para recriar.")
                return 1
            for sufixo in ("", "-wal", "-shm"):  # só os arquivos do banco de DEMONSTRAÇÃO
                caminho.with_name(caminho.name + sufixo).unlink(missing_ok=True)
        motor = criar_motor(caminho)
        migrar(motor, caminho, config.agora_local())
        sessao = criar_fabrica_sessao(motor)()
        resultado = popular(sessao, hoje or date.today())
        sessao.commit()
    except ConfiguracaoInvalida as erro:
        print(f"Não criei nada: {erro}")
        return 1
    except Exception as erro:  # noqa: BLE001 - sem detalhes na tela (privacidade)
        print(f"Não criei nada: erro inesperado ({type(erro).__name__}). Detalhes omitidos.")
        return 1
    finally:
        if sessao is not None:
            sessao.close()
        if motor is not None:
            motor.dispose()  # solta o arquivo (no Windows ele ficaria preso)
    print(
        f"Banco de demonstração criado em PASTA_DADOS/demo: {resultado.meses} meses, "
        f"{resultado.lancamentos_banco} lançamentos do banco e {resultado.lancamentos_cartao} do cartão."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
