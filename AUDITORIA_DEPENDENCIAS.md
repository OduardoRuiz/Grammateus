# Auditoria das dependências (18/12/2026)

Feita à mão, sem atualizar nada. Sem dados do dono. Repetir antes de cada implantação e de tempos em tempos
(`pip-audit` roda num ambiente à parte; ver o fim do arquivo).

## Vulnerabilidades conhecidas
`pip-audit -r requirements.txt` (versão 2.10.1, num venv separado, consultando o banco de avisos da PyPA, inclui as
dependências indiretas): **nenhuma vulnerabilidade conhecida**.

## Versões fixadas e wheels armv7
Todas as 10 dependências diretas estão fixadas com `==`. Wheels para a caixa (armv7, Python 3.12, sem compilar),
conferidas com `pip download --only-binary=:all: --platform manylinux_2_31_armv7l ...`:

| Pacote | Versão | Wheel armv7 |
|---|---|---|
| fastapi, starlette, pydantic, pydantic-settings, pydantic-core, sqlalchemy, httpx, httpcore, anyio, h11, uvicorn, click, pypdf, tzdata, certifi, idna e demais indiretas | fixadas | sim (ou Python puro) |
| cryptography | 51.0.1 | sim (`cp311-abi3-manylinux_2_31_armv7l`) |
| **cffi** (exigido pelo cryptography) | 2.0 a 2.1.1 | **NÃO** (nem as 1.17): precisaria compilar na caixa |

**Ação pendente (do dono):** escolher como resolver o `cffi` na caixa; opções em `implantacao/LEIA-ME.md`.
Observação: `pytest` está no `requirements.txt` e não é preciso na caixa (desenvolvimento).

## O que cada biblioteca faz com rede e disco
- `httpx`: só chamadas de saída para a Mistral e o Telegram (endereços fixos vindos do `.env`); sem proxy implícito
  além do padrão do ambiente. Erros nunca incluem o conteúdo enviado.
- `uvicorn`/`fastapi`: o painel escuta só em 127.0.0.1; sem túnel público.
- `pypdf`: lê o PDF em memória (Python puro), sem rede, sem escrever em disco.
- `cryptography`: AES-GCM do backup, local. `tzdata`: só dados. `sqlalchemy`: SQLite local.
- Nenhuma delas grava o conteúdo das requisições em log nesta configuração.

## Licenças
MIT: fastapi, pydantic, pydantic-settings, sqlalchemy, pytest. BSD-3-Clause: uvicorn, httpx, pypdf.
Apache-2.0 ou BSD-3-Clause: cryptography. Apache-2.0: tzdata. Todas permitem uso pessoal sem restrição.

## Em aberto
- Travar também os hashes das dependências (`pip install --require-hashes`): mais seguro, mais trabalho a cada
  atualização. Não feito.
- Atualizar só com testes e mutação rodando, um pacote por vez.

## Como repetir
```powershell
python -m venv $env:TEMP\venv_audit
& $env:TEMP\venv_audit\Scripts\python -m pip install -r requirements-dev.txt   # só dev; não vai para a caixa
& $env:TEMP\venv_audit\Scripts\python -m pip_audit -r requirements.txt
```
