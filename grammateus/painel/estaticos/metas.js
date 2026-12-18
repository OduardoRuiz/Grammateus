"use strict";

// Aba Ajustes: metas por categoria. Grava com confirmado: true; o valor em reais vira centavos inteiros.

async function enviarMeta(categoria, centavos) {
  mostrarErro("meta-erro", "");
  try {
    const r = await fetch("/api/metas", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ categoria, limite_centavos: centavos, confirmado: true }),
    });
    if (r.status === 401) window.location.replace("/entrar");
    const dados = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(dados.erro || "Confira o valor (entre R$ 0,01 e R$ 1.000.000,00).");
    mostrarMetas(dados);
    return true;
  } catch (e) {
    mostrarErro("meta-erro", e.message);
    return false;
  }
}

function mostrarMetas(dados) {
  $("meta-lista").replaceChildren(
    ...dados.metas.map((m) => {
      const li = document.createElement("li");
      const texto = document.createElement("span");
      texto.textContent =
        `${m.categoria}: ${MOEDA.format(m.gasto_centavos / 100)} de ${MOEDA.format(m.meta_centavos / 100)} (${m.percentual}%)`;
      const apagar = document.createElement("button");
      apagar.type = "button";
      apagar.className = "mini";
      apagar.textContent = "Apagar";
      apagar.addEventListener("click", () => enviarMeta(m.categoria, null));
      li.append(texto, apagar);
      return li;
    }),
  );
}

async function carregarMetas() {
  const seletor = $("meta-categoria");
  try {
    if (!seletor.options.length) {
      for (const c of (await buscar("/api/categorias")).categorias.filter((x) => x !== "fatura do cartão")) {
        seletor.add(new Option(c, c));
      }
    }
    mostrarMetas(await buscar("/api/metas"));
  } catch (e) {
    mostrarErro("meta-erro", "Não consegui carregar as metas.");
  }
}

$("meta-form").addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const centavos = reaisParaCentavos($("meta-valor").value);
  if (centavos === null || centavos < 1) {
    mostrarErro("meta-erro", "Digite o valor em reais, por exemplo 800,00.");
    return;
  }
  if (await enviarMeta($("meta-categoria").value, centavos)) $("meta-form").reset();
});

document.addEventListener("aba:mostrada", (e) => {
  if (e.detail === "ajustes") carregarMetas();
});
