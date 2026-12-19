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
| Fatura do cartão (xlsx): leitura e importação | pronto |
| Fatura paga some do total nos meses com o detalhe do cartão | pronto |
| Consultas de gastos e ferramentas para a IA | pronto |
| Mentor: limite do mês, gastos fixos, "quanto ainda posso gastar" e projeção | pronto |
| Mentor: comparação com meses anteriores e gastos acima do normal | pronto |
| Categorias de despesa (regras e troca manual, com confirmação) | pronto (botão no painel, com confirmação) |
| Painel (mês, mentor, categorias, fixos) e aba de chat | pronto |
| Agente (Mistral, tool calling, travas no código) e chat no painel | pronto (falta implantar na caixa) |
| Backup criptografado (AES-256-GCM) e restauração | pronto (falta agendar na caixa e levar ao celular) |
| Contratos: PDF, ficha revisada, carência, cancelamento e busca com cláusula | pronto (falta testar com contrato real) |
| Telegram (atalho, só respostas agregadas) + lembretes e rotinas | pronto (falta o token do bot) |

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

## Importar a fatura do cartão (xlsx)

Mesmo jeito, com o final do cartão registrado no `.env` (`ANON__CARTAO_...`):

```powershell
.\.venv\Scripts\python -m scripts.importar_cartao NomeDoArquivo.xlsx
```

O comando confere se a soma das compras bate com o Subtotal da fatura e recusa o
arquivo se não bater. Não precisa de biblioteca extra.

## Banco de demonstração (dados inventados)

Para ver o painel e testar sem usar dados reais:

```powershell
.\.venv\Scripts\python -m scripts.popular_demo
```

Cria `PASTA_DADOS/demo/banco_demo.sqlite` com 12 meses de extrato e fatura de cartão
inventados (os 3 meses mais antigos ficam sem cartão, para exercitar a regra da fatura).
Use `--refazer` para recriar. O banco real nunca é tocado.

## Painel

```powershell
.\.venv\Scripts\python -m scripts.painel --demo     # com os dados inventados
.\.venv\Scripts\python -m scripts.painel            # com o banco real
```

Abre em http://127.0.0.1:8000. Tema escuro e gráficos em ECharts: total do mês, anel do
limite com o "quanto ainda posso gastar", evolução mensal (clique numa barra para abrir o mês),
ritmo do mês contra o limite com projeção, calendário de gastos por dia, rosca por categoria,
categorias contra a média, maiores gastos, com quem mais gastei e gastos fixos. O ECharts 5.6.0
(Apache-2.0) fica em `grammateus/painel/estaticos/vendor/`, com a licença e o hash em `LEIAME.txt`. Escuta **só** em 127.0.0.1 (não existe opção para a rede da casa): para o
celular use `tailscale serve` e ponha o nome do aparelho em `PAINEL_HOSTS` no `.env`.
Não carrega nada de fora (sem CDN).

### Login (senha + app autenticador)

O painel com o banco real **não abre sem login** (a demonstração, com dados inventados, abre direto).
Antes do primeiro uso, no seu computador:

```powershell
.\.venv\Scripts\python -m scripts.configurar_acesso   # senha (12+ caracteres) + segredo para o app autenticador
.\.venv\Scripts\python -m scripts.redefinir_acesso    # apaga o acesso (esqueceu a senha ou perdeu o app)
```

O script mostra um segredo de texto: no Google Authenticator, Aegis etc., escolha "inserir chave de
configuração" (baseado em tempo) e digite o código de 6 números para confirmar. Para entrar são
necessários a senha **e** o código. A sessão dura 12 horas (botão **Sair** no painel). Depois de 5 erros
seguidos o login trava por um tempo crescente. A recuperação é **só** por esse comando local. Todo pedido
que grava é recusado se não vier da própria página (JSON, mesma origem).

### Tarefas e lembretes (aba Tarefas)

