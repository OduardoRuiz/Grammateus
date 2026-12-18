"use strict";

// Aba Projeção: meses com gastos cadastrados + fatura do cartão. Grava com confirmado: true.

const NOMES_DE_MES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"];
const dataBR = (iso) => iso.split("-").reverse().join("/");
const reais = (centavos) => MOEDA.format(centavos / 100);

async function enviarProjecao(caminho, corpo, idErro) {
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
    mostrarProjecao(dados);
    return true;
  } catch (e) {
    mostrarErro(idErro, e.message);
    return false;
  }
}

function linha(texto, valor) {
  const li = document.createElement("li");
  const a = document.createElement("span");
  a.textContent = texto;
  const b = document.createElement("span");
  b.className = "valor";
  b.textContent = valor;
  li.append(a, b);
  return li;
}

// "Não é fixo": o detector errou. Usa a correção que já existe em Ajustes e pede confirmação.
function botaoNaoEFixo(nome) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "mini";
  b.textContent = "Não é fixo";
  b.addEventListener("click", async () => {
    if (!window.confirm(`Tirar "${nome}" dos gastos fixos? Ele some da projeção e da lista de fixos.`)) return;
    mostrarErro("projecao-erro", "");
    try {
      const r = await fetch("/api/fixos/ajustar", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nome, acao: "excluir", confirmado: true }),
      });
      if (r.status === 401) window.location.replace("/entrar");
      const dados = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(dados.erro || "Não consegui tirar dos fixos.");
      await carregarProjecao();
    } catch (e) {
      mostrarErro("projecao-erro", e.message);
    }
  });
  return b;
}

function mostrarProjecao(dados) {
  const f = dados.fatura_aberta;
  $("projecao-fatura").textContent =
    `Fatura aberta do cartão: ${reais(f.gasto_ate_hoje_centavos)} até hoje; fecha em ${dataBR(f.fecha_em)} (todo dia ${dados.dia_fechamento}).` +
    (dados.media_das_faturas_centavos === null ? " Sem faturas fechadas para estimar os meses seguintes." : ` Média das últimas faturas: ${reais(dados.media_das_faturas_centavos)}.`);

  $("projecao-meses").replaceChildren(
    ...dados.meses.map((m) => {
      const bloco = document.createElement("section");
      const titulo = document.createElement("h3");
      titulo.className = "subtitulo";
      titulo.textContent = `${NOMES_DE_MES[m.mes - 1]} de ${m.ano}: ${reais(m.total_centavos)}`;
      const notas = [];
      if (m.sobra_centavos !== null) {
        const sobra = m.sobra_centavos >= 0 ? `sobram ${reais(m.sobra_centavos)}` : `passa ${reais(-m.sobra_centavos)} do limite`;
        notas.push(`Contra o limite de ${reais(dados.limite_centavos)}: previsto ${reais(m.previsto_centavos)} (estimativa), ${sobra}.`);
      }
      if (m.parcelas_centavos > 0) notas.push(`Parcelas do cartão nesta fatura: ${reais(m.parcelas_centavos)} (já dentro da fatura).`);
      const ul = document.createElement("ul");
      ul.className = "lista";
      if (!m.itens.length) {
        const vazio = document.createElement("li");
        vazio.textContent = "Nada previsto.";
        ul.append(vazio);
      }
      for (const i of m.itens) {
        const quando = i.data ? `${dataBR(i.data).slice(0, 5)} · ` : "";
        const li = linha(`${quando}${i.descricao}${i.origem === "fixo" ? " (fixo detectado)" : ""}`, reais(i.valor_centavos));
        if (i.origem === "fixo") li.append(botaoNaoEFixo(i.descricao));
        ul.append(li);
      }
      bloco.append(titulo, ...notas.map((n) => Object.assign(document.createElement("p"), { className: "dica", textContent: n })), ul);
      return bloco;
    }),
  );

  $("gasto-lista").replaceChildren(
    ...dados.cadastrados.map((g) => {
      const quando = g.tipo === "mensal" ? `todo dia ${g.dia_do_mes}` : dataBR(g.data);
      const li = linha(`${g.descricao} (${quando})`, reais(g.valor_centavos));
      const apagar = document.createElement("button");
      apagar.type = "button";
      apagar.className = "mini";
      apagar.textContent = "Apagar";
      apagar.addEventListener("click", () => enviarProjecao("/api/projecao/gasto/apagar", { id: g.id }, "gasto-erro"));
      li.append(apagar);
      return li;
    }),
  );
}

async function carregarProjecao() {
  try {
    mostrarProjecao(await buscar("/api/projecao"));
  } catch (e) {
    mostrarErro("projecao-erro", "Não consegui carregar a projeção.");
  }
}

function ajustarCamposDoTipo() {
  const mensal = $("gasto-tipo").value === "mensal";
  $("gasto-data").hidden = mensal;
  $("gasto-dia").hidden = !mensal;
}
$("gasto-tipo").addEventListener("change", ajustarCamposDoTipo);
ajustarCamposDoTipo();

$("gasto-form").addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const centavos = reaisParaCentavos($("gasto-valor").value);
  if (centavos === null || centavos < 1) {
    mostrarErro("gasto-erro", "Digite o valor em reais, por exemplo 350,00.");
    return;
  }
  const mensal = $("gasto-tipo").value === "mensal";
  const corpo = { descricao: $("gasto-descricao").value, valor_centavos: centavos, tipo: $("gasto-tipo").value };
  if (mensal) corpo.dia_do_mes = Number($("gasto-dia").value);
  else corpo.data = $("gasto-data").value || null;
  if (await enviarProjecao("/api/projecao/gasto", corpo, "gasto-erro")) {
    $("gasto-form").reset();
    ajustarCamposDoTipo();
  }
});

document.addEventListener("aba:mostrada", (e) => {
  if (e.detail === "projecao") carregarProjecao();
});
