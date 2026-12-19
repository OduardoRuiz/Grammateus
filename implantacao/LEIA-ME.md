# Implantação na caixa (preparada, NADA foi feito na caixa)

Estes arquivos são MODELOS. Nada aqui foi instalado, e ninguém se conectou na caixa. Antes de qualquer SSH ou
mudança lá, o dono precisa pedir. Os endereços, o nome da caixa e os caminhos reais ficam em `chave_claude.md`
(privado); aqui só há caminhos genéricos (`/opt/grammateus`).

## O `cffi` está RESOLVIDO (19/12/2026), falta só instalar quando o dono mandar
A caixa é armv7 (32 bits). O `cryptography` 51.0.1 TEM wheel armv7 (conferido na caixa com Python 3.12 do `uv`), mas depende
do `cffi`, que não tem wheel cp312 armv7 (o piwheels só tem cp311 e cp313). Os outros pacotes do `requirements.txt` têm
wheel e instalam sem compilar (o `sqlalchemy` não puxa `greenlet`; `pydantic-core` tem wheel). Solução testada:
1. O `cffi` foi compilado UMA vez na própria caixa (2 min, menos de 300 MB de RAM) e a wheel `cffi-2.1.1-cp312-...-linux_armv7l.whl`
   (mais `pycparser`, Python puro) ficou guardada fora do repositório (ver `chave_claude.md`). As ferramentas de compilação foram
   removidas e a caixa voltou ao estado de antes.
2. Testado lá: instalou só com essas wheels (`--no-index --find-links`), `import cffi` ok e AES-256-GCM com o `cryptography`
   cifrou e decifrou (cerca de 13 MB/s, bastante para o backup).
3. Na implantação: copiar as duas `.whl` para uma pasta `wheelhouse` na caixa e instalar o `cffi` e o `pycparser` ANTES:
   `uv pip install --python <venv>/bin/python --only-binary :all: --no-index --find-links ~/wheelhouse cffi`
   e depois o resto do `requirements.txt` (sem a linha do `pytest`).
4. Só vale para Python 3.12 armv7. Se a versão do Python da caixa mudar, recompilar (precisa de `build-essential` e
   `libffi-dev` temporários). Uso sem `uvicorn[standard]` (`uvloop` e `httptools` não têm wheel armv7).

## Passos (quando o dono mandar)
1. Usuário `grammateus` sem login; pastas `/opt/grammateus/{app,dados,backups}` (dados e backups modo 700).
2. Python 3.12 pelo `uv` (como no VetFlow) e `venv`; instalar `requirements.txt` (sem o `pytest`, que não é preciso
   na caixa; instalar antes o `cffi` da wheelhouse, ver acima).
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
