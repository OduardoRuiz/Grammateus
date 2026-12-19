"use strict";

// Boletos, assinaturas e parcelas do cartão (aba Projeção). Grava com confirmado: true.
// Usa: $, buscar, mostrarErro, MOEDA, reaisParaCentavos, carregarProjecao (outros arquivos).

const dataDoBoleto = (iso) => iso.split("-").reverse().join("/");
const reaisDoMentor = (centavos) => MOEDA.format(centavos / 100);

async function gravarBoleto(caminho, corpo) {
  mostrarErro("boleto-erro", "");
  try {
    const r = await fetch(caminho, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...corpo, confirmado: true }),
    });
    if (r.status === 401) window.location.replace("/entrar");
    const dados = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(dados.erro || "Não consegui gravar. Confira os campos.");
    mostrarMentor(dados);
    if (typeof carregarProjecao === "function") carregarProjecao(); // o boleto muda a projeção
    return true;
  } catch (e) {
    mostrarErro("boleto-erro", e.message);
    return false;
  }
}

function itemMentor(texto, valor, ...botoes) {
  const li = document.createElement("li");
  const a = document.createElement("span");
  a.textContent = texto;
  const b = document.createElement("span");
  b.className = "valor";
  b.textContent = valor;
  li.append(a, b, ...botoes);
  return li;
}

function miniBotao(rotulo, aoClicar) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "mini";
  b.textContent = rotulo;
  b.addEventListener("click", aoClicar);
  return b;
}

function mentorVazio(texto) {
  const li = document.createElement("li");
  li.textContent = texto;
  return li;
}

function mostrarMentor(d) {
  $("boleto-lista").replaceChildren(
    ...(d.boletos.length
      ? d.boletos.map((b) =>
          itemMentor(
            `${dataDoBoleto(b.vencimento)} · ${b.descricao}${b.atrasado ? " (ATRASADO)" : ""}`,
            reaisDoMentor(b.valor_centavos),
            miniBotao("Paguei", () => gravarBoleto("/api/boletos/pagar", { id: b.id })),
            miniBotao("Apagar", () => {
              if (window.confirm(`Apagar o boleto "${b.descricao}"?`)) gravarBoleto("/api/boletos/apagar", { id: b.id });
            }),
          ),
        )
      : [mentorVazio("Nenhum boleto a pagar.")]),
  );
  $("boleto-pagos").hidden = !d.boletos_pagos.length;
  $("boleto-pagos-lista").replaceChildren(
    ...d.boletos_pagos.map((b) =>
      itemMentor(
        `${b.descricao} (pago em ${dataDoBoleto(b.pago_em)})`,
        reaisDoMentor(b.valor_centavos),
        miniBotao("Desfazer", () => gravarBoleto("/api/boletos/desfazer", { id: b.id })),
      ),
    ),
  );
  $("assinatura-lista").replaceChildren(
    ...(d.assinaturas.length
      ? d.assinaturas.map((a) => itemMentor(a.nome, `${reaisDoMentor(a.valor_mensal_centavos)}/mês (${reaisDoMentor(a.por_ano_centavos)}/ano)`))
      : [mentorVazio("Nenhuma assinatura detectada (precisa de pelo menos 3 meses de extrato).")]),
  );
  $("parcela-lista").replaceChildren(
    ...(d.parcelamentos.length
      ? d.parcelamentos.map((p) => itemMentor(`${p.loja}: faltam ${p.restantes} de ${p.total}`, `${reaisDoMentor(p.valor_centavos)} por parcela`))
      : [mentorVazio("Nenhuma compra parcelada em andamento.")]),
  );
}

async function carregarMentor() {
  try {
    mostrarMentor(await buscar("/api/mentor"));
  } catch (e) {
    mostrarErro("boleto-erro", "Não consegui carregar boletos, assinaturas e parcelas.");
  }
}

$("boleto-form").addEventListener("submit", async (evento) => {
  evento.preventDefault();
  const centavos = reaisParaCentavos($("boleto-valor").value);
  if (centavos === null || centavos < 1) {
    mostrarErro("boleto-erro", "Digite o valor em reais, por exemplo 350,00.");
    return;
  }
  const corpo = { descricao: $("boleto-descricao").value, valor_centavos: centavos, vencimento: $("boleto-vencimento").value };
  if (await gravarBoleto("/api/boletos/novo", corpo)) $("boleto-form").reset();
});

document.addEventListener("aba:mostrada", (e) => {
  if (e.detail === "projecao") carregarMentor();
});
