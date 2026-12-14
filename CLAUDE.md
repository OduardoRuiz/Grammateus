# Grammateus: agente privado sobre minhas finanças e contratos

> **Marcadores `{{NOME}}`:** este arquivo é público, então detalhes de infraestrutura
> (hostname, redes, caminhos, plano da conta) foram trocados por marcadores. Os
> valores estão em `chave_claude.md` (privado, no .gitignore). Ao ver um marcador,
> LEIA `chave_claude.md`. Nunca copie esses valores para arquivos que vão ao repositório.

## Quem sou eu
Tenho pouca experiência com Python. Explique em português simples e curto,
em 2 ou 3 linhas, o que cada arquivo novo faz. Trabalhe em etapas pequenas
e pare ao fim de cada uma para eu revisar. Se faltar informação, pergunte
em vez de inventar. Eu faço os commits: você só confere o que entraria e
sugere a mensagem.

## O que quero construir
Um agente de IA que responde perguntas sobre os meus dados sensíveis:
- extratos bancários (idealmente CSV ou OFX);
- contratos de convênio e outros contratos (plano de saúde etc.).

Além do agente, um painel só para mim, acessível apenas na minha rede,
com os gastos e um chat. Uso pessoal, sem outros usuários.

Exemplos de perguntas:
- "Quanto gastei com mercado em outubro?"
- "Com quem eu mais gastei no mês?"
- "Se eu cancelar o contrato X hoje, quanto eu pagaria?"
- "Já saí da carência para tal procedimento?"

## Prioridade: privacidade
Não quero meus dados usados por outras empresas. Aceito o mínimo
inevitável. Decisões já tomadas:

1. **LLM:** não tenho hardware para modelo local, então uso a API da Mistral
   (formato OpenAI de chat; o modelo vai ficar no .env). O LLM fica atrás de
   uma interface única, para eu poder trocar por Ollama no futuro.
   Termos conferidos em 13/12/2026 (Commercial Terms, seção 4, e docs de ZDR):
   a Mistral não treina com entradas e saídas da API, EXCETO modelos Labs/Preview
   (usar só modelos normais) e feedback enviado. Retenção padrão: sem prazo oficial
   confirmado. ZDR (Zero Data Retention): só por pedido ao suporte, pode ser negado;
   cobre chat completions e embeddings. Região e acesso humano: não confirmados.
   Plano da conta: {{PLANO_MISTRAL}}. Em Admin > Privacy, conferido em 13/12/2026
   pelo dono: os dois estão DESLIGADOS: "Allow the use of your API calls to train
   Mistral's AI models" e "Enable Labs models". Isso vale só para interações novas;
   se algum dia mudarem, reconferir ANTES de mandar dado. Retenção continua sem
   prazo confirmado e ZDR não foi pedido.
2. **Anonimização dos MEUS dados antes de qualquer coisa chegar ao banco ou à IA:**
   - Os valores reais (CPF, nome, endereço, telefone etc.) ficam só no .env.
   - Um script troca cada valor por um marcador: [CPF EDUARDO], [ENDEREÇO CASA] etc.
   - Normalizar antes de procurar: CPF com e sem pontos, nome em maiúsculas
     e sem acento, endereço em formatos diferentes.
   - Checagem final: depois de anonimizar, se qualquer valor real do .env ainda
     estiver no texto, abortar e NÃO gravar nada (falhar fechado).
   - Dados da MINHA conta bancária (banco, agência, número da conta, e qualquer
     identificador que os contenha) também são anonimizados. No OFX/CSV, esses
     campos de cabeçalho (BANKID, BRANCHID, ACCTID) não vão para o banco: a conta
     é identificada por um rótulo que eu defino no .env. O ID da transação (FITID)
     do Itaú é data + sequência (ex.: 20261208002) e eu conferi que nem ele nem o
     CHECKNUM contêm CPF ou número da conta: podem ser guardados. Mas a sequência
     pode mudar entre exportações, então a chave de não-duplicação não depende só
     dele (ver importador). CHECKNUM não é guardado.
   - Dados de TERCEIROS (nomes em PIX, estabelecimentos) NÃO são anonimizados,
     por decisão minha: quero saber com quem gastei várias vezes. Registrar como
     pendência/risco conhecido: esses nomes vão para a API.
3. **Os originais** (PDF, CSV) ficam fora do repositório e no .gitignore.
   Só entram numa pasta de entrada (`PASTA_DADOS/entrada/`), que é a única que o
   anonimizador lê. Depois de importar e de EU revisar a ficha e o texto
   anonimizado, EU apago o original (inclusive lixeira, Downloads e nuvem). O
   sistema nunca apaga original sozinho e nunca lê um depois da importação.
   Só os dados anonimizados ficam no banco. O banco guarda apelido, tipo, data e
   sha256 do original (para avisar de reimportação), sem caminho de arquivo.
