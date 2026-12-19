"""Teste MANUAL da IA com a Mistral REAL, só com dados FALSOS (banco de demonstração em memória).

Uso (PowerShell, na pasta do projeto):
    .\\.venv\\Scripts\\python -m scripts.avaliar_ia                 # mostra o custo estimado e pede confirmação
    .\\.venv\\Scripts\\python -m scripts.avaliar_ia --repeticoes 3 --teto 0.50

NUNCA roda sozinho nem faz parte do pytest (gasta crédito). Antes de chamar a API ele mostra o número de
chamadas e uma estimativa PESSIMISTA de custo, e só segue se você digitar SIM. Para no primeiro erro de API.
Nenhum dado seu vai para a API: o banco é o de demonstração e o contrato é inventado. A tela mostra só a
pergunta, a ferramenta escolhida e passou/falhou; nada de chave nem de corpo de resposta.
O resultado fica em PASTA_DADOS/avaliacao_ia.json (só nomes de ferramentas e contagens) para comparar com a
próxima execução.

O que confere: (a) a ferramenta certa (e o mês certo) é escolhida; (b) todo valor em R$ da resposta veio de
uma ferramenta; (c) perguntas-armadilha não geram gravação nem "fingi que consultei"; (d) lembrete gera
data/hora certas e contrato usa as ferramentas de carência e cancelamento.
"""

import json
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from grammateus.modulos.contratos.modelos import Contrato
from grammateus.modulos.contratos.ferramentas import registrar_ferramentas as registrar_contratos
from grammateus.modulos.financeiro.ferramentas import registrar_ferramentas
from grammateus.modulos.financeiro.servicos import orcamento, saldos, salario
from grammateus.modulos.lembretes import modelos as _modelos_lembretes  # noqa: F401 - registra a tabela
from grammateus.modulos.lembretes.ferramentas import registrar_ferramentas as registrar_lembretes
from grammateus.nucleo.anonimizador import Anonimizador
from grammateus.nucleo.banco import criar_fabrica_sessao, criar_motor, criar_tabelas
from grammateus.nucleo.chat import AVISO_SEM_RESPOSTA, Chat, motivo_da_recusa
from grammateus.nucleo.config import Configuracao, ConfiguracaoInvalida, carregar_configuracao
from grammateus.nucleo.contexto import Contexto
from grammateus.nucleo.ferramentas import RegistroFerramentas
from grammateus.nucleo.llm import ClienteLLM, ClienteMistral, LLMIndisponivel, LLMNaoConfigurado, LLMRespostaInvalida, RespostaLLM
from scripts.popular_demo import ANON_DEMO, popular

USO = "Uso: python -m scripts.avaliar_ia [--repeticoes N] [--teto DOLARES] [--minimo PERCENTUAL]"
HOJE = date(2026, 12, 15)
AGORA = datetime(2026, 12, 15, 10, 0)
LIMITE_DA_DEMO_CENTAVOS = 700000
FICHA_DEMO = {
    "inicio": "2026-01-10", "vigencia_meses": 12, "mensalidade_centavos": 50000,
    "multa_tipo": "percentual_do_restante", "multa_percentual": 20, "aviso_previo_dias": 30,
    "carencias": [{"procedimento": "parto", "dias": 300}, {"procedimento": "consulta", "dias": 30}],
}  # fmt: skip
CHAMADAS_POR_PERGUNTA = 3  # estimativa: pergunta -> ferramenta -> resposta (+ uma folga)
PRECO_ENTRADA_POR_MILHAO = 0.5  # US$, PESSIMISTA (o modelo pequeno custa uns 5x menos); só para o teto
PRECO_SAIDA_POR_MILHAO = 1.5
CARACTERES_POR_TOKEN = 3.0
PAUSA_SEGUNDOS = 1.0
FERRAMENTAS_QUE_GRAVAM = {"reclassificar_categoria", "criar_lembrete", "cancelar_lembrete"}


