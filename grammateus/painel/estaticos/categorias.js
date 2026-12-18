"use strict";

// Aba Ajustes: palavras de categoria e correção dos gastos fixos. Tudo que grava manda confirmado: true.

async function enviarCategoria(caminho, corpo, idErro) {
  mostrarErro(idErro, "");
  try {
    const r = await fetch(caminho, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...corpo, confirmado: true }),
    });
    if (r.status === 401) window.location.replace("/entrar");
    const dados = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(dados.erro || "Não consegui gravar. Confira os campos.");
    mostrarCategorias(dados);
    return true;
  } catch (e) {
    mostrarErro(idErro, e.message);
    return false;
  }
}

function botaoMini(texto, aoClicar) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "mini";
  b.textContent = texto;
  b.addEventListener("click", aoClicar);
  return b;
}

function itemDaLista(texto, botao) {
  const li = document.createElement("li");
  const span = document.createElement("span");
  span.textContent = texto;
  li.append(span, botao);
  return li;
}

function mostrarCategorias(dados) {
  const seletor = $("regra-categoria");
  if (!seletor.options.length) {
    for (const c of dados.categorias) seletor.add(new Option(c, c));
  }
  const regras = $("regra-lista");
  regras.replaceChildren(
    ...dados.regras.map((r) =>
      itemDaLista(
        `"${r.palavra}" → ${r.categoria}`,
        botaoMini("Apagar", () => enviarCategoria("/api/categorias/regra/apagar", { palavra: r.palavra }, "regra-erro")),
      ),
    ),
  );
  const fixos = $("fixos-lista");
  const itens = dados.fixos.map((f) =>
    itemDaLista(
      `${f.nome}: ${MOEDA.format(f.valor_centavos / 100)}, dia ${f.dia}`,
      botaoMini("Não é fixo", () => enviarCategoria("/api/fixos/ajustar", { nome: f.nome, acao: "excluir" }, "fixo-erro")),
    ),
  );
  for (const a of dados.ajustes_de_fixos.filter((x) => x.acao === "excluir")) {
    itens.push(
      itemDaLista(
        `${a.nome}: tirado da lista por você`,
        botaoMini("Desfazer", () => enviarCategoria("/api/fixos/desfazer", { nome: a.nome }, "fixo-erro")),
      ),
    );
  }
  fixos.replaceChildren(...itens);
}

async function carregarCategorias() {
  try {
    mostrarCategorias(await buscar("/api/categorias/ajustes"));
  } catch (e) {
    mostrarErro("regra-erro", "Não consegui carregar as categorias.");
  }
}

$("regra-form").addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const ok = await enviarCategoria(
    "/api/categorias/regra",
    { palavra: $("regra-palavra").value, categoria: $("regra-categoria").value },
    "regra-erro",
  );
  if (ok) $("regra-form").reset();
});

$("fixo-form").addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const centavos = reaisParaCentavos($("fixo-valor").value);
  if (centavos === null || centavos < 1) {
    mostrarErro("fixo-erro", "Digite o valor em reais, por exemplo 120,00.");
    return;
  }
  const ok = await enviarCategoria(
    "/api/fixos/ajustar",
    { nome: $("fixo-nome").value, acao: "incluir", valor_centavos: centavos, dia: Number($("fixo-dia").value) },
    "fixo-erro",
  );
  if (ok) $("fixo-form").reset();
});

document.addEventListener("aba:mostrada", (e) => {
  if (e.detail === "ajustes") carregarCategorias();
});
