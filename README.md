# Grammateus

Agente de IA pessoal e **privado** que responde perguntas sobre minhas finanças e meus
contratos. O nome vem do grego *grammateús* (γραμματεύς): o escriba, quem mantém
os registros.

> Projeto de uso pessoal, feito para uma pessoa só. Este repositório tem só o código:
> nenhum dado real, e todos os testes usam dados inventados.

## O que ele vai fazer

- Responder perguntas sobre extratos: "quanto gastei com mercado em outubro?",
  "com quem eu mais gastei no mês?".
- Atuar como mentor financeiro: "quanto ainda posso gastar esse mês?", projeções e
  comparação com meses anteriores (sem recomendação de investimento).
- Responder sobre contratos: "se eu cancelar hoje, quanto pago?", "já saí da carência?".
- Painel com os gastos e um chat, acessível só na minha rede privada.

## Como funciona (ideia central)

A IA só **conversa e interpreta**. Quem consulta e calcula é o código Python:
a IA escolhe uma ferramenta (por nomes e datas), o código faz a conta em SQL e
devolve o resultado. A IA nunca faz a conta nem recebe ids ou caminhos de arquivo.

## Privacidade

1. **Anonimização antes de tudo:** CPF, nome, endereço, telefone e dados da minha
   conta bancária são trocados por marcadores (`[CPF EDUARDO]`, `[CONTA ITAU]`...)
   antes de chegar ao banco ou à IA. Se algum valor real sobrar, a importação aborta
   e não grava nada (falha fechada).
2. **Originais fora do repositório.** Eles entram só numa pasta de entrada, e eu
   apago depois de conferir. O sistema nunca apaga nem relê um original.
3. **Só a rede privada.** O painel não é exposto à internet.
4. **Logs sem conteúdo:** nunca guardam valores, descrições ou texto de contratos.
5. **LLM trocável:** fica atrás de uma interface única (hoje pensado para a API da
   Mistral, com opção de trocar por um modelo local).

Risco conhecido: nomes de terceiros (quem recebeu um PIX, estabelecimentos) **não**
são anonimizados, por escolha minha, e vão para a API da IA.

## Estado atual

| Etapa | Situação |
|---|---|
| Base do projeto (config, banco, estrutura) | pronto |
| Anonimizador com testes | pronto |
| Importador de extrato OFX (sem duplicar) | pronto |
| Extrato do cartão (xlsx) | planejado |
| Consultas de gastos e ferramentas para a IA | pronto |
| Mentor: limite do mês, gastos fixos, "quanto ainda posso gastar" e projeção | pronto |
| Mentor: comparação com meses anteriores e gastos acima do normal | pronto |
| Categorias de despesa (regras e troca manual, com confirmação) | pronto (botão no painel: etapa 6) |
| Agente (tool calling) e chat no painel | planejado |
| Backup diário criptografado | planejado |
| Contratos (ficha estruturada e busca por cláusula) | planejado |

## Como preparar (Windows, PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item .env.example .env   # depois edite o .env com seus valores
```

O `.env` guarda os valores reais a anonimizar e fica fora do git. O `.env.example`
mostra o formato, com valores falsos.

## Como testar

```powershell
.\.venv\Scripts\python -m pytest -q
```

Os testes usam banco em memória, só dados falsos e nunca chamam a Mistral.

## Importar um extrato OFX

Coloque o arquivo na pasta de entrada (definida por `PASTA_DADOS` no `.env`) e rode:

```powershell
.\.venv\Scripts\python -m scripts.importar_ofx NomeDoArquivo.ofx
```

O comando mostra só contagens (lidas, novas, repetidas), nunca valores.

## Organização

- `grammateus/nucleo/`: configuração, banco e anonimizador (depois: interface do LLM e chat).
- `grammateus/modulos/financeiro/`: tabelas, esquemas e serviços de extratos. Cada módulo
  novo (contratos...) é uma pasta nova, sem mexer nos outros.
- `scripts/`: comandos (importar OFX, gerar um OFX falso para testes).
- `tests/`: testes automáticos.

Pilha: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 + SQLite, pytest.
