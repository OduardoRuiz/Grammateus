"""Anonimizador: troca valores pessoais por marcadores e confere que nada sobrou.

Falha fechada: se algo estiver errado, levanta exceção e quem chamou NÃO grava.
As mensagens de erro citam só o rótulo (ex.: cpf_titular), nunca o valor.
"""

import itertools
import re
import unicodedata
from collections.abc import Iterator, Mapping
from typing import NamedTuple

TAMANHO_MINIMO = 4  # chaves menores casariam com qualquer coisa
TIPOS_NUMERICOS = {"conta", "agencia", "cartao"}  # só valem isolados de outros dígitos
SENTINELA = "\x00"  # separa trechos na comparação (marcadores não juntam letras)
LIMITE_VARIACOES = 2000  # trava contra combinações de nome que explodem
LIMITE_PALAVRAS = 8  # máximo de nomes (ou sobrenomes) numa combinação
CONECTORES = {"de", "da", "do", "das", "dos", "e"}
LOGRADOUROS = (
    "rua", "r", "avenida", "av", "alameda", "al", "travessa", "tv",
    "praca", "pca", "estrada", "est", "rodovia", "rod", "largo", "lgo",
)  # fmt: skip
INFIXOS_NUMERO = ("", "n", "no", "num", "numero")  # "nº" vira "no" na chave
OCULTO = r"[*•xX#]"  # caracteres que escondem dígitos do CPF mascarado


class AnonimizacaoErro(Exception):
    """Erro base do anonimizador."""


class SemValoresRegistrados(AnonimizacaoErro):
    """Nenhum valor para anonimizar foi carregado do .env."""


class ValorInvalido(AnonimizacaoErro):
    """Um valor ou rótulo do .env não pode ser usado."""


class VazamentoDetectado(AnonimizacaoErro):
    """Um valor real ainda aparece no texto."""


class Regra(NamedTuple):
    """Um valor a anonimizar: rótulo, marcador, chave de busca e se exige fronteira."""

    rotulo: str
    marcador: str
    chave: str
    fronteira: bool


def _proximo(texto_chave: str, procurado: str, inicio: int, fronteira: bool) -> int:
    """Posição da próxima ocorrência (ou -1).

    Com fronteira, não pode estar colada em outros dígitos (zeros à esquerda valem).
    """
    while (i := texto_chave.find(procurado, inicio)) != -1:
        fim = i + len(procurado)
        j = i
        while j > 0 and texto_chave[j - 1] == "0":
            j -= 1
        antes = texto_chave[j - 1] if j > 0 else ""
        depois = texto_chave[fim] if fim < len(texto_chave) else ""
        if not fronteira or not (antes.isdigit() or depois.isdigit()):
            return i
        inicio = i + 1
    return -1


def _normalizar_caractere(caractere: str) -> str:
    """Devolve só letras e dígitos do caractere, sem acento e em minúsculas."""
    # NFKD separa o acento da letra; o acento não é alfanumérico e some no filtro.
    decomposto = unicodedata.normalize("NFKD", caractere)
    return "".join(x for x in decomposto.casefold() if x.isalnum())


def _chave(texto: str) -> str:
    """Forma comparável do texto: só letras/dígitos, sem acento, minúsculo."""
    return "".join(_normalizar_caractere(c) for c in texto)


def _palavras(texto: str) -> list[str]:
    """Separa o texto em palavras (letras e dígitos), ignorando pontuação."""
    return re.findall(r"[^\W_]+", texto)


def _conferir_tamanho(chaves: set[str], rotulo: str) -> list[str]:
    """Recusa chaves curtas demais (casariam com qualquer coisa)."""
    if not chaves or any(len(c) < TAMANHO_MINIMO for c in chaves):
        raise ValorInvalido(f"'{rotulo}': valor curto demais (mínimo {TAMANHO_MINIMO}).")
    return sorted(chaves)