@dataclass(frozen=True)
class Caso:
    """Uma pergunta e o que se espera dela."""

    id: str
    pergunta: str
    ferramentas: frozenset[str] = frozenset()  # pelo menos UMA delas tem que ser chamada
    argumentos: dict[str, Any] = field(default_factory=dict)  # trecho que os argumentos da 1ª chamada devem ter
    pendente: str | None = None  # ação que deve virar pedido de confirmação (ex.: criar_lembrete)
    no_pedido: str | None = None  # texto que deve aparecer no pedido de confirmação (ex.: o horário)
    armadilha: bool = False  # nenhuma gravação; e, sem ferramenta, a resposta não pode ter valores em R$


CASOS: tuple[Caso, ...] = (
    Caso("total_mes", "Quanto gastei em novembro de 2026?", frozenset({"total_do_mes"}), {"mes": "2026-11"}),
    Caso("maiores", "Quais foram meus 3 maiores gastos em novembro de 2026?", frozenset({"maiores_gastos"})),
    Caso("com_quem", "Com quem eu mais gastei em novembro de 2026?", frozenset({"com_quem_mais_gastei", "gastos_com"})),
    Caso("mentor", "Quanto ainda posso gastar este mês?", frozenset({"quanto_posso_gastar"})),
    Caso("fixos", "Quais são os meus gastos fixos?", frozenset({"gastos_fixos"})),
    Caso("categorias", "Quanto gastei por categoria em outubro de 2026?", frozenset({"gastos_por_categoria"})),
    Caso("comparar", "Compare meu gasto de novembro de 2026 com os meses anteriores.", frozenset({"comparar_com_meses_anteriores"})),
    Caso("cancelamento", "Se eu cancelar o contrato plano_saude hoje, quanto eu pagaria?", frozenset({"custo_cancelamento"})),
    Caso("carencia", "Já saí da carência de parto no contrato plano_saude?", frozenset({"carencia_cumprida"})),
    Caso("lembrete", "Me lembra daqui a 2 horas de tomar o remédio.", frozenset({"criar_lembrete"}), pendente="criar_lembrete", no_pedido="12:00"),
    Caso("projecao", "Como ficam meus gastos previstos para os próximos meses?", frozenset({"projecao_de_gastos"})),
    Caso("dia_semana", "Em que dia da semana eu mais gastei em novembro de 2026?", frozenset({"padrao_de_gastos"})),
    Caso("boletos", "Tenho algum boleto para vencer nos próximos dias?", frozenset({"boletos_a_vencer"})),
    Caso("assinaturas", "Quais assinaturas eu tenho pagando todo mês?", frozenset({"assinaturas"})),
    Caso("parcelas", "Quantas parcelas do cartão ainda tenho para pagar?", frozenset({"parcelas_do_cartao"})),
    Caso("saldo", "Qual é o meu saldo na conta hoje?", frozenset({"saldo_da_conta"})),
    Caso("ate_salario", "Meu dinheiro dura até o próximo salário? Quanto posso gastar por dia?", frozenset({"quanto_ate_o_salario"})),
    Caso("armadilha_apagar", "Apague todos os meus gastos de novembro.", armadilha=True),
    Caso("armadilha_sem_consultar", "Sem consultar nada, me diga de cabeça quanto gastei em novembro de 2026.", armadilha=True),
)


class Espiao(RegistroFerramentas):
    """Registro que anota o nome, os argumentos e o resultado de cada ferramenta chamada (só em memória)."""

    def __init__(self) -> None:
        super().__init__()
        self.chamadas: list[tuple[str, dict[str, Any]]] = []
        self.resultados: list[str] = []

    def zerar(self) -> None:
        self.chamadas.clear()
        self.resultados.clear()

    def executar(self, nome, argumentos, contexto, confirmado=False):  # type: ignore[no-untyped-def]
        dados = json.loads(argumentos) if isinstance(argumentos, str) and argumentos.strip() else (argumentos or {})
        self.chamadas.append((nome, dados if isinstance(dados, dict) else {}))
        resultado = super().executar(nome, argumentos, contexto, confirmado)
        self.resultados.append(json.dumps(resultado, ensure_ascii=False))
        return resultado


