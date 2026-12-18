"use strict";

// Aba Ajustes: limite mensal. Grava (confirmado: true). O valor digitado em reais vira centavos inteiros.

function reaisParaCentavos(texto) {
  const limpo = texto.trim().replace(/^R\$\s*/i, "").replace(/\./g, "").replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(limpo)) return null;
  return Math.round(parseFloat(limpo) * 100);
}

function mostrarLimite(dados) {
  const origens = { painel: "definido aqui no painel", env: "vindo do .env" };
  $("limite-atual").textContent =
    dados.limite_centavos === null
      ? "Nenhum limite definido ainda."
      : `Limite atual: ${MOEDA.format(dados.limite_centavos / 100)} (${origens[dados.origem]}).`;
  $("limite-remover").disabled = dados.origem !== "painel";
}

async function carregarLimite() {
  try {
    mostrarLimite(await buscar("/api/ajustes"));
  } catch (e) {
    mostrarErro("limite-erro", "Não consegui carregar o limite.");
  }
}

async function salvarLimite(centavos) {
  mostrarErro("limite-erro", "");
  try {
    const r = await fetch("/api/ajustes/limite", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ limite_centavos: centavos, confirmado: true }),
    });
    if (r.status === 401) window.location.replace("/entrar");
    const dados = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(dados.erro || "Confira o valor (entre R$ 0,01 e R$ 1.000.000,00).");
    mostrarLimite(dados);
    $("limite-form").reset();
  } catch (e) {
    mostrarErro("limite-erro", e.message);
  }
}

$("limite-form").addEventListener("submit", (evento) => {
  evento.preventDefault();
  const centavos = reaisParaCentavos($("limite-valor").value);
  if (centavos === null || centavos < 1) {
    mostrarErro("limite-erro", "Digite um valor em reais, por exemplo 4500,00.");
    return;
  }
  salvarLimite(centavos);
});
$("limite-remover").addEventListener("click", () => salvarLimite(null));
document.addEventListener("aba:mostrada", (e) => {
  if (e.detail === "ajustes") carregarLimite();
});