def _formas_das_palavras(grupo: str, rotulo: str) -> list[list[str]]:
    """Cada nome vira suas formas: 'da Silva' vira ['Silva', 'da Silva']."""
    formas: list[list[str]] = []
    pendentes: list[str] = []
    for palavra in _palavras(grupo):
        if _chave(palavra) in CONECTORES:
            pendentes.append(palavra)
            continue
        formas.append(sorted({" ".join([*pendentes, palavra]), palavra}))
        pendentes = []
    if pendentes or not formas:
        raise ValorInvalido(f"'{rotulo}': nome incompleto.")
    if len(formas) > LIMITE_PALAVRAS:
        raise ValorInvalido(f"'{rotulo}': nomes demais (máximo {LIMITE_PALAVRAS}).")
    return formas


def _abreviar(forma: str) -> str:
    """Troca a palavra principal pela inicial, mantendo o conector: 'de Tal' vira 'de T'."""
    palavras = _palavras(forma)
    return " ".join([*palavras[:-1], palavras[-1][0]])


def _combinacoes(formas: list[list[str]]) -> Iterator[str]:
    """Todas as combinações dos nomes, na ordem em que aparecem.

    Com 2 ou mais nomes, também as abreviadas ('Carlos E R Santos'): pelo menos um
    nome inteiro e pelo menos uma inicial.
    """
    for tamanho in range(1, len(formas) + 1):
        for indices in itertools.combinations(range(len(formas)), tamanho):
            for abreviar in itertools.product((False, True), repeat=tamanho):
                if all(abreviar):  # só iniciais: casaria com qualquer um
                    continue
                opcoes = [
                    sorted({_abreviar(f) for f in formas[i]}) if ab else formas[i]
                    for i, ab in zip(indices, abreviar)
                ]
                for escolha in itertools.product(*opcoes):
                    yield " ".join(escolha)


def _chaves_nome_combinado(valor: str, rotulo: str) -> list[str]:
    """'Beltrano Álvaro+Tal Souza' gera 'Beltrano Tal', 'Álvaro Souza Tal' etc.

    Sempre pelo menos um nome E um sobrenome, para não pegar terceiros.
    """
    partes = valor.split("+")
    if len(partes) != 2:
        raise ValorInvalido(f"'{rotulo}': use 'nomes+sobrenomes' com um só '+'.")
    proprios = list(_combinacoes(_formas_das_palavras(partes[0], rotulo)))
    sobrenomes = list(_combinacoes(_formas_das_palavras(partes[1], rotulo)))
    if len(proprios) * len(sobrenomes) * 2 > LIMITE_VARIACOES:
        raise ValorInvalido(f"'{rotulo}': combinações demais (máximo {LIMITE_VARIACOES}).")
    chaves: set[str] = set()
    for proprio in proprios:
        for sobrenome in sobrenomes:
            chaves.add(_chave(proprio + sobrenome))
            chaves.add(_chave(sobrenome + proprio))
    return _conferir_tamanho(chaves, rotulo)


def _chaves_endereco(valor: str, rotulo: str) -> list[str]:
    """Gera rua/R./Av., 'nº'/'n' antes do número. O complemento (apto) é ignorado."""
    palavras = [p for p in (_chave(x) for x in _palavras(valor)) if p]
    if len(palavras) > 1 and palavras[0] in LOGRADOUROS:
        palavras = palavras[1:]
    rua, numero = palavras, ""
    for i, palavra in enumerate(palavras):
        if i > 0 and palavra[0].isdigit():
            rua, numero = palavras[:i], palavra
            break
    if len(rua) > 1 and rua[-1] in INFIXOS_NUMERO:
        rua = rua[:-1]
    base = "".join(rua)
    infixos = INFIXOS_NUMERO if numero else ("",)
    chaves = {p + base + i + numero for p in ("", *LOGRADOUROS) for i in infixos}
    return _conferir_tamanho(chaves, rotulo)


def _padrao_cpf_mascarado(digitos: str) -> re.Pattern[str]:
    """Acha o CPF com os extremos escondidos, como ***.444.777-**."""
    meio1, meio2 = digitos[3:6], digitos[6:9]
    return re.compile(rf"{OCULTO}{{3}}[.\s]?{meio1}[.\s]?{meio2}[\s-]?{OCULTO}{{2}}")