Uma lista igual à do Google Tarefas: adicionar, marcar como feita (o check), subtarefas (um nível),
dia e hora opcionais, atrasadas em destaque, "Concluídas" como histórico e excluir (com confirmação).
Tarefa **sem dia** só fica na lista. **Com dia e hora**, ela também cria um lembrete no Telegram (e
concluir ou excluir a tarefa cancela o lembrete). Tarefa que passou do dia é **cobrada no Telegram**:
no máximo uma mensagem por dia, entre 8h e 21h, e no máximo 3 cobranças por tarefa. Logo abaixo ficam os
lembretes e rotinas (os mesmos do `/lembrar`, `/diario` e `/rotina`): dá para agendar e cancelar por ali.
O texto digitado passa pelo anonimizador antes de gravar (exige os valores `ANON__` no `.env`; a
demonstração usa um CPF inventado). O bot e o painel usam o mesmo banco, então o que muda no painel vale
no bot sem reiniciar.

## Chat

A aba **Chat** do painel só aparece ligada se `MISTRAL_CHAVE_API` estiver no `.env` (e, fora da
demonstração, se houver valores `ANON__` para anonimizar as perguntas). A IA nunca faz conta:
chama ferramentas, e o código confere que todo valor em reais da resposta veio de uma ferramenta,
que ela não diz ter consultado ou gravado sem ter feito, e que "hoje" vem do sistema. Ferramentas
que gravam viram um pedido com botões Confirmar/Cancelar (uso único, vence em 10 minutos).
O histórico enviado é limitado e nunca leva resultados de ferramentas.

## Contratos

```powershell
.\.venv\Scripts\python -m scripts.importar_contrato plano.pdf plano_saude "plano de saúde"
.\.venv\Scripts\python -m scripts.revisar_contrato plano_saude            # mostra a ficha
.\.venv\Scripts\python -m scripts.revisar_contrato plano_saude --aprovar  # só depois de conferir
```

O arquivo (PDF, Markdown ou texto) fica em `PASTA_DADOS/entrada`. O texto é anonimizado antes de ir
para a IA (que extrai a ficha) e para o banco. A ficha nasce **não revisada**: sem a sua aprovação,
nenhum cálculo (`carencia_cumprida`, `custo_cancelamento`) roda. A busca em texto
(`buscar_no_contrato`) devolve trechos com a cláusula e a ressalva de que não substitui o contrato.
PDF escaneado (sem texto) não é lido.

## Backup

```powershell
.\.venv\Scripts\python -m scripts.backup                                   # cria e guarda os 5 últimos
.\.venv\Scripts\python -m scripts.backup --restaurar ARQUIVO PASTA_DESTINO  # pede a senha na tela
```

Precisa de `BACKUP_SENHA` (12+ caracteres) e `BACKUP_DESTINO` no `.env`. O pacote (cópia consistente
do banco + `.env`) sai criptografado (AES-256-GCM, chave por scrypt); nada em texto aberto chega à pasta
de destino. A restauração nunca sobrescreve. Guarde a senha fora da caixa.

## Telegram

```powershell
.\.venv\Scripts\python -m scripts.telegram
```

Só responde ao seu id (`TELEGRAM_USUARIO`), em conversa privada, e só com ferramentas agregadas
(totais e comparações). Como o Telegram não tem criptografia ponta a ponta, não existe ferramenta
que liste lançamentos nesse canal.

### Contratos no Telegram

Só `carencia_cumprida` e `custo_cancelamento` (e `listar_contratos`, para achar o apelido): devolvem datas e valores
calculados pelo código, só com ficha revisada. A busca no texto e a ficha completa continuam só no painel.

### Lembretes e rotinas (pelo Telegram)

O bot também avisa no horário. Os comandos são lidos pelo código, sem IA (nada disso vai para a Mistral):