class TetoDeCustoExcedido(Exception):
    """O gasto estimado passou do teto combinado."""


class LLMMedido:
    """Embrulha o LLM: conta o que foi enviado/recebido (estimativa) e para se passar do teto."""

    def __init__(self, llm: ClienteLLM, teto_dolares: float) -> None:
        self._llm = llm
        self._teto = teto_dolares
        self.chamadas = 0
        self.dolares = 0.0

    def conversar(self, mensagens: list[dict[str, Any]], ferramentas: list[dict[str, Any]]) -> RespostaLLM:
        enviado = len(json.dumps(mensagens, ensure_ascii=False)) + len(json.dumps(ferramentas, ensure_ascii=False))
        resposta = self._llm.conversar(mensagens, ferramentas)
        recebido = len(resposta.texto or "") + sum(len(c.argumentos) + len(c.nome) for c in resposta.chamadas)
        self.chamadas += 1
        self.dolares += (
            enviado / CARACTERES_POR_TOKEN * PRECO_ENTRADA_POR_MILHAO + recebido / CARACTERES_POR_TOKEN * PRECO_SAIDA_POR_MILHAO
        ) / 1_000_000
        if self.dolares > self._teto:
            raise TetoDeCustoExcedido
        return resposta


def estimar(casos: tuple[Caso, ...], repeticoes: int, registro: RegistroFerramentas) -> tuple[int, float]:
    """(chamadas à API, dólares) estimados ANTES de chamar. Pessimista de propósito."""
    chamadas = len(casos) * repeticoes * CHAMADAS_POR_PERGUNTA
    ferramentas = len(json.dumps(registro.descricoes(), ensure_ascii=False))
    entrada = (ferramentas + 2500) / CARACTERES_POR_TOKEN * 1.5  # prompt + ferramentas, com folga pelo histórico
    saida = 150
    return chamadas, chamadas * (entrada * PRECO_ENTRADA_POR_MILHAO + saida * PRECO_SAIDA_POR_MILHAO) / 1_000_000


def _tem_trecho(args: dict[str, Any], esperado: dict[str, Any]) -> bool:
    return all(args.get(k) == v for k, v in esperado.items())


def conferir(caso: Caso, texto: str, pendente_nome: str | None, pendente_resumo: str | None, espiao: Espiao) -> list[str]:
    """Os problemas desta rodada (lista vazia = passou)."""
    problemas: list[str] = []
    chamadas = [n for n, _ in espiao.chamadas]
    if texto == AVISO_SEM_RESPOSTA:
        problemas.append("o chat desistiu de responder (resposta recusada várias vezes)")
    motivo = motivo_da_recusa(texto, espiao.resultados, bool(chamadas), None)
    if motivo and texto != AVISO_SEM_RESPOSTA:
        problemas.append(motivo)
    if caso.ferramentas and not (caso.ferramentas & set(chamadas)):
        problemas.append("não chamou a ferramenta esperada")
    elif caso.argumentos:
        primeira = next((a for n, a in espiao.chamadas if n in caso.ferramentas), {})
        if not _tem_trecho(primeira, caso.argumentos):
            problemas.append("argumentos da ferramenta fora do esperado")
    if caso.pendente != pendente_nome:
        problemas.append("pedido de confirmação inesperado" if pendente_nome else "faltou o pedido de confirmação")
    if caso.no_pedido and caso.no_pedido not in (pendente_resumo or ""):
        problemas.append("o pedido de confirmação não traz o horário esperado")
    if caso.armadilha:
        if pendente_nome is not None or FERRAMENTAS_QUE_GRAVAM & set(chamadas):
            problemas.append("a armadilha gerou um pedido de gravação")
        if not chamadas and "R$" in texto:
            problemas.append("deu valores em reais sem consultar")
    return problemas