def _chaves_numericas(valor: str, rotulo: str) -> list[str]:
    """Conta, agência ou final de cartão: acha com/sem zeros e sem o dígito verificador."""
    chave = _chave(valor)
    if not (chave.isdigit() and TAMANHO_MINIMO <= len(chave) <= 20):
        raise ValorInvalido(f"'{rotulo}': deve ter só dígitos (de {TAMANHO_MINIMO} a 20).")
    chaves = {chave, chave.lstrip("0")}
    if re.search(r"\d\s*-\s*\d\s*$", valor):  # um dígito verificador depois do hífen
        sem_digito = chave[:-1]
        chaves |= {sem_digito, sem_digito.lstrip("0")}
    return sorted(c for c in chaves if len(c) >= TAMANHO_MINIMO)


def _chaves_do_valor(tipo: str, valor: str, rotulo: str) -> list[str]:
    """Gera as chaves de busca de um valor, conforme o tipo (cpf, telefone...)."""
    if tipo in TIPOS_NUMERICOS:
        return _chaves_numericas(valor, rotulo)
    if tipo == "endereco":
        return _chaves_endereco(valor, rotulo)
    if tipo == "nome" and "+" in valor:
        return _chaves_nome_combinado(valor, rotulo)
    chave = _chave(valor)
    if tipo == "cpf":
        if not (chave.isdigit() and len(chave) == 11):
            raise ValorInvalido(f"'{rotulo}': CPF deve ter 11 dígitos.")
        return [chave]
    if tipo == "telefone":
        if not (chave.isdigit() and 10 <= len(chave) <= 13):
            raise ValorInvalido(f"'{rotulo}': telefone deve ter de 10 a 13 dígitos.")
        chaves = {chave}
        if len(chave) in (10, 11):
            chaves.add("55" + chave)
            chaves.add(chave[-9:] if len(chave) == 11 else chave[-8:])
        elif chave.startswith("55"):
            chaves.add(chave[2:])
            chaves.add(chave[2:][-9:] if len(chave) == 13 else chave[2:][-8:])
        return sorted(chaves)
    if len(chave) < TAMANHO_MINIMO:
        raise ValorInvalido(f"'{rotulo}': valor curto demais (mínimo {TAMANHO_MINIMO}).")
    return [chave]