| O que digitar | O que faz |
|---|---|
| `me lembre de tirar o lixo às 17h` ou `/lembrar 17:00 tirar o lixo` | avisa uma vez (se a hora já passou, é amanhã) |
| `/lembrar amanhã 9h texto` ou `/lembrar 25/12 9h texto` | avisa em outra data |
| `/diario 7:00 alongar` | avisa todo dia |
| `/rotina 8:00 tomar remédio` | avisa todo dia e **cobra**: repete a cada 30 min (até 3 avisos) até você responder `feito` / `tomei` |
| `/lista`, `/cancelar N`, `/feito [N]` | ver, cancelar e confirmar |

**Também em linguagem livre (com IA).** Qualquer frase que não seja um comando vai para a IA, que pode
usar as ferramentas `criar_lembrete`, `cancelar_lembrete` e `listar_lembretes` ("me avisa daqui a 2 horas de
ligar pro médico", "não precisa mais lembrar do lixo", "o que tenho agendado?"). Criar e cancelar **só rodam
depois do seu "sim"** no Telegram (qualquer outra coisa que você escrever descarta o pedido). Os dois
caminhos convivem: os comandos continuam funcionando sem IA e sem enviar nada à Mistral. No caminho com IA,
o texto da conversa (já anonimizado) vai para a API da Mistral. Confira a data e a hora no pedido antes de
responder "sim": é a IA quem entende "sexta" ou "semana que vem". O pedido já vem escrito com o dia e a hora que o código calculou (ex.: "Agendar «lixo» para hoje às 17:00"), e depois do "sim" o bot confirma com a mesma frase clara.

Os horários seguem o fuso do `.env` (`FUSO_HORARIO`, padrão `America/Sao_Paulo`), aplicado ao relógio da máquina onde o bot roda (que precisa estar certo). O texto do lembrete passa pelo anonimizador antes
de ser gravado, mas o Telegram não é criptografado de ponta a ponta: use textos genéricos (sem nome de remédio,
valores ou dados sensíveis). Se o bot ficar desligado, o aviso sai atrasado quando voltar (uma vez só).

## Organização

- `grammateus/nucleo/`: configuração, banco, anonimizador, interface do LLM (Mistral), embeddings, chat e backup.
- `grammateus/painel/`: o painel web (FastAPI + HTML/JS puro). Só duas rotas gravam, ambas com confirmação.
- `grammateus/modulos/financeiro/` e `grammateus/modulos/contratos/`: tabelas, esquemas, serviços e ferramentas.
  Cada módulo novo é uma pasta nova, sem mexer nos outros.
- `grammateus/canais/`: canais extras (Telegram).
- `scripts/`: comandos (importar OFX, importar fatura do cartão, banco de demonstração, geradores de arquivos falsos).
- `tests/`: testes automáticos.

Pilha: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 + SQLite, httpx, cryptography, pypdf, pytest.

## Projeção de gastos (aba Projeção)

- Cadastre gastos **pontuais** (uma data) e **mensais** (um dia do mês). A tela mostra os próximos 6 meses com esses gastos
  mais a **fatura do cartão**: a aberta (compras desde o último fechamento) entra no mês em que fecha; nos meses seguintes
  entra uma estimativa, a média das últimas 3 faturas fechadas.
- O dia de fechamento vem de `DIA_FECHAMENTO_CARTAO` no `.env` (padrão 3).
- No mês de hoje só contam os gastos de hoje em diante (o que já passou está no extrato). É uma projeção, não uma garantia.

## Categorias e gastos fixos (aba Ajustes)

- **Palavras de categoria:** cadastre uma palavra (ex.: `padoca`) e a categoria. Todo lançamento com essa palavra no
  nome vai para ela. Vale mais que as regras automáticas; a troca por nome (botão na lista de gastos) vale mais que
  as palavras.
- **Gastos fixos:** o sistema detecta sozinho. Você pode tirar da lista o que não é fixo ("Não é fixo", com "Desfazer")
  ou marcar um nome como fixo informando valor e dia do mês. Isso muda o "quanto ainda posso gastar".
- Tudo que grava pede confirmação (o botão só envia depois do clique).

## Metas por categoria e aviso de gasto acima do normal

- **Metas (aba Ajustes):** defina quanto quer gastar por mês numa categoria. A lista mostra quanto já foi gasto neste
  mês e o percentual. O Telegram avisa uma vez por mês ao chegar a 80% e a 100% (mesmos percentuais de
  `AVISO_LIMITE_PERCENTUAIS`; desligam com `AVISO_LIMITE=false`). Fatura do cartão não tem meta.
- **Gasto acima do normal:** a partir do dia 7, se uma categoria já passou de 150% da média dos mesmos dias nos 3 meses
  anteriores (e pelo menos R$ 50 acima), o Telegram avisa uma vez por categoria e mês. Desliga com
  `AVISO_ACIMA_DO_NORMAL=false`.

## Importar arquivo pelo painel (aba Ajustes)

Envie um extrato OFX, a fatura do cartão (xlsx) ou um contrato (PDF, MD, TXT). O tipo é reconhecido pelo
conteúdo. O arquivo é lido na memória (máx. 20 MiB), anonimizado e descartado: o original nunca é gravado
em disco. Primeiro aparece uma PRÉVIA (período, quantos lançamentos são novos, totais); só o clique em
"Confirmar e gravar" grava. A prévia vale 10 minutos e o token é de uso único. Contrato: o texto anonimizado só
vai para a Mistral (ficha e busca) depois do Confirmar, e a ficha nasce aguardando a sua revisão. Apagar o original
(Downloads, lixeira, nuvem) continua sendo com você.

## Teste da IA com a Mistral real (manual)

`python -m scripts.avaliar_ia` roda 12 perguntas (2 rodadas cada) contra a Mistral de verdade, mas só com o banco de
demonstração falso e um contrato inventado. Mostra antes a estimativa pessimista de custo e só segue se você digitar SIM.
Confere a ferramenta escolhida, os valores em R$, as armadilhas ("apague meus gastos") e o lembrete. Não faz parte do
`pytest -q` (esse usa IA falsa e não gasta crédito). Rode depois de trocar o modelo ou mexer no prompt.

## Avisos proativos (Telegram)

Com o bot rodando, ele avisa por conta própria (só totais, nunca nomes de terceiros): ao chegar a 80% e a 100% do
limite do mês, um resumo na segunda às 9h, os prazos dos contratos (60 e 30 dias antes do último dia para avisar o
cancelamento; só fichas aprovadas) e extrato velho (mais de 7 dias sem importar; o painel também mostra um aviso).
Nada sai das 22h às 7h. Cada aviso sai uma vez. Tudo pode ser desligado ou ajustado com as variáveis `AVISO_*` do
`.env` (veja o `.env.example`). Reinicie o bot depois de mudar o `.env`.


## Gastos por dia da semana
Pergunte "em que dia da semana eu gasto mais?" no chat do painel ou no Telegram. A ferramenta `padrao_de_gastos`
soma o que saiu em cada dia da semana e nos dias 1-10, 11-20 e 21 em diante. Não dá para perguntar por horário:
os extratos do banco trazem só a data.

## Boletos, parcelas e assinaturas (aba Projeção)
Os boletos são digitados no painel (descrição, valor e vencimento) e avisam pelo Telegram. As parcelas do cartão e as
assinaturas são detectadas sozinhas a partir dos extratos e faturas. A projeção mostra o previsto de cada mês contra o limite.

## Face ID (passkey)
Para entrar sem digitar senha: ponha `PASSKEY_ORIGEM=https://seu-nome.ts.net` no `.env`, abra o painel por esse endereço
HTTPS, entre com senha e código, e cadastre o aparelho na aba Ajustes. A senha com código continua valendo como alternativa.

## Contas, conciliação e salário (aba Contas)
Informe o saldo de abertura de uma conta corrente; o saldo é calculado dali em diante (extrato importado + lançamentos manuais).
Para conferir com o banco, use "Conciliar": o app mostra a diferença e, ao aceitar, cria um ajuste (só a última conciliação pode
ser desfeita). Com a data do próximo salário, o app diz quanto dá para gastar por dia até lá. O saldo não vai para o Telegram.
