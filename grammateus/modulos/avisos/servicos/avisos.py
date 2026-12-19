"""Avisos PROATIVOS pelo Telegram: limite do mês, resumo da semana, prazos de contratos e extrato velho.

O código decide e calcula (nunca a IA). 'Agora' e 'hoje' vêm de fora. Só totais e comparações vão na
mensagem (o Telegram não tem criptografia ponta a ponta): nunca nomes de terceiros nem lançamentos.
Cada aviso tem uma CHAVE guardada no banco depois de enviado, então não se repete (e, se o envio falhar,
a chave não é gravada e tenta de novo na próxima volta). Nada sai no horário de silêncio.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from grammateus.modulos.avisos.modelos import AvisoEnviado
from grammateus.modulos.contratos.esquemas import Ficha
from grammateus.modulos.contratos.modelos import Contrato
from grammateus.modulos.contratos.servicos.calculos import somar_meses
from grammateus.modulos.financeiro.modelos import ArquivoImportado
from grammateus.modulos.financeiro.servicos import boletos, comparativos, metas, orcamento, saldos
from grammateus.modulos.financeiro.servicos.consultas import periodo_do_mes, resumo_do_periodo
from grammateus.modulos.financeiro.servicos.formato import formatar_reais
from grammateus.nucleo.config import ConfigAvisos

DIA_MINIMO_ACIMA = 7  # antes disso o mês tem pouco dado e a comparação engana
HORA_DO_RESUMO = 9  # segunda-feira, a partir das 9h
SEGUNDA = 0
DIAS_ANTES_DO_BOLETO = 3  # avisa 3 dias antes, no dia e, depois, uma vez ao atrasar


@dataclass(frozen=True)
class Aviso:
    """Uma mensagem a enviar. `marca` é a chave que a identifica (já enviada = não envia de novo);
    `chaves` são todas gravadas junto (ex.: 80% e 100% numa vez só, para não avisar o 80% depois)."""

    marca: str
    chaves: tuple[str, ...]
    texto: str


def em_silencio(agora: datetime, inicio: int, fim: int) -> bool:
    """True se a hora está no horário de silêncio (que pode passar da meia-noite). inicio == fim: sem silêncio."""
    if inicio == fim:
        return False
    hora = agora.hour
    return inicio <= hora < fim if inicio < fim else hora >= inicio or hora < fim


def _percentual(gasto: int, limite: int) -> int:
    return gasto * 100 // limite


def avisos_do_limite(sessao: Session, cfg: ConfigAvisos, limite: int | None, hoje: date) -> list[Aviso]:
    """Chegou a X% do limite: avisa só a marca mais alta cruzada (as menores contam como já avisadas)."""
    if not cfg.limite or limite is None:
        return []
    situacao = orcamento.situacao_do_mes(sessao, limite, hoje)
    gasto = situacao.gasto_ate_hoje_centavos
    mes = f"{hoje.year:04d}-{hoje.month:02d}"
    cruzadas = [p for p in sorted(cfg.percentuais) if gasto * 100 >= p * limite]
    if not cruzadas:
        return []
    maior = cruzadas[-1]
    texto = (
        f"Atenção: você já usou {_percentual(gasto, limite)}% do limite do mês "
        f"({formatar_reais(gasto)} de {formatar_reais(limite)}). Faltam {situacao.dias_restantes} dias contando hoje."
    )
    return [Aviso(f"limite:{maior}:{mes}", tuple(f"limite:{p}:{mes}" for p in cruzadas), texto)]


def avisos_das_metas(sessao: Session, cfg: ConfigAvisos, hoje: date) -> list[Aviso]:
    """Chegou a X% da meta de uma categoria (mesmos percentuais do limite do mês), um aviso por categoria."""
    if not cfg.limite:
        return []
    mes = f"{hoje.year:04d}-{hoje.month:02d}"
    avisos = []
    for s in metas.situacao_das_metas(sessao, hoje):
        cruzadas = [p for p in sorted(cfg.percentuais) if s.gasto_centavos * 100 >= p * s.meta_centavos]
        if not cruzadas:
            continue
        texto = (
            f"Atenção: você já usou {s.percentual}% da meta de {s.categoria} neste mês "
            f"({formatar_reais(s.gasto_centavos)} de {formatar_reais(s.meta_centavos)})."
        )
        prefixo = f"meta:{s.categoria}"
        avisos.append(
            Aviso(f"{prefixo}:{cruzadas[-1]}:{mes}", tuple(f"{prefixo}:{p}:{mes}" for p in cruzadas), texto)
        )
    return avisos


def avisos_acima_do_normal(sessao: Session, cfg: ConfigAvisos, hoje: date) -> list[Aviso]:
    """Categoria acima do normal neste mês (regra de `comparativos`), um aviso por categoria e mês.

    Só do dia 7 em diante. Só totais: a categoria, o gasto até hoje e a média dos mesmos dias nos meses anteriores.
    """
    if not cfg.acima_do_normal or hoje.day < DIA_MINIMO_ACIMA:
        return []
    mes = f"{hoje.year:04d}-{hoje.month:02d}"
    comparacao = comparativos.comparar_mes(sessao, hoje.year, hoje.month, hoje)
    return [
        Aviso(
            f"acima:{c.categoria}:{mes}",
            (f"acima:{c.categoria}:{mes}",),
            f"Gasto acima do normal em {c.categoria}: {formatar_reais(c.atual_centavos)} neste mês até hoje, "
            f"contra uma média de {formatar_reais(c.media_anterior_centavos)} nos mesmos dias dos meses anteriores.",
        )
        for c in comparacao.categorias
        if c.acima_do_normal
    ]


def avisos_dos_boletos(sessao: Session, cfg: ConfigAvisos, hoje: date) -> list[Aviso]:
    """Boletos a pagar: 3 dias antes, no dia do vencimento e uma vez ao atrasar. Só valor e data, sem nome."""
    if not cfg.boletos:
        return []
    avisos = []
    for b in boletos.a_pagar(sessao):
        valor, quando = formatar_reais(b.valor_centavos), _data_br(b.vencimento)
        if b.vencimento == hoje + timedelta(days=DIAS_ANTES_DO_BOLETO):
            marca, texto = "3d", f"Lembrete: um boleto de {valor} vence em {DIAS_ANTES_DO_BOLETO} dias ({quando})."
        elif b.vencimento == hoje:
            marca, texto = "hoje", f"Hoje vence um boleto de {valor}."
        elif b.vencimento < hoje:
            marca, texto = "atrasado", f"Um boleto de {valor} venceu em {quando} e ainda não foi marcado como pago."
        else:
            continue
        chave = f"boleto:{b.id}:{marca}"
        avisos.append(Aviso(chave, (chave,), texto))
    return avisos


def aviso_semanal(sessao: Session, cfg: ConfigAvisos, limite: int | None, agora: datetime) -> list[Aviso]:
    """Resumo da semana: segunda-feira, a partir das 9h, uma vez por semana."""
    if not cfg.resumo_semanal or agora.weekday() != SEGUNDA or agora.hour < HORA_DO_RESUMO:
        return []
    ano, semana, _ = agora.isocalendar()
    hoje = agora.date()
    if limite is not None:
        s = orcamento.situacao_do_mes(sessao, limite, hoje)
        texto = (
            f"Resumo da semana: neste mês você já gastou {formatar_reais(s.gasto_ate_hoje_centavos)} do limite de "
            f"{formatar_reais(limite)}. Pode gastar {formatar_reais(s.por_dia_centavos)} por dia nos próximos "
            f"{s.dias_restantes} dias."
        )
    else:
        r = resumo_do_periodo(sessao, periodo_do_mes(hoje.year, hoje.month))
        texto = f"Resumo da semana: neste mês você já gastou {formatar_reais(r.gastos_centavos)}."
    chave = f"semana:{ano}-W{semana:02d}"
    return [Aviso(chave, (chave,), texto)]


def aviso_do_extrato(sessao: Session, cfg: ConfigAvisos, hoje: date) -> list[Aviso]:
    """Extrato velho: a última importação foi há mais de N dias. Avisa uma vez por 'última importação'."""
    if not cfg.extrato:
        return []
    ultima = ultima_importacao(sessao)
    if ultima is None or (hoje - ultima).days <= cfg.dias_extrato:
        return []
    texto = (
        f"Faz {(hoje - ultima).days} dias que você não importa um extrato. "
        'O "quanto posso gastar" pode estar desatualizado.'
    )
    chave = f"extrato:{ultima.isoformat()}"
    return [Aviso(chave, (chave,), texto)]


def avisos_da_conciliacao(sessao: Session, cfg: ConfigAvisos, hoje: date) -> list[Aviso]:
    """Conta com saldo de abertura que não é conferida com o banco há mais de N dias. Sem valores na mensagem."""
    if not cfg.conciliacao:
        return []
    avisos: list[Aviso] = []
    for s in saldos.situacoes(sessao, hoje):
        marco = s.ultima_data or s.abertura_data
        if marco is None or s.dias_sem_conciliar is None or s.dias_sem_conciliar <= cfg.dias_conciliacao:
            continue
        chave = f"conciliacao:{s.conta}:{marco.isoformat()}"
        texto = f"Faz {s.dias_sem_conciliar} dias que você não confere a conta {s.conta} com o banco (aba Contas, Conciliar)."
        avisos.append(Aviso(chave, (chave,), texto))
    return avisos


def ultima_importacao(sessao: Session) -> date | None:
    """O dia da última importação de extrato ou fatura (None se nunca importou)."""
    return sessao.scalar(select(func.max(ArquivoImportado.importado_em)))


def prazos_do_contrato(ficha: Ficha) -> tuple[date, date] | None:
    """(fim da vigência, último dia para avisar o cancelamento). None se a vigência é indeterminada."""
    if ficha.vigencia_meses is None:
        return None
    fim = somar_meses(ficha.inicio, ficha.vigencia_meses)
    return fim, fim.fromordinal(fim.toordinal() - ficha.aviso_previo_dias)


def _data_br(dia: date) -> str:
    return dia.strftime("%d/%m/%Y")


def avisos_dos_contratos(sessao: Session, cfg: ConfigAvisos, hoje: date) -> list[Aviso]:
    """Prazo do aviso prévio chegando, só para fichas APROVADAS. Avisa a menor marca cruzada (60, depois 30...)."""
    if not cfg.contratos:
        return []
    avisos: list[Aviso] = []
    for contrato in sessao.scalars(select(Contrato).where(Contrato.ficha_revisada.is_(True)).order_by(Contrato.apelido)):
        prazos = prazos_do_contrato(Ficha.model_validate_json(contrato.ficha_json))
        if prazos is None:
            continue
        fim, limite_do_aviso = prazos
        faltam = (limite_do_aviso - hoje).days
        cruzadas = sorted(d for d in cfg.dias_contratos if faltam <= d)
        if faltam < 0 or not cruzadas:
            continue
        menor = cruzadas[0]
        quando = "hoje" if faltam == 0 else f"em {faltam} dias"
        alvo = "o fim da vigência" if limite_do_aviso == fim else "o último dia para avisar o cancelamento"
        texto = f"Contrato {contrato.apelido}: {alvo} é {quando} ({_data_br(limite_do_aviso)}). Vigência até {_data_br(fim)}."
        chaves = tuple(f"contrato:{contrato.apelido}:{limite_do_aviso.isoformat()}:{d}" for d in cruzadas)
        avisos.append(Aviso(chaves[0], chaves, texto))
    return avisos


def enviar_avisos(
    sessao: Session,
    cfg: ConfigAvisos,
    limite_centavos: int | None,
    agora: datetime,
    enviar: Callable[[str], None],
) -> int:
    """Envia os avisos que ainda não saíram. Devolve quantos enviou. Quem chama não precisa dar commit.

    Se `enviar` falhar, a exceção sobe e o aviso (e os seguintes) ficam para a próxima volta.
    """
    if em_silencio(agora, cfg.silencio_inicio, cfg.silencio_fim):
        return 0
    hoje = agora.date()
    candidatos = [
        *avisos_do_limite(sessao, cfg, limite_centavos, hoje),
        *avisos_das_metas(sessao, cfg, hoje),
        *avisos_acima_do_normal(sessao, cfg, hoje),
        *avisos_dos_boletos(sessao, cfg, hoje),
        *aviso_semanal(sessao, cfg, limite_centavos, agora),
        *aviso_do_extrato(sessao, cfg, hoje),
        *avisos_da_conciliacao(sessao, cfg, hoje),
        *avisos_dos_contratos(sessao, cfg, hoje),
    ]
    enviados = 0
    for aviso in candidatos:
        ja = set(sessao.scalars(select(AvisoEnviado.chave).where(AvisoEnviado.chave.in_(aviso.chaves))))
        if aviso.marca in ja:
            continue
        enviar(aviso.texto)  # se falhar, nada é gravado e tenta na próxima volta
        for chave in aviso.chaves:
            if chave not in ja:
                sessao.add(AvisoEnviado(chave=chave, enviado_em=agora))
        sessao.commit()
        enviados += 1
    return enviados