4. **Painel e chat só na minha rede privada, via Tailscale.** Nunca túnel
   público (nada de Cloudflare tunnel nem porta aberta no roteador). Uso
   `tailscale serve` para ter HTTPS dentro da rede. Preciso abrir pelo
   celular rapidamente: app do Tailscale + "adicionar à tela inicial".
   Ativar 2FA e aprovação de dispositivos na conta Tailscale.
5. **Telegram:** só como atalho para perguntas de baixo risco, em uma etapa
   FUTURA. Ele não tem criptografia ponta a ponta, então respostas por lá
   devem ser agregadas (totais, não listas detalhadas), restritas ao meu
   user id. WhatsApp está descartado por ora.
6. Logs nunca contêm valores, descrições nem texto de contratos.
7. Disco e backups criptografados (inclusive qualquer mapa de marcadores).
   Como o banco anonimizado é a ÚNICA cópia dos contratos, o backup é obrigatório:
   diário, para o {{CELULAR_BACKUP}}, mantendo só os 5 últimos. O pacote (banco + config)
   é criptografado ANTES de sair da caixa; o celular não tem tela de bloqueio,
   então nunca guardar nada em texto aberto lá (principalmente o .env).
   Não é imagem do cartão inteiro (32 GB não cabem no {{CELULAR_BACKUP}}).

## Arquitetura (mesmo padrão do meu projeto anterior, o VetFlow)
- A IA só interpreta e conversa. Quem consulta e calcula é o código Python.
- Regra de negócio só em `servicos/`; rotas e chat só chamam serviços.
- Erros de negócio são exceções com nome (nunca `except: pass`).
- Toda entrada é validada com Pydantic (`extra="forbid"`), inclusive o que
  vem do LLM. O LLM nunca manda ids nem caminhos de arquivo.
- Tool calling com ferramentas simples. A IA fala por nomes e datas.
- "Hoje" é sempre parâmetro nos serviços (nunca datetime.now() lá dentro).
- Segredos e URLs só no .env, e manter um .env.example atualizado.
- Funções pequenas, com type hints e docstring curta.
- Código e comentários em português; nomes de variáveis e funções em
  português sem acento.
- Organização em módulos dentro de `grammateus/` (o pacote Python do projeto):
  - `nucleo/`: config, banco, anonimizador, interface do LLM e chat. O chat
    não conhece nenhum módulo; cada módulo registra suas ferramentas.
  - `modulos/financeiro/`, `modulos/contratos/` e os que surgirem. Dentro de
    cada um: `modelos.py` (tabelas), `esquemas.py` (Pydantic), `servicos/`
    (regra de negócio) e `ferramentas.py` (o que a IA pode chamar).
  - Módulo novo = pasta nova + registro das ferramentas, sem mexer nos outros.

Stack proposta (confirme comigo antes de trocar ou adicionar algo):
Python 3.12, FastAPI, Pydantic v2, pydantic-settings, SQLAlchemy 2.0 + SQLite
(WAL, foreign keys ligadas), pytest. Painel em HTML + JavaScript puro.
Não adicionar dependências sem me avisar. Dependências em `requirements.txt`.
Toda dependência nova precisa funcionar na TV box (armv7, 32 bits, sem compilar):
conferir se existe wheel para armv7 antes de propor. Python 3.12 na caixa, via
`uv`, como no VetFlow.

## Onde roda
- Produção: **{{CAIXA_PROD}}** (host `{{CAIXA_PROD_HOST}}`, Armbian Trixie, armv7,
  ~970 MB de RAM, microSD de 32 GB que é o disco de boot).
  Documentação das caixas: `{{DOC_CAIXAS}}`.
- Desenvolvimento: neste PC, com dados FALSOS. Importação e anonimização dos
  dados reais podem rodar no PC; para a caixa vai só o resultado anonimizado.
- Antes de qualquer SSH ou mudança na caixa, me perguntar. Não conectar sem eu
  pedir. Não usar `{{OUTRA_CAIXA}}` nem mexer nas outras caixas.
- Limites da caixa: RAM pequena (serviço com `MemoryMax`), cartão SD que
  desgasta e pode corromper (SQLite em WAL + backup diário), PDF→Markdown e
  embeddings pesados provavelmente rodam no PC, não na caixa.
- O painel escuta só em 127.0.0.1 e é exposto por `tailscale serve`; nunca na
  rede da casa (`{{REDE_CASA}}`) e nunca por túnel público.