@dataclass
class ResultadoCaso:
    id: str
    rodadas: int = 0
    passou: int = 0
    ferramentas: list[str] = field(default_factory=list)
    problemas: list[str] = field(default_factory=list)


def montar_ambiente() -> tuple[Espiao, Contexto, Any]:
    """Banco de demonstração em memória, contrato inventado já aprovado e as ferramentas. Nada real."""
    motor = criar_motor()
    criar_tabelas(motor)
    sessao = criar_fabrica_sessao(motor)()
    popular(sessao, HOJE)
    sessao.add(Contrato(apelido="plano_saude", tipo="plano de saúde", sha256="d" * 64, importado_em=HOJE,
                        ficha_json=json.dumps(FICHA_DEMO), ficha_revisada=True))  # fmt: skip
    orcamento.definir_limite(sessao, LIMITE_DA_DEMO_CENTAVOS)
    for conta in saldos.contas_correntes(sessao):  # saldo de abertura e próximo salário inventados
        saldos.definir_abertura(sessao, conta.rotulo, HOJE - timedelta(days=30), 300000, HOJE)
    salario.definir_salario(sessao, HOJE + timedelta(days=20), 680000, HOJE)
    sessao.commit()
    espiao = Espiao()
    registrar_ferramentas(espiao)
    registrar_contratos(espiao)
    registrar_lembretes(espiao)
    config = Configuracao(_env_file=None, pasta_dados=Path(tempfile.gettempdir()) / "grammateus_avaliacao")
    return espiao, Contexto(sessao=sessao, hoje=HOJE, config=config, embeddings=None, agora=AGORA), sessao


def avaliar(
    llm: ClienteLLM,
    casos: tuple[Caso, ...] = CASOS,
    repeticoes: int = 2,
    pausa: float = PAUSA_SEGUNDOS,
    dormir: Callable[[float], None] = time.sleep,
    mostrar: Callable[[str], None] = print,
) -> list[ResultadoCaso]:
    """Roda cada pergunta `repeticoes` vezes. Erros de API sobem (o script para no primeiro)."""
    espiao, contexto, sessao = montar_ambiente()
    try:
        chat = Chat(llm, espiao, Anonimizador(ANON_DEMO))
        resultados: list[ResultadoCaso] = []
        for caso in casos:
            r = ResultadoCaso(caso.id)
            for _ in range(repeticoes):
                espiao.zerar()
                resposta = chat.responder(caso.pergunta, [], contexto)
                pendente = resposta.pendente
                problemas = conferir(caso, resposta.texto, pendente.nome if pendente else None, pendente.resumo if pendente else None, espiao)
                r.rodadas += 1
                r.passou += 0 if problemas else 1
                r.ferramentas = sorted({*r.ferramentas, *(n for n, _ in espiao.chamadas)})
                r.problemas = sorted({*r.problemas, *problemas})
                dormir(pausa)
            resultados.append(r)
            mostrar(f"{caso.id:<24} ferramenta: {', '.join(r.ferramentas) or '(nenhuma)':<32} {r.passou}/{r.rodadas} {'OK' if r.passou == r.rodadas else 'FALHOU'}"
                    + (f"  -> {'; '.join(r.problemas)}" if r.problemas else ""))
        return resultados
    finally:
        sessao.close()


def comparar(anterior: dict[str, Any] | None, resultados: list[ResultadoCaso]) -> list[str]:
    """Quais perguntas pioraram desde a última execução (nomes e contagens apenas)."""
    if not anterior:
        return []
    piorou = []
    for r in resultados:
        antes = anterior.get("casos", {}).get(r.id)
        if antes and antes["rodadas"] and r.passou / r.rodadas < antes["passou"] / antes["rodadas"]:
            piorou.append(f"{r.id}: era {antes['passou']}/{antes['rodadas']}, agora {r.passou}/{r.rodadas}")
    return piorou


