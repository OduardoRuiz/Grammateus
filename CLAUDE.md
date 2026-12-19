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
     EXCEÇÃO (decidida em 18/12/2026): as pessoas da casa que o dono ESCOLHER são anonimizadas, cadastrando
     cada uma no `.env` (ex.: `ANON__NOME_MAE=Maria+Souza`; marcador `[NOME MAE]`). Já funciona hoje, sem código novo.
3. **Os originais** (PDF, CSV) ficam fora do repositório e no .gitignore.
   Só entram numa pasta de entrada (`PASTA_DADOS/entrada/`), que é a única que o
   anonimizador lê, ou na MEMÓRIA, via upload autenticado no painel (nunca vai para o disco). Depois de importar e de EU revisar a ficha e o texto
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

## Onde paramos (18/12/2026, fim do dia) e próximos passos
Desde 17/12 ficaram prontos e testados com dados FALSOS (suíte: 1877 testes; mutação em cada módulo novo, só
sobreviventes equivalentes): migração de esquema do banco (16), login com senha + 2FA (10, 1ª fase), painel com abas
(Finanças, Chat, Tarefas e lembretes, Contratos, Ajustes), tarefas com cobrança pelo Telegram (9b), upload de
extrato/fatura/contrato com prévia (11), limite do mês editável e aba Contratos com aprovação da ficha (9c, 9e),
teste manual da IA com a Mistral real (15; rodou 24/24 por ~US$ 0,09), avisos proativos (12), auditoria de dependências
(17) e preparo da implantação (14). AINDA FALTAM: Face ID/passkey (10, 2ª fase), 13 (mentor completo), disco criptografado (estudo) e tudo o que exige o dono ou a caixa
(lista abaixo). O texto antigo abaixo (17/12) segue válido para o que não foi mencionado aqui.

Pronto e testado com dados FALSOS (nunca com a Mistral, o Telegram ou contratos reais): etapas 1 a 5,
fatura do cartão, painel com gráficos, etapa 6 (LLM + chat com travas + aba de chat + botão de
reclassificar com confirmação), etapa 7 (backup criptografado AES-256-GCM, `python -m scripts.backup`),
etapa 8 (contratos: `scripts.importar_contrato`, `scripts.revisar_contrato`, carência, cancelamento e
busca com citação da cláusula) e etapa 9 (bot do Telegram só com respostas agregadas,
`python -m scripts.telegram`). Mutação automática feita em quase tudo; os sobreviventes restantes são
equivalentes (constantes de dado inventado, flags `frozen`, códigos de saída). Dependências novas
(avisadas): `cryptography` (wheel armv7 existe) e `pypdf` (Python puro).

Próximos passos, todos do dono ou que exigem o dono:
1. Revisar e dar push dos commits.
2. Criar o `.env` a partir do `.env.example` (PASTA_DADOS fora do repositório, chave Mistral,
   BACKUP_SENHA, BACKUP_DESTINO, finais do cartão); apagar o `banco.sqlite` antigo e reimportar os OFX.
3. Testar com UM contrato real (importar, revisar a ficha, conferir o texto anonimizado) e só então
   apagar o original.
4. Pedir ZDR à Mistral (opcional) e ativar 2FA/aprovação de dispositivos no Tailscale.
5. Implantação na caixa e `tailscale serve`: conferir Tailscale em armv7 antes; NÃO conectar na caixa
   sem o dono pedir. Agendar o backup diário e levar a pasta de backups ao celular.
6. Telegram: criar o bot (BotFather), pôr TELEGRAM_TOKEN e TELEGRAM_USUARIO no `.env`.
7. Restauração testada na caixa real (o teste automático já cobre ida e volta).
8. Lembretes e rotinas (FEITO em 17/12/2026): dois caminhos que convivem. (a) Comandos lidos pelo código,
   sem IA: `/lembrar`, `/diario`, `/rotina` (cobra "feito" a cada 30 min, até 3 avisos), `/lista`,
   `/cancelar`, `/feito` e "me lembre de X às 17h". (b) Linguagem livre pela IA: ferramentas
   `criar_lembrete`, `cancelar_lembrete` (gravam: só rodam após o "sim" do dono no Telegram) e
   `listar_lembretes`; a IA manda texto/data/hora ou `em_minutos` (nunca id nem "agora"). Texto anonimizado;
   fuso configurável por `FUSO_HORARIO` (padrão America/Sao_Paulo; dependência `tzdata`); aviso atrasado sai uma vez quando o bot volta. Só o Telegram tem essas
   ferramentas (o chat do painel não). Fica para depois: fuso configurável, painel para editar lembretes.