- `PASTA_DADOS` (no .env) fica fora do repositório: `banco.sqlite` e `entrada/`.

## Dois tipos de dado, duas técnicas
### Extratos (números): SQLite + ferramentas, SEM RAG
- Script importador: lê o CSV, anonimiza a descrição e insere na tabela.
- Idempotente: rodar o mesmo extrato duas vezes não duplica.
  Chave: ID da transação do banco, se existir no CSV. Se não existir,
  data + valor + descrição + um contador para linhas idênticas no mesmo
  arquivo (dois cafés iguais no mesmo dia NÃO podem virar um só).
  Garantia final: UNIQUE no banco; capturar IntegrityError.
- Ferramentas em código, por exemplo gastos_por_categoria(periodo),
  maiores_gastos(periodo), gastos_com(destinatario, periodo), total_do_mes(mes).
  A conta é feita em SQL/Python, nunca pelo modelo.
- Fatura do cartão (xlsx do Itaú): importada como uma conta do tipo "cartao". Cada compra
  vira um lançamento pela data da COMPRA; "Pagamento Com Saldo" é ignorado; estorno é
  devolução. O importador recusa o arquivo se a soma não bater com o Subtotal. O final do
  cartão (físico e virtuais) fica no .env (`ANON__CARTAO_...=final1|final2`).
  Regra por MÊS: nos meses em que há compras do cartão importadas, a linha "FATURA PAGA" do
  extrato fica fora do total (as compras já contam) e deixa de ser gasto fixo; nos outros
  meses ela continua contando. Por isso o ideal é importar todos os meses.
- Categorização das despesas: regras por palavra-chave primeiro, só com o que o
  extrato permite. Nem sempre acerta, então EU posso reclassificar: por um botão
  no painel e pela IA (a IA pode pedir a troca, mas é uma ação que GRAVA: só
  executa depois da minha confirmação explícita). A troca manual fica guardada e
  vale mais que as regras.

### Contratos (texto): ficha estruturada + RAG só para o resto
- Converter PDF para Markdown e anonimizar os meus dados.
- Na ingestão, extrair uma FICHA estruturada de cada contrato: início, vigência,
  multa de cancelamento, aviso prévio, carência por tipo de procedimento etc.
  Validar com Pydantic, guardar no SQLite, e EU reviso a ficha à mão uma vez
  (é onde um erro custa caro).
- Ferramentas em código: carencia_cumprida(contrato, procedimento, hoje),
  custo_cancelamento(contrato, hoje). A IA escolhe a ferramenta; o código calcula.
- RAG (busca semântica, embeddings) só para perguntas abertas, sempre
  CITANDO a cláusula, com a ressalva de que não substitui conferir o contrato.
  Nunca inventar cláusula nem valor.

### Mentor financeiro (módulo financeiro)
- Além de responder, o agente ajuda a planejar: "quanto ainda posso gastar
  esse mês?", projeção do mês, comparação com meses anteriores, gastos
  acima do normal.
- O código calcula e a IA explica. Base: limite do mês menos o já gasto, menos
  os gastos fixos ainda pendentes, dividido pelos dias restantes. "Hoje" é
  parâmetro e vem do sistema, nunca da IA.
- Limite: valor que EU defino no .env (`LIMITE_MENSAL`, em reais). Um painel de
  configuração fica para depois. Limite por categoria só depois das categorias.
- Fixos recorrentes: detecção AUTOMÁTICA no código (sem eu decidir): mesmo nome
  nos 3 meses completos anteriores com total parecido (até 20% da mediana); a
  fatura do cartão conta como fixa se aparecer nos 3 meses. Depois, no painel,
  posso revisar a lista.
- Trabalha com totais e médias (menos dado detalhado vai para a API).
- Sem recomendação de investimento: só análise de gastos e metas, sempre com
  a ressalva de que é apoio e não aconselhamento financeiro.

## Lições do projeto anterior (valem aqui)
- A IA inventa o que o usuário não disse: confira no código (travas), não só no prompt.
- A IA pode fingir que executou uma ação ou que consultou algo sem chamar a
  ferramenta: barrar no código e mandar tentar de novo.
- Os resultados das ferramentas não ficam no histórico enviado à IA.
- Limitar o histórico (últimas N mensagens) e nunca mandar dado desnecessário.
- Se a IA devolver formato inválido ou a intenção for incerta: pedir
  esclarecimento. Nunca adivinhar.
- Ação que grava algo exige confirmação explícita (aqui quase tudo é leitura).

## Como trabalhar comigo
- Antes de criar ou alterar arquivos, liste rapidamente o que vai fazer.
- Depois de cada etapa: rode pytest -q e faça testes de mutação (quebrar o
  código de propósito, um por vez, e ver se algum teste falha), conferindo o
  sha256 do arquivo antes e depois. Mutação que sobrevive = falta teste.