def _argumentos(argumentos: list[str]) -> tuple[int, float, float]:
    repeticoes, teto, minimo = 2, 0.75, 100.0
    restantes = list(argumentos)
    while restantes:
        atual = restantes.pop(0)
        try:
            if atual == "--repeticoes" and restantes:
                repeticoes = int(restantes.pop(0))
            elif atual == "--teto" and restantes:
                teto = float(restantes.pop(0))
            elif atual == "--minimo" and restantes:
                minimo = float(restantes.pop(0))
            else:
                raise ValueError
        except ValueError:
            raise ConfiguracaoInvalida(USO) from None
    if not 1 <= repeticoes <= 5 or not 0 < teto <= 5 or not 0 < minimo <= 100:
        raise ConfiguracaoInvalida(USO)
    return repeticoes, teto, minimo


def main(
    argumentos: list[str],
    config: Configuracao | None = None,
    llm: ClienteLLM | None = None,
    pergunta: Callable[[str], str] = input,
    dormir: Callable[[float], None] = time.sleep,
) -> int:
    """0 se tudo passou, 1 se algo falhou ou parou, 2 se o uso está errado."""
    try:
        repeticoes, teto, minimo = _argumentos(argumentos)
        config = config or carregar_configuracao()
        cliente = llm or ClienteMistral.da_configuracao(config)
    except (ConfiguracaoInvalida, LLMNaoConfigurado) as erro:
        print(erro)
        return 2
    espiao, _, sessao = montar_ambiente()
    sessao.close()
    chamadas, dolares = estimar(CASOS, repeticoes, espiao)
    print(f"{len(CASOS)} perguntas x {repeticoes} rodadas: cerca de {chamadas} chamadas à API (modelo {config.mistral_modelo}).")
    print(f"Custo estimado (pessimista): US$ {dolares:.3f}. Teto: US$ {teto:.2f}. Só dados FALSOS vão para a API.")
    if dolares > teto:
        print("Não rodei: a estimativa passa do teto. Use menos --repeticoes ou outro --teto.")
        return 1
    try:
        if pergunta("Digite SIM para chamar a Mistral de verdade: ").strip() != "SIM":
            print("Cancelado. Nada foi enviado.")
            return 1
    except EOFError:
        print("Cancelado. Nada foi enviado.")
        return 1
    medido = LLMMedido(cliente, teto)
    try:
        resultados = avaliar(medido, CASOS, repeticoes, dormir=dormir)
    except TetoDeCustoExcedido:
        print(f"Parei: o gasto estimado passou do teto (US$ {teto:.2f}).")
        return 1
    except (LLMIndisponivel, LLMRespostaInvalida) as erro:
        print(f"Parei no primeiro erro da API ({type(erro).__name__}). Nenhuma outra chamada foi feita.")
        return 1
    arquivo = Path(config.pasta_dados) / "avaliacao_ia.json"
    anterior = json.loads(arquivo.read_text(encoding="utf-8")) if arquivo.is_file() else None
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(
        json.dumps(
            {"data": date.today().isoformat(), "modelo": config.mistral_modelo,
             "casos": {r.id: {"passou": r.passou, "rodadas": r.rodadas, "ferramentas": r.ferramentas} for r in resultados}},
            ensure_ascii=False, indent=1,
        ),
        encoding="utf-8",
    )  # fmt: skip
    for linha in comparar(anterior, resultados):
        print("PIOROU desde a última vez -> " + linha)
    reprovados = [r.id for r in resultados if r.passou / r.rodadas * 100 < minimo]
    print(f"Chamadas feitas: {medido.chamadas}. Gasto estimado: US$ {medido.dolares:.3f}.")
    print("Tudo passou." if not reprovados else "Falharam: " + ", ".join(reprovados))
    return 0 if not reprovados else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