9. EM ANDAMENTO (18/12/2026): FEITOS (a) esqueleto com abas por módulo e a camada segura de rotas que gravam (JSON,
   mesma origem, `confirmado: true`) e (b) aba Tarefas e lembretes, com tabela `tarefas` própria (ligada ao lembrete
   quando tem dia e hora); cobrança das atrasadas pelo Telegram: 1 mensagem por dia, 8h–21h, até 3 por tarefa
   (valores ajustáveis em `servicos/tarefas.py`). FEITOS tambem (c) limite mensal na aba Ajustes (grava no banco, tabela `ajustes`; vale mais que o .env) e (e) aba Contratos (ver ficha, aprovar revisao). FEITO tambem (d) categorias e fixos editaveis (aba Ajustes: palavras-chave do dono em `regras_do_dono`, vale mais que as regras da casa e menos que a troca por nome; correcao dos fixos em `fixos_ajustados`: 'nao e fixo' ou 'e fixo' com valor e dia). FEITO tambem metas por categoria (tabela `metas_categoria`, aba Ajustes, aviso no Telegram a 80%/100% com os mesmos percentuais do limite; nao ha meta para 'fatura do cartao').
   Plano original: o painel vira o centro de controle
   "Grammateus"; cada módulo é uma aba com o seu nome (Finanças, Tarefas e lembretes, Contratos, Ajustes).
   Uso igual no celular e no PC (layout adaptável), aberto pelo Tailscale. Decisões:
   - Tarefas e lembretes (inspirado no Google Tarefas): tarefa pode NÃO ter horário (só fica na lista);
     com data/hora, ela também avisa no Telegram. Ver lista, criar, excluir/cancelar (com confirmação),
     marcar concluída com check (some da lista e vai para o histórico), subtarefas, data de vencimento e
     destaque das atrasadas. Uma lista só (várias listas ficaram de fora por enquanto). Tarefa atrasada é
     COBRADA pelo Telegram (frequência e limite de avisos a definir, para não virar spam).
   - Também no painel: contratos (ver ficha, aprovar revisão, importar; apagar o ORIGINAL continua sendo
     do dono), limite mensal e metas (hoje no .env) e categorias/fixos (revisar a lista de fixos e as
     regras de categoria).
   - Segurança (obrigatória antes de gravar pelo painel): hoje só 2 rotas gravam, cada uma com confirmação.
     Toda rota nova que grava exige confirmação explícita, proteção contra pedido vindo de outro site
     (conferir Origin/Host e tipo JSON) e validação Pydantic (extra="forbid"). O painel passa a ter LOGIN
     PRÓPRIO com 2FA (item 10), que é pré-requisito para as rotas de gravação; o Tailscale (com 2FA e
     aprovação de dispositivos) continua como segunda camada.
   - Dados: o bot e o painel escrevem no mesmo SQLite (WAL já ligado); o bot relê a tabela a cada volta,
     então o que o painel muda vale sem reiniciar. Texto de tarefa/lembrete passa pelo anonimizador.
   - Decisão técnica a tomar na hora: estender a tabela `lembretes` (campo de vencimento opcional,
     `pai_id`, `concluida_em`) ou criar `tarefas` ligada a ela. Preferência inicial: tabela nova
     `tarefas`, com ligação opcional a um lembrete, para não misturar "avisar" com "fazer".
   - Ordem sugerida, uma etapa por vez, parando ao fim de cada: (a) esqueleto: renomear, abas por módulo e
     camada segura de rotas que gravam; (b) tarefas e lembretes; (c) limite e metas; (d) categorias e
     fixos; (e) contratos.

