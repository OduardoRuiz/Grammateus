# Estudo: disco criptografado na caixa (18/12/2026) — SÓ ESTUDO, nada implementado, nada feito na caixa

Pergunta do dono: vale criptografar o disco da caixa (microSD de 32 GB, armv7, ~970 MB de RAM) e como? Este texto
reúne as opções, o custo e uma recomendação. Os pontos marcados **[A CONFERIR NA CAIXA]** dependem de olhar a caixa
real (kernel, CPU); isso só será feito quando o dono mandar conectar. Endereços e nomes ficam em `chave_claude.md`.

## O que está na caixa, e o que um ladrão levaria
| Item | Sensível? | Já protegido? |
|---|---|---|
| `banco.sqlite` (lançamentos e contratos ANONIMIZADOS) | médio: valores e nomes de terceiros ficam em claro | não, só o backup sai criptografado |
| `.env` (valores reais de CPF, nome, endereço; chave da Mistral; token do Telegram; senha do backup) | **alto** | só `chmod 600` |
| Pacotes de backup | alto | sim (AES-256-GCM), mas a SENHA do backup está no `.env` ao lado |
| Segredo do 2FA e hash da senha do painel (no banco) | alto | hash scrypt; o segredo do 2FA fica em claro no banco |

Conclusão: o que mais pesa é o `.env`. Quem pegasse o cartão (ou a caixa) leria tudo isso, inclusive a senha que abre
os backups. Por isso "criptografar o disco" ajuda de verdade, mas só se a chave NÃO ficar no mesmo cartão.

## Opções
**A. Nada além do que existe.** Zero custo. Risco: roubo físico expõe o `.env` e o banco. Aceitável só se a caixa
nunca sai de casa e o dono aceita o risco.

**B. Endurecer sem criptografar (barato, fazer de qualquer jeito).** Usuário `grammateus` sem login, `.env` e dados com
modo 600/700, serviço systemd com `ProtectSystem=strict`, `PrivateTmp=yes`, `NoNewPrivileges=yes`, sem swap em disco
(ou swap criptografado), sem core dump. Não protege contra roubo do cartão, mas reduz dano de uma invasão pela rede.

**C. LUKS2 numa partição só para os dados (`/opt/grammateus/dados` e backups).** O sistema continua em claro e sobe
sozinho; os dados só abrem depois de "desbloquear". O `.env` teria de ir para dentro da partição criptografada (o
serviço lê de lá) para a proteção valer.
- **Desbloqueio depois de queda de energia** (o ponto difícil: a caixa volta sozinha, mas o disco pede chave):
  1. *Manual por SSH/Tailscale:* a caixa sobe, os serviços ficam parados, o dono abre uma conexão e digita a senha
     (`cryptsetup open`), e então `systemctl start`. Seguro, mas o painel e o bot ficam fora do ar até o dono agir
     (o vigia do celular LG avisa que o bot parou). Simples, sem peça nova.
  2. *Chave em outro aparelho da rede (Tang/Clevis):* a caixa pede a chave a um servidor na casa e abre sozinha.
     Precisa de OUTRA máquina sempre ligada; se as duas caírem juntas, volta a depender do dono. Mais peças.
  3. *Chave guardada no mesmo cartão:* NÃO serve (quem leva o cartão leva a chave).
  4. Não há TPM em TV box: não existe a opção de "amarrar ao hardware".
- **Custo de CPU:** a maioria das TV boxes armv7 (Amlogic/Allwinner/Rockchip) roda o kernel em 32 bits, e algumas têm
  instruções de AES, outras não. Sem elas, o AES é feito por software (mais lento, mas o uso aqui é pequeno: um SQLite
  de poucos MB e um bot ocioso). **[A CONFERIR NA CAIXA]** rodar `cryptsetup benchmark` e ver se há `aes` em
  `/proc/cpuinfo` (Features).
- **Memória do `cryptsetup`:** o LUKS2 usa por padrão a função de senha `argon2id` com até 1 GiB de memória, que NÃO
  cabe em 970 MB. Ao criar a partição, limitar a memória (`--pbkdf-memory 256000`) ou usar `--pbkdf pbkdf2`.
- **Kernel:** precisa de `dm-crypt` e dos algoritmos AES-XTS no kernel do Armbian. **[A CONFERIR NA CAIXA]**
  (`zcat /proc/config.gz | grep -E 'DM_CRYPT|CRYPTO_XTS'`).
- **Desgaste do cartão:** LUKS não aumenta a escrita; cuidado só com `discard` (TRIM), que revela quais blocos estão
  livres e que muitos cartões SD nem aceitam. Deixar desligado.
- **Cabeçalho do LUKS:** se o cabeçalho corromper, os dados somem. Guardar uma cópia do cabeçalho
  (`cryptsetup luksHeaderBackup`) FORA da caixa e criptografada, junto com os backups.

**D. Disco inteiro (raiz) criptografado.** Mais trabalho (initramfs, SSH no boot com dropbear), mais risco de a caixa
não voltar sozinha, e em armv7 com 970 MB é a opção mais frágil. Não recomendada.

**E. Criptografia só dentro do app** (ex.: SQLCipher). Exige dependência nova sem wheel armv7 conhecida e a chave
ainda teria de ficar em algum lugar. Fora de questão agora.

## Recomendação
1. **Agora (barato):** fazer a opção **B** quando for implantar (já está parcialmente nos `.service` de `implantacao/`).
2. **Se o dono quiser proteção contra roubo:** opção **C com desbloqueio manual (C.1)**, só da partição de dados, com
   `.env` e banco lá dentro. Aceitando que, depois de uma queda de energia, o painel e o bot esperam o dono digitar a
   senha. O vigia do celular LG já avisa quando o bot para.
3. **Não fazer D nem E.**
4. Decisão do dono, ainda aberta: aceita ficar sem painel/bot depois de queda de energia até desbloquear (C.1)?
   Ou prefere o risco de roubo físico da opção A/B? Sem essa resposta, nada é implementado.
5. Antes de qualquer coisa, conferir na caixa (só quando o dono mandar conectar): CPU com AES, kernel com dm-crypt,
   RAM livre, e testar a restauração do backup depois de criar a partição.
