# Implantação na caixa (preparada, NADA foi feito na caixa)

Estes arquivos são MODELOS. Nada aqui foi instalado, e ninguém se conectou na caixa. Antes de qualquer SSH ou
mudança lá, o dono precisa pedir. Os endereços, o nome da caixa e os caminhos reais ficam em `chave_claude.md`
(privado); aqui só há caminhos genéricos (`/opt/grammateus`).

## Antes de instalar: a pendência do `cffi` (achada na auditoria de 18/12/2026)
A caixa é armv7 (32 bits) e não compila nada. O `cryptography` (backup) TEM wheel armv7, mas depende do `cffi`,
que **não tem wheel armv7 no PyPI** (conferido para as versões 1.17 a 2.1.1). Sem ela, o `pip install` tentaria compilar
o `cffi` na caixa (precisa de `gcc`, `libffi-dev` e `python3-dev`). Todo o resto das dependências tem wheel armv7.
Opções, para o dono escolher (nenhuma foi aplicada):
1. Instalar na caixa as ferramentas de compilação só para esta instalação (`build-essential libffi-dev`; o Python do
   `uv` traz os cabeçalhos) e compilar o `cffi` uma vez (alguns minutos; a RAM de 970 MB deve bastar). Depois pode
   remover as ferramentas. Quebra a regra "sem compilar", por isso exige a sua decisão.
2. Compilar a wheel do `cffi` no PC (emulando armv7, ex.: Docker com QEMU) e levar o `.whl` pronto para a caixa.
3. Trocar a criptografia do backup por outra biblioteca com wheel armv7 (a `pycryptodome(x)` também não tem wheel
   armv7 no PyPI, então não resolve).

## Passos (quando o dono mandar)
1. Usuário `grammateus` sem login; pastas `/opt/grammateus/{app,dados,backups}` (dados e backups modo 700).
2. Python 3.12 pelo `uv` (como no VetFlow) e `venv`; instalar `requirements.txt` (sem o `pytest`, que não é preciso
   na caixa; resolver o `cffi` pela opção acima).
3. Copiar o código para `/opt/grammateus/app` e o `.env` (modo 600) para a raiz do app. O `.env` da caixa é só o do
   painel/bot: `PASTA_DADOS=/opt/grammateus/dados`, chave da Mistral, valores `ANON__`, `TELEGRAM_*`, `BACKUP_*`
   (`BACKUP_DESTINO=/opt/grammateus/backups`), `FUSO_HORARIO`, `PAINEL_HOSTS` (nome do Tailscale), `AVISO_*`.
4. Levar só o banco JÁ anonimizado (cópia com `sqlite3 .backup`) ou importar de novo pelo painel (Ajustes). Nada de original.
5. Copiar os `.service` e o `.timer` para `/etc/systemd/system/`, `systemctl daemon-reload`, e
   `systemctl enable --now grammateus-painel grammateus-bot grammateus-backup.timer`.
6. Tailscale (conferir antes que há versão para armv7): `tailscale serve --bg 8000` (ou a porta do painel). 2FA e
   aprovação de dispositivos ligados na conta. Primeiro acesso: criar o login com `python -m scripts.configurar_acesso`
   NA caixa (o painel do banco real recusa tudo sem login).

## Vigia do celular (o dono tem um; o desenho abaixo segue o jeito dele)
O vigia consulta cada caixa por SSH com uma chave travada que só roda o comando `vigia-cmd`. Para o Grammateus,
sem abrir nada novo, bastam dois comandos novos nesse `vigia-cmd` da caixa (o dono edita; o Claude só escreve o trecho):
- `grammateus-saude` → roda `python -m scripts.saude`. Saída: `OK idade=42 agora=<hora da caixa>` ou `PARADO ...`.
  O bot regrava `PASTA_DADOS/batimento.txt` a cada 30 s; mais de 5 min sem bater = bot parado. O vigia avisa "bot parou"
  (e "voltou"), como já faz com as caixas.
- Relógio dessincronizado: o `agora=` vem da caixa; o vigia compara com o relógio do celular e avisa se a diferença
  passar do limite (ex.: 120 s). Sem relógio certo, os avisos e lembretes saem na hora errada.
- `backup-grammateus` → imprime o pacote mais recente de `/opt/grammateus/backups` (já criptografado). O celular
  BUSCA o arquivo (é o jeito que ele já faz com as outras caixas) e guarda os 5 últimos. Nada em texto aberto no celular.