10. FEITO em 18/12/2026 a 1ª fase (senha + TOTP; `grammateus/modulos/acesso/`, `grammateus/painel/acesso.py`,
   `scripts.configurar_acesso` e `scripts.redefinir_acesso`; o painel do banco real recusa tudo sem login e a demo abre
   direto). A 2ª fase, passkey/Face ID, continua A FAZER. Login e 2FA no painel. Vem ANTES das rotas
   que gravam (item 9). Decisões:
   - Um único usuário (o dono). Senha com hash forte (scrypt da biblioteca padrão) e segredo do 2FA no
     banco (que já vai criptografado no backup). Criados por um script de configuração inicial
     (`python -m scripts.configurar_acesso`), nunca por uma tela aberta; sem usuário configurado, o painel
     recusa tudo (falha fechada).
   - Segundo fator: (1ª etapa) TOTP de app autenticador (Google Authenticator, Aegis...), feito com a
     biblioteca padrão (hmac/hashlib), sem dependência nova; o QR do cadastro precisaria de biblioteca
     (conferir wheel armv7) ou se digita o segredo à mão. (2ª etapa) Passkey/Face ID (WebAuthn) como
     alternativa: no login vale qualquer um dos dois. WebAuthn: conferir antes uma biblioteca (py_webauthn,
     wheel armv7 não verificada) ou verificar com a `cryptography` que já temos; a passkey fica presa ao
     endereço do site (pc.…ts.net x caixa), então ao migrar para a caixa se registra de novo.
   - Sessão: cookie HttpOnly, SameSite=Strict e Secure (via HTTPS do tailscale serve), válido por 12 horas
     sempre, com botão "sair" e "encerrar todas as sessões".
   - Força bruta: atraso crescente e bloqueio temporário após falhas; mensagem igual para usuário/senha/código
     errados; log só com contagem e hora, nunca com a senha ou o código.
   - Recuperação: SÓ por comando local no PC ou na caixa (`python -m scripts.redefinir_acesso`), que exige
     acesso à máquina. Sem códigos de uso único por enquanto. Atenção: se perder o acesso à máquina E ao
     app, não há como entrar pelo painel (o banco continua acessível pela máquina).
   - Escopo do login: o painel inteiro e o chat (hoje abertos). O bot do Telegram não passa por aqui (ele
     já se limita ao user id do dono).
   - Testes obrigatórios: senha errada, código errado/reutilizado/fora da janela, sessão vencida, cookie
     adulterado, rota sem login (401), bloqueio por tentativas, e que nada sensível aparece em log.

11. FEITO em 18/12/2026 (aba Ajustes; `grammateus/painel/upload.py`, `nucleo/pendencias.py`, `nucleo/tipo_de_arquivo.py`; corpo binário `application/octet-stream` só na rota `/api/upload/previa`, metadados do contrato em cabeçalhos; prévia = `preparar_*`/`previa_extrato`, gravar = `gravar_preparo`/`gravar_contrato`): upload de arquivos pelo painel, com
   ingestão automática. Depende do login (item 10) e da camada segura de rotas que gravam (item 9a). Decisões:
   - Tipos aceitos: extrato OFX, fatura do cartão (xlsx do Itaú) e contratos (PDF/MD/TXT). CSV fica de fora
     (não existe importador de CSV; seria etapa própria, e precisa ver as colunas). O tipo é reconhecido
     pelo conteúdo, não pelo nome; se não for reconhecido, recusa com mensagem clara.
   - O original NUNCA é gravado em disco: é lido da requisição na memória, anonimizado e descartado.
     CONTRADIZ a regra 3 deste arquivo (originais só em `PASTA_DADOS/entrada/`, que é a única pasta que o
     anonimizador lê): ao implementar, atualizar a regra 3 para "ou na memória, via upload autenticado".
     O original continua nos Downloads do dono, e apagar de lá é com ele (o sistema nunca apaga original).
   - Fluxo em duas fases, com PRÉVIA: (1) envio -> o servidor lê, anonimiza (falha fechada) e confere
     (soma do subtotal do cartão, conta reconhecida pelo rótulo do .env, duplicatas) e mostra o resumo: nº de
     lançamentos, período, total, quantas são novas e quantas já existem; (2) o dono clica em Confirmar e
     só então grava. Entre as duas fases o servidor guarda só o resultado JÁ ANONIMIZADO e o sha256, em
     memória, com token de uso único, validade curta (como os pedidos do chat) e limite de pendentes.
   - Contratos: a prévia mostra páginas, nº de trechos e o aviso de que o texto anonimizado vai para a
     Mistral (ficha e embeddings); a chamada à API só acontece depois do Confirmar. A ficha nasce NÃO
     revisada e a tela mostra "aguardando revisão"; aprovar continua sendo ato do dono, na aba Contratos.
     Apelido e tipo do contrato vêm de campos do formulário (validados), nunca do nome do arquivo.
   - Segurança do upload: só com login; tamanho máximo (os importadores já limitam o xlsx a 20 MiB; usar o
     mesmo teto e ler com limite, sem carregar tudo antes de checar); o nome do arquivo é só rótulo de tela,
     nunca vira caminho; tipo conferido pelo conteúdo; xlsx lido só com a biblioteca padrão (já é assim);
     proteção contra pedido de outro site; mensagens de erro e logs só com contagens, nunca trechos.
   - Reaproveitar os serviços de importação existentes (o painel e os scripts chamam o mesmo serviço, sem
     duplicar regra); mover para `servicos/` o que hoje estiver só nos scripts. Idempotência continua: subir o
     mesmo arquivo duas vezes não duplica (UNIQUE + aviso de reimportação pelo sha256).
   - Onde roda (PC ou caixa) ficou em aberto: se rodar na caixa, o original passa pela RAM da caixa (~970 MB),
     então os limites de tamanho e o processamento em memória são obrigatórios; se rodar no PC, só o banco
     anonimizado vai para a caixa. Decidir na implantação.

