"""Mostra, corrige e aprova a FICHA de um contrato. Só você marca a ficha como revisada.

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.revisar_contrato APELIDO                  # mostra a ficha
    .\\.venv\\Scripts\\python -m scripts.revisar_contrato APELIDO --aprovar        # marca como revisada
    .\\.venv\\Scripts\\python -m scripts.revisar_contrato APELIDO --substituir ficha.json
        (o arquivo .json fica em PASTA_DADOS/entrada; a ficha volta a exigir aprovação)

A ficha só tem números e prazos (nada pessoal), então é seguro mostrar aqui. Confira cada
campo contra o contrato: é aqui que um erro custa caro. Sem aprovar, nenhum cálculo é feito.
"""

import sys

from pydantic import ValidationError

from grammateus.modulos.contratos import modelos as _modelos  # noqa: F401 - cria as tabelas
from grammateus.modulos.contratos.esquemas import Ficha
from grammateus.modulos.contratos.servicos import fichas
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao
from grammateus.nucleo.erros import ErroDeNegocio
from grammateus.nucleo.migracoes import migrar
from scripts.comum import ArquivoDeEntradaInvalido, resolver_arquivo

USO = "Uso: python -m scripts.revisar_contrato APELIDO [--aprovar | --substituir ARQUIVO.json]"


def main(argumentos: list[str], config: Configuracao | None = None) -> int:
    """Devolve 0 se deu certo, 1 se não deu, 2 se o uso está errado."""
    if not argumentos:
        print(USO)
        return 2
    apelido = argumentos[0]
    acao = argumentos[1] if len(argumentos) > 1 else None
    uso_certo = (
        (acao is None and len(argumentos) == 1)
        or (acao == "--aprovar" and len(argumentos) == 2)
        or (acao == "--substituir" and len(argumentos) == 3)
    )
    if not uso_certo:
        print(USO)
        return 2
    sessao = None
    try:
        config = config or carregar_configuracao()
        motor = criar_motor(config.caminho_banco)
        migrar(motor, config.caminho_banco, config.agora_local())
        sessao = criar_fabrica_sessao(motor)()
        if acao == "--aprovar":
            fichas.aprovar_ficha(sessao, apelido)
            sessao.commit()
            print("Ficha marcada como revisada. Agora os cálculos funcionam.")
            return 0
        if acao == "--substituir":
            nova = Ficha.model_validate_json(resolver_arquivo(config.pasta_entrada, argumentos[2]).read_bytes())
            fichas.substituir_ficha(sessao, apelido, nova)
            sessao.commit()
            print("Ficha substituída. Confira e aprove com --aprovar.")
            return 0
        contrato = fichas.obter_contrato(sessao, apelido)
        print(f"Contrato: {contrato.apelido} ({contrato.tipo}), revisada: {'sim' if contrato.ficha_revisada else 'NÃO'}")
        print(Ficha.model_validate_json(contrato.ficha_json).model_dump_json(indent=2))
        return 0
    except ValidationError as erro:
        campos = sorted({".".join(str(p) for p in e["loc"]) or "(objeto)" for e in erro.errors()})
        print("Não alterei nada: a ficha tem campos inválidos: " + ", ".join(campos) + ".")
        return 1
    except (ErroDeNegocio, ArquivoDeEntradaInvalido, ConfiguracaoInvalida) as erro:
        print(f"Não alterei nada: {erro}")
        return 1
    except Exception as erro:  # noqa: BLE001 - sem detalhes na tela (privacidade)
        print(f"Não alterei nada: erro inesperado ({type(erro).__name__}). Detalhes omitidos.")
        return 1
    finally:
        if sessao is not None:
            sessao.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