- Testes nunca chamam a Mistral real: usar fakes. Banco de teste em memória.
- Dados de teste são sempre FALSOS (CPF e nomes inventados). Nunca peça nem
  use meus dados reais em testes, exemplos ou logs.
- Se algo contradisser estas regras, avise antes de mudar.
- Não reescreva arquivos inteiros quando uma pequena alteração resolve.

## Plano em etapas (pare ao fim de cada uma)
1. Base do projeto: pastas, config/.env/.env.example, .gitignore (dados
   originais e .env), db, README curto.
2. Anonimizador com testes: variações de formato, falha fechada e o teste de
   "valor real não pode sobrar".
3. Importador CSV/OFX para SQLite, idempotente, com testes. Preciso mandar
   as primeiras linhas de um CSV com dados falsos para você ver as colunas.
4. Serviços e ferramentas de consulta de gastos, com testes.
5. Orçamento e mentor financeiro: limite do mês, gastos fixos recorrentes,
   "quanto ainda posso gastar", projeções, com testes.
6. Agente (Mistral) com tool calling + chat no painel, implantado na caixa 3 e
   acessado por Tailscale (`tailscale serve`), usável no celular.
7. Backup diário criptografado para o {{CELULAR_BACKUP}} (5 últimos) e restauração testada.
8. Contratos: PDF→MD, anonimização, ficha revisada, ferramentas de carência
   e cancelamento, e RAG com citação de cláusula.
9. Telegram como atalho com respostas agregadas (opcional, por último).

## Onde paramos (13/12/2026) e próximos passos
Pronto: etapas 1 a 5, importador da fatura do cartão (xlsx), banco de demonstração
(`python -m scripts.popular_demo`) e o painel SOMENTE LEITURA com tema escuro e gráficos em
ECharts local (`python -m scripts.painel --demo`). 619 testes passando. Painel, cartão e
demonstração ainda NÃO passaram por testes de mutação.

Próximos passos, em ordem:
1. Commitar o que está pendente (o dono faz os commits; conferir que `.env` e
   `chave_claude.md` não entram).
2. Pequena melhoria: `scripts.painel` e `scripts.popular_demo` devem dizer "falta
   definir PASTA_DADOS no .env" em vez de "erro inesperado (ValidationError)".
3. Etapa 6, agente e chat: interface única do LLM (Mistral atrás), tool calling com o registro
   de ferramentas que já existe, travas no código (IA que finge ter consultado, formato
   inválido, "hoje" nunca vem da IA), histórico limitado sem resultados de ferramentas, aba de
   chat no painel. Testes só com fakes, nunca a Mistral real.
4. Botão de reclassificar categoria no painel: é a primeira ação que GRAVA, então exige
   confirmação explícita e chama o serviço direto (não a rota de ferramentas).
5. Rodar as mutações pendentes de tudo (anonimizador com abreviações, leitor de xlsx,
   importador do cartão, regra da fatura, demonstração, painel, `gastos_por_dia`) e as do
   chat. O dono pediu para deixar para o fim da fase; os scripts ficam em
   `mutacao*.py` fora do repositório e podem ser refeitos.
6. Implantação na caixa e `tailscale serve`: conferir Tailscale em armv7 antes, e NÃO
   conectar na caixa sem o dono pedir.
7. Etapas 7 (backup criptografado), 8 (contratos) e 9 (Telegram), como no plano acima.

Pendências do dono, fora do código: apagar o `banco.sqlite` antigo e reimportar os OFX (a
coluna `tipo` de `contas` é nova); pôr os finais reais do cartão no `.env`
(`ANON__CARTAO_ITAU=final físico|final virtual`); criar o `.env` a partir do `.env.example`
com `PASTA_DADOS` fora do repositório.
## Ainda em aberto (me pergunte quando chegar a hora)
- Quais bancos exportam OFX/CSV e com que colunas.
- Quais tipos de contrato vou ingerir primeiro.
- Categorias de despesa.
- Criptografia na caixa (partição de dados com senha?) e se a caixa precisa
  dos valores reais do .env para anonimizar as perguntas do chat.
- Ferramenta de criptografia do backup (nova dependência: avisar antes).
- Tailscale na caixa 3 (armv7): conferir suporte antes da etapa 6.
- Modelo de embeddings do RAG (vai para a API; ZDR cobre embeddings).

## Para começar
Leia tudo, me diga em poucas linhas o que entendeu, aponte qualquer
contradição ou risco que eu não considerei, e proponha a etapa 1
(listando os arquivos) antes de criar qualquer coisa.