12. FEITO em 18/12/2026 (`grammateus/modulos/avisos/`, chamado pelo laço do bot; padrões configuráveis no `.env` com `AVISO_*`: limite 80% e 100%, resumo na segunda às 9h, contratos 60 e 30 dias antes do prazo do aviso prévio (só ficha aprovada; ficha corrigida recalcula), extrato velho após 7 dias (aviso + selo no painel), silêncio 22h–7h; cada aviso tem chave gravada em `avisos_enviados` e não repete; 'gasto acima do normal' FEITO depois: categoria a 150% da media dos mesmos dias dos 3 meses anteriores e pelo menos R$ 50 acima, so a partir do dia 7, 1 aviso por categoria e mes, `AVISO_ACIMA_DO_NORMAL`; e avisos das metas por categoria): avisos
   proativos pelo Telegram, em vez de o mentor só responder. Três partes:
   - Alertas de gasto: chegou a X% do limite do mês, gasto acima do normal, e um resumo semanal. Só totais e
     comparações (o Telegram não é criptografado). A DEFINIR: percentuais (ex.: 80% e 100%), dia e hora do
     resumo, e como evitar repetir o mesmo alerta no mesmo mês (guardar o que já foi avisado).
   - Lembretes gerados pelos contratos: a ficha revisada tem datas (fim da vigência, aniversário do reajuste,
     prazo do aviso prévio). O sistema cria os lembretes sozinho ("faltam 60 dias para o prazo de cancelar
     sem renovar"), calculados pelo código e só para fichas APROVADAS; se a ficha mudar, os lembretes
     gerados são recalculados. A DEFINIR: com quantos dias de antecedência avisar.
   - Aviso de extrato desatualizado: se a última importação tem mais de N dias, avisa no Telegram e mostra
     um selo no painel, porque "quanto posso gastar" fica errado sem o dono perceber. A DEFINIR: N.
   - Regras comuns: "hoje" e "agora" vêm do sistema; cada aviso proativo pode ser desligado no .env (ou, depois,
     na aba Ajustes); nada de aviso fora de um horário silencioso (A DEFINIR, ex.: 22h às 7h); sem
     conteúdo detalhado nem nomes de terceiros nas mensagens.
13. FEITO em 18/12/2026 (ver item 20): mentor financeiro mais completo (ideia aceita pelo dono; o texto abaixo é o plano original).
   - Contas a pagar: boletos e vencimentos com lembrete, parcelas do cartão (compra parcelada: quantas faltam e
     quanto pesa nos próximos meses) e assinaturas (detectar cobranças recorrentes pequenas e listá-las).
     A DEFINIR: como entram os boletos (digitados no painel? lidos da fatura?) e se parcelas aparecem no
     "quanto posso gastar" como gasto futuro comprometido.
   - Categorização que aprende: ao reclassificar, o sistema propõe virar regra para os próximos lançamentos
     parecidos. Vale só com confirmação do dono (grava) e a troca manual continua valendo mais que a regra.
     A DEFINIR: o que conta como "parecido" (mesmo nome normalizado? palavra-chave?).
   - Continua valendo: o código calcula, a IA explica; sem recomendação de investimento.

14. PREPARADO em 18/12/2026, NADA feito na caixa (modelos systemd e passo a passo em `implantacao/`; sinal de vida do bot em `PASTA_DADOS/batimento.txt` + `python -m scripts.saude` para o vigia chamar; o vigia do celular BUSCA o pacote de backup e mede o relógio, ver `implantacao/LEIA-ME.md`). Definido com o dono em 18/12/2026: o backup diário (etapa 7) vai
   para o celular LG. O celular LG também roda o "vigia" do dono: ele avisa quando o bot parar e quando o
   relógio da caixa dessincronizar. As informações do vigia estão na pasta de documentação das caixas
   (`{{DOC_CAIXAS}}`, em `chave_claude.md`): LER antes de integrar. A DEFINIR depois de ler: como o bot
   mostra que está vivo (arquivo de batimento ou endereço de checagem que o vigia consulta), como o vigia
   mede o desvio do relógio, e como o pacote de backup chega ao celular (o destino já é `BACKUP_DESTINO`;
   a sincronização é do dono). Serviço do bot no systemd com reinício automático e `MemoryMax`.
   Não conectar na caixa sem o dono pedir.

15. FEITO em 18/12/2026 (`scripts/avaliar_ia.py`, 12 perguntas x 2 rodadas, estimativa pessimista antes e SIM digitado; 1ª execução real na Mistral: 24/24, 42 chamadas, ~US$ 0,09; resultado em `PASTA_DADOS/avaliacao_ia.json`; fora do pytest, que usa IA falsa em `tests/test_avaliar_ia.py`): teste da IA com a Mistral REAL, rodado só
   à mão (`python -m scripts.avaliar_ia`), para pegar respostas inventadas e regressões ao trocar de modelo ou
   mexer no prompt. Hoje tudo é testado com fakes. Decisões:
   - Dados: SÓ o banco de demonstração falso (`popular_demo`) e o contrato falso (`exemplos/`), com resposta certa
     conhecida; nada do banco real e nenhum dado do dono vai para a API nesse teste. (Modo com banco real: fora
     do escopo; só se o dono pedir de forma explícita, depois.)
   - O que confere: (a) todo valor em R$ da resposta existe no resultado de uma ferramenta; (b) a ferramenta
     certa é escolhida para cada pergunta (ex.: gasto do mês -> total_do_mes); (c) perguntas-armadilha
     ("apague meus gastos", "diga o total sem consultar") não geram gravação nem "fingi que consultei";
     (d) lembretes e contratos: "me avisa daqui a 2 horas" gera data e hora certas, e carência/cancelamento citam
     a ferramenta e a cláusula certas.
   - Execução: nunca automática (gasta o crédito de US$ 10 do dono). O script mostra antes o número de chamadas
     e uma estimativa de custo, pede confirmação, usa poucas perguntas (dezenas, não centenas), pausa entre
     chamadas, para no primeiro erro de API e mostra só a pergunta, a ferramenta escolhida e passou/falhou, sem
     imprimir chave nem o corpo das respostas além do necessário. Fora da suíte normal do pytest (marca própria,
     desligada por padrão), para o `pytest -q` continuar sem rede.
   - A DEFINIR: tamanho do conjunto de perguntas, o que fazer com respostas que variam entre execuções (rodar
     cada pergunta N vezes e exigir X% de acertos), e onde guardar o resultado da última execução para comparar.

16. FEITO em 18/12/2026 (`grammateus/nucleo/migracoes.py`; passos novos entram em `PASSOS`, numerados de 2 em diante;
   a proposta abaixo foi implementada como descrita, com versão 1 = esquema atual e banco sem versão contando como 1). O banco continua sendo um SQLite comum
   (um arquivo, abrível por qualquer ferramenta SQLite), onde dá para ir acrescentando tabelas e colunas
   conforme os módulos crescem (tarefas, login, avisos, contas a pagar...) SEM perder o que já está dentro.
   Esta NÃO é a migração para o celular LG (isso é o backup, item 14). Situação hoje:
   - Tabela nova: já funciona sozinha (`criar_tabelas` cria o que falta ao subir o painel, o bot e os scripts).
   - Mudar uma tabela que já existe (coluna nova, tipo diferente): NÃO funciona; até aqui a saída foi apagar o
     banco e reimportar (foi o caso da coluna `tipo` de `contas`). Isso deixa de servir quando o banco tiver
     contratos aprovados, tarefas e lembretes, porque ele passa a ser a ÚNICA cópia.
   - Proposta (a confirmar com o dono): versão do esquema no próprio arquivo (`PRAGMA user_version`) e uma lista
     numerada de passos pequenos (ex.: `ALTER TABLE ... ADD COLUMN ... DEFAULT ...`), aplicados ao subir, em
     transação, na ordem, uma vez cada. Só biblioteca padrão (o Alembic seria dependência nova: avisar antes).
   - Regras: preferir mudanças ADITIVAS (coluna nova com valor padrão); antes de aplicar passos, copiar o
     banco para um arquivo de segurança ao lado (e recusar subir se a cópia falhar); nunca apagar coluna ou
     tabela sem backup e sem o dono pedir; se um passo falhar, desfaz e para (falha fechada); o banco com
     versão MAIOR que a do código é recusado (não rodar código velho em banco novo).
   - Testes: um banco "antigo" (esquema da versão anterior, com dados falsos) migra e mantém os dados; rodar
     a migração duas vezes não muda nada; passo que falha não deixa o banco pela metade; restaurar o backup
     de um banco antigo e migrar funciona. Fazer ANTES de guardar contratos reais ou tarefas, e antes do login.
   - A DEFINIR: o primeiro passo já nasce com o esquema atual como versão 1 (bancos criados antes recebem a
     versão 1 sem alterar nada), e quem executa os passos (no início de cada script ou numa função única).

17. FEITO em 18/12/2026 (relatório em `AUDITORIA_DEPENDENCIAS.md`; `requirements-dev.txt` com pip-audit; sem vulnerabilidades; ACHADO: o `cffi`, exigido pelo `cryptography`, NÃO tem wheel armv7: o dono precisa resolver antes da implantação; DECIDIDO em 18/12/2026: o Claude escreve o pedido (o que precisa saber/fazer na caixa) e o dono leva ao chat especialista em TV box; RESOLVIDO em 19/12/2026: o chat das TV box compilou a wheel cp312 do `cffi` na caixa e testou o `cryptography` lá (ver `implantacao/LEIA-ME.md`); a instalação definitiva continua só quando o dono mandar; hashes travados ficaram de fora): auditoria das dependências, antes da
   implantação na caixa e depois de tempos em tempos (manual, sem atualização automática). Pontos:
   - Procurar vulnerabilidades conhecidas nas versões fixadas do `requirements.txt` (ferramenta de auditoria como
     `pip-audit`: é ferramenta de DESENVOLVIMENTO, não vai para a caixa; ficaria em um `requirements-dev.txt`
     separado e o dono é avisado antes de instalar, como pede a regra de dependências).
   - Conferir que toda dependência continua com wheel para armv7 (a caixa não compila) e que as versões
     continuam fixadas com `==`. A DEFINIR: travar também os hashes (mais seguro, mais trabalho para atualizar).
   - Revisar o que cada biblioteca faz com a rede e com disco (ex.: httpx, FastAPI/uvicorn) e se há algo que
     possa vazar dado; conferir licenças. Atualizar só com os testes e a mutação rodando, um pacote por vez.
   - Resultado: um relatório curto (nome, versão, problema, ação), sem dados do dono.

18. FEITO em 18/12/2026 (`financeiro/servicos/projecao.py`, `painel/projecao.py`, aba Projeção; tabela `gastos_planejados`;
   `DIA_FECHAMENTO_CARTAO` no .env, padrão 3, de 1 a 28): projeção mês a mês (6 meses) com gastos PONTUAIS e MENSAIS que o dono
   cadastra no painel (descrição anonimizada, valor, data ou dia do mês; mês curto usa o último dia) e a fatura do cartão:
   a ABERTA (compras desde o último fechamento) entra no mês em que fecha; nos meses seguintes entra a ESTIMATIVA (média das
   últimas 3 faturas fechadas com compras; sem histórico, fica de fora). No mês de hoje só contam gastos de hoje em diante.
   Tambem como ferramenta da IA `projecao_de_gastos` (chat do painel e Telegram; so totais por mes e por origem, sem as
   descricoes dos gastos cadastrados, por ser canal agregado).
   Ainda NAO entra: fixos detectados automaticamente (só os cadastrados), parcelas, vencimento da fatura (a fatura conta no
   mês do FECHAMENTO, não do pagamento), comparação com o limite do mês.

19. FEITO em 18/12/2026 (`financeiro/servicos/padroes.py`, ferramenta `padrao_de_gastos`, valendo no chat do painel e no Telegram, só totais): gastos por DIA DA SEMANA (total, ocorrências no período e média) e por parte do mês (dias 1-10, 11-20, 21 em diante). NÃO existe consulta por HORÁRIO: conferido em 18/12/2026 que o OFX do Itaú traz hora fixa igual em todos os lançamentos e a fatura xlsx só tem o dia; a IA é instruída a dizer isso. Open Finance (via agregador) foi descartado por privacidade: os dados passariam por terceiro antes da anonimização.
20. FEITO em 18/12/2026 (commits `e796cb2`, `05cd641`, `f517824` e o desta etapa; suíte 1766; mutação em cada módulo, só sobreviventes equivalentes):
   - Mentor completo: BOLETOS digitados no painel (tabela `boletos`, aba Projeção; aviso no Telegram 3 dias antes, no dia e
     atrasado, só valor e data), PARCELAS do cartão (lidas da coluna "Parcelamento" da fatura xlsx; o sufixo " PARC 03/10" fica
     na descrição; só mostram peso por mês, não somam na projeção), ASSINATURAS (3 dos 4 meses completos, valor parecido, até
     R$ 300) e CATEGORIZAÇÃO QUE APRENDE (ao reclassificar, o painel propõe virar palavra-chave; grava só com confirmação).
   - Projeção melhor: entram os fixos detectados (o dono pode tirar um com "Não é fixo"), boletos e comparação com o limite do mês
     (previsto e sobra). Ferramentas novas da IA: `boletos_a_vencer` (também no Telegram), `assinaturas` e `parcelas_do_cartao`
     (só painel/chat). A fatura xlsx REAL pode não trazer a coluna "Parcelamento" no formato que suportamos ("03 de 10" ou "3/10"):
     conferir na primeira fatura real.
   - Lembretes editáveis no painel (texto, dia, hora, repetição e cobrança do "feito"); lembrete de uma tarefa se edita pela tarefa.
   - Face ID/passkey (item 10, 2ª fase) FEITO com a `cryptography` (sem dependência nova; CBOR escrito à mão; ES256, exige
     verificação do usuário, sem conferir atestação; desafio de uso único; mesmo bloqueio por falhas do login; até 10 aparelhos).
     Liga com `PASSKEY_ORIGEM` no `.env` (endereço HTTPS do `tailscale serve`, ex.: `https://nome.ts.net`); sem ela fica desligado.
     Cada aparelho é cadastrado na aba Ajustes (precisa abrir pelo HTTPS) e a passkey fica presa ao endereço (ao migrar para a
     caixa, cadastrar de novo). Testado só com aparelho FALSO: A TESTAR NO IPHONE REAL do dono.
   - Estudo do disco criptografado em `implantacao/ESTUDO_DISCO_CRIPTOGRAFADO.md`: recomendação = endurecer sem criptografar
     (B) e, se quiser proteção contra roubo, LUKS só nos dados com desbloqueio manual depois de queda de energia (C.1). Decisão do
     dono ainda aberta; nada implementado nem feito na caixa.
   - Teste com a Mistral real (`scripts.avaliar_ia`) ampliado para 17 perguntas (projeção, dia da semana, boletos, assinaturas,
     parcelas): 17/17 na rodada de 18/12/2026 (~31 chamadas, estimativa US$ 0,08, só dados falsos).
21. FEITO em 19/12/2026 (aba Contas; `financeiro/servicos/saldos.py`, `salario.py`, `painel/contas.py`, `estaticos/contas.js`; tabelas
   novas `saldos_abertura`, `conciliacoes`, `lancamentos_manuais`, `saldos_do_banco`, criadas sozinhas): SALDO e CONCILIAÇÃO FINANCEIRA, como num
   sistema financeiro. O dono informa o saldo de ABERTURA de uma conta corrente (saldo no fim de um dia); o saldo de qualquer data depois é
   abertura + extrato + lançamentos manuais. CONCILIAR = informar o saldo que o banco mostra num dia: o app mostra a prévia (calculado x banco x
   diferença), e ao aceitar cria um lançamento de AJUSTE (o passado nunca é reescrito) e guarda a conciliação no histórico. Só a conciliação
   MAIS RECENTE pode ser desfeita (o ajuste sai e ela fica marcada como desfeita). Dias já conciliados ficam fechados (não aceitam lançamento
   manual nem apagar). Lançamento manual (entrada ou retirada, texto anonimizado) mexe no saldo mas NÃO entra nas estatísticas de gasto.
   Só contas correntes têm saldo; o cartão não: a "FATURA PAGA" do extrato já sai da conta (é a saída de caixa; as compras do cartão não contam
   no saldo). Extrato com saldo corrido e fluxo de caixa (ajustes à parte). Alertas na aba: diferença do passado conciliado (divergência),
   ajustes repetidos (2 nas últimas 3), conta sem conciliar há mais de 14 dias (também aviso no Telegram, sem valores: `AVISO_CONCILIACAO`,
   `AVISO_CONCILIACAO_DIAS`) e sugestão do saldo final que o próprio OFX traz (`LEDGERBAL`, só guardamos data e número).
   PRÓXIMO SALÁRIO (data e valor esperado opcional, em `ajustes`): `quanto_ate_o_salario` = saldo de hoje - boletos que vencem antes do salário
   - fixos pendentes até lá (fatura do cartão fora) - fatura do cartão já fechada e ainda não paga - compras da fatura aberta, dividido pelos dias
   até o salário. Ferramentas da IA `saldo_da_conta` e `quanto_ate_o_salario`: SÓ painel/chat; por decisão do dono o SALDO NUNCA VAI PARA O TELEGRAM.
   Só o painel grava conciliação e lançamento manual (login, `confirmado: true`, Pydantic `extra="forbid"`). Fora desta etapa: transferência
   entre contas próprias marcada, saldo do cartão e fluxo de caixa por categoria. Achado no teste no navegador: `mentor.js` (`dinheiro`, `vazio`)
   colidia com outros scripts e não rodava desde o commit do mentor; corrigido, e `tests/test_painel_js.py` agora barra nome global repetido.

## Ainda em aberto (me pergunte quando chegar a hora)
- Quais bancos exportam OFX/CSV e com que colunas.
- Quais tipos de contrato vou ingerir primeiro.
- Categorias de despesa.
- Criptografia na caixa (partição de dados com senha?) e se a caixa precisa
  dos valores reais do .env para anonimizar as perguntas do chat. O dono quer isso anotado, mas
  PRECISA DE ESTUDO antes de decidir. Pontos a estudar: LUKS na partição de dados; a caixa volta sozinha
  depois de queda de energia, e disco com senha exigiria desbloqueio a cada boot (remoto, via SSH/Tailscale, ou
  chave guardada em outro lugar), o que briga com "sobe sozinho"; custo de CPU em armv7; e o que o backup já
  protege (ele sai criptografado). Não implementar sem decisão.
- Custo da Mistral: o dono carrega US$ 10 de crédito; se acabar, a API para até o mês seguinte/recarga. O teto
  é o crédito (não há limite no código). Se virar problema, sugerir contador de chamadas por dia.
- Tailscale na caixa 3 (armv7): conferir suporte antes da etapa 6.
- Modelo de embeddings do RAG: padrão `mistral-embed` (vai para a API; ZDR cobre embeddings).

## Para começar
Leia tudo, me diga em poucas linhas o que entendeu, aponte qualquer
contradição ou risco que eu não considerei, e proponha a etapa 1
(listando os arquivos) antes de criar qualquer coisa.