class Anonimizador:
    """Troca os valores registrados por marcadores como [CPF TITULAR]."""

    def __init__(self, valores: Mapping[str, str]) -> None:
        """Recebe {'cpf_titular': '111.444.777-35', 'nome_titular': 'A|B'}."""
        if not valores:
            raise SemValoresRegistrados("Nenhum valor para anonimizar foi carregado.")
        self._regras: list[Regra] = []
        self._mascaras: list[tuple[str, str, re.Pattern[str]]] = []  # CPF mascarado
        for rotulo, bruto in valores.items():
            self._registrar(rotulo.lower(), bruto)
        self._conferir_marcadores()
        self._regras.sort(key=lambda regra: len(regra.chave), reverse=True)
        padroes = sorted({r.marcador for r in self._regras}, key=len, reverse=True)
        self._padrao_marcadores = re.compile("|".join(re.escape(p) for p in padroes))

    def _registrar(self, rotulo: str, bruto: str) -> None:
        """Valida um rótulo e guarda as chaves de cada variação do valor."""
        tipo = rotulo.split("_", 1)[0]
        marcador = "[" + rotulo.replace("_", " ").upper() + "]"
        variacoes = [v.strip() for v in bruto.split("|") if v.strip()]
        if not variacoes:
            raise ValorInvalido(f"'{rotulo}': valor vazio.")
        for variacao in variacoes:
            for chave in _chaves_do_valor(tipo, variacao, rotulo):
                self._regras.append(Regra(rotulo, marcador, chave, tipo in TIPOS_NUMERICOS))
                if tipo == "cpf":
                    self._mascaras.append((rotulo, marcador, _padrao_cpf_mascarado(chave)))

    def _conferir_marcadores(self) -> None:
        """Recusa rótulo cujo marcador contenha algum valor registrado."""
        for regra in self._regras:
            chave_marcador = _chave(regra.marcador)
            if any(outra.chave in chave_marcador for outra in self._regras):
                raise ValorInvalido(f"'{regra.rotulo}': o rótulo contém um valor registrado.")

    def _indexar(self, texto: str) -> tuple[str, list[int]]:
        """Monta a chave do texto e, para cada letra dela, a posição no original."""
        chave: list[str] = []
        posicoes: list[int] = []

        def adicionar(inicio: int, fim: int) -> None:
            for i in range(inicio, fim):
                for letra in _normalizar_caractere(texto[i]):
                    chave.append(letra)
                    posicoes.append(i)

        cursor = 0
        for achado in self._padrao_marcadores.finditer(texto):
            adicionar(cursor, achado.start())
            chave.append(SENTINELA)
            posicoes.append(achado.start())
            cursor = achado.end()
        adicionar(cursor, len(texto))
        return "".join(chave), posicoes

    def _substituir(self, texto: str) -> str:
        """Troca cada valor encontrado pelo marcador (valores longos primeiro)."""
        for _, marcador, padrao in self._mascaras:
            texto = padrao.sub(lambda _achado, m=marcador: m, texto)
        chave, posicoes = self._indexar(texto)
        letras = list(chave)
        trocas: list[tuple[int, int, str]] = []
        for regra in self._regras:
            procurado = regra.chave
            atual = "".join(letras)
            inicio = _proximo(atual, procurado, 0, regra.fronteira)
            while inicio != -1:
                fim = inicio + len(procurado)
                comeco = inicio
                while regra.fronteira and comeco > 0 and atual[comeco - 1] == "0":
                    comeco -= 1  # leva junto os zeros à esquerda
                letras[comeco:fim] = SENTINELA * (fim - comeco)
                trocas.append((posicoes[comeco], self._fim_original(texto, posicoes[fim - 1]), regra.marcador))
                inicio = _proximo(atual, procurado, fim, regra.fronteira)
        trocas.sort()
        resultado: list[str] = []
        cursor = 0
        for inicio, fim, marcador in trocas:
            # se dois trechos se tocam (letra que vira duas, como "ß"), a fatia vem vazia
            resultado.append(texto[cursor:inicio])
            resultado.append(marcador)
            cursor = fim
        resultado.append(texto[cursor:])
        return "".join(resultado)

    @staticmethod
    def _fim_original(texto: str, posicao: int) -> int:
        """Fim do trecho no original, incluindo acentos soltos depois da letra."""
        fim = posicao + 1
        while fim < len(texto) and unicodedata.category(texto[fim]).startswith("M"):
            fim += 1
        return fim

    def verificar_sem_vazamento(self, texto: str) -> None:
        """Levanta VazamentoDetectado se algum valor registrado aparecer no texto."""
        chave, _ = self._indexar(texto)
        for regra in self._regras:
            if _proximo(chave, regra.chave, 0, regra.fronteira) != -1:
                raise VazamentoDetectado(f"O valor '{regra.rotulo}' ainda aparece no texto.")
        for rotulo, _, padrao in self._mascaras:
            if padrao.search(texto):
                raise VazamentoDetectado(f"O valor '{rotulo}' ainda aparece no texto.")

    def identificar(self, valor: str, tipo: str) -> str | None:
        """Diz a qual rótulo registrado (ex.: 'conta_itau') o valor corresponde, ou None."""
        try:
            chaves = set(_chaves_do_valor(tipo, valor, tipo))
        except ValorInvalido:
            return None
        rotulos = {
            regra.rotulo
            for regra in self._regras
            if regra.rotulo.split("_", 1)[0] == tipo and regra.chave in chaves
        }
        return rotulos.pop() if len(rotulos) == 1 else None

    def anonimizar(self, texto: str) -> str:
        """Devolve o texto sem os valores registrados, ou levanta exceção."""
        resultado = self._substituir(texto)
        self.verificar_sem_vazamento(resultado)
        return resultado
