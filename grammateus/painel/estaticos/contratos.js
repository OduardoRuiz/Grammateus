"use strict";

// Aba Contratos: lista as fichas para o dono conferir e deixa aprovar a revisão (grava: pede confirmação).
// Tudo montado com textContent.

const MULTAS = {
  nenhuma: "Sem multa",
  valor_fixo: "Valor fixo",
  percentual_do_restante: "Percentual das mensalidades restantes",
};

function dinheiro(centavos) {
  return centavos === null || centavos === undefined ? "—" : MOEDA.format(centavos / 100);
}

function campoDaFicha(rotulo, valor) {
  const li = el("li", "previa-item");
  li.append(el("span", "previa-rotulo", rotulo), el("strong", null, valor));
  return li;
}

function camposDaFicha(f) {
  const campos = [
    campoDaFicha("Início", f.inicio.split("-").reverse().join("/")),
    campoDaFicha("Vigência", f.vigencia_meses ? `${f.vigencia_meses} meses` : "Indeterminada"),
    campoDaFicha("Mensalidade", dinheiro(f.mensalidade_centavos)),
    campoDaFicha("Multa", MULTAS[f.multa_tipo] || f.multa_tipo),
  ];
  if (f.multa_tipo === "valor_fixo") campos.push(campoDaFicha("Valor da multa", dinheiro(f.multa_valor_centavos)));
  if (f.multa_tipo === "percentual_do_restante") campos.push(campoDaFicha("Percentual da multa", `${f.multa_percentual}%`));
  campos.push(campoDaFicha("Aviso prévio", `${f.aviso_previo_dias} dias`));
  f.carencias.forEach((c) => campos.push(campoDaFicha(`Carência: ${c.procedimento}`, `${c.dias} dias`)));
  return campos;
}

async function aprovarFicha(apelido) {
  mostrarErro("contratos-erro", "");
  if (!window.confirm(`Aprovar a ficha de "${apelido}"? Confirme que conferiu cada campo contra o contrato.`)) return;
  try {
    const r = await fetch("/api/contratos/aprovar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ apelido, confirmado: true }),
    });
    if (r.status === 401) window.location.replace("/entrar");
    const dados = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(dados.erro || "Não consegui aprovar.");
    await carregarContratos();
  } catch (e) {
    mostrarErro("contratos-erro", e.message);
  }
}

function cartaoDoContrato(c) {
  const li = el("li", "contrato");
  const topo = el("div", "contrato-topo");
  topo.append(el("strong", null, `${c.apelido} (${c.tipo})`));
  topo.append(el("span", `selo ${c.revisada ? "selo-ok" : "selo-pendente"}`, c.revisada ? "Ficha aprovada" : "Aguardando revisão"));
  const lista = el("ul", "previa-lista");
  lista.append(...camposDaFicha(c.ficha));
  li.append(topo, lista, el("p", "dica", `Importado em ${c.importado_em.split("-").reverse().join("/")} · ${c.trechos} trechos para busca`));
  if (!c.revisada) {
    const b = el("button", "primario", "Aprovar ficha");
    b.type = "button";
    b.addEventListener("click", () => aprovarFicha(c.apelido));
    li.append(b);
  }
  return li;
}

async function carregarContratos() {
  mostrarErro("contratos-erro", "");
  try {
    const dados = await buscar("/api/contratos");
    $("contratos-lista").replaceChildren(...dados.contratos.map(cartaoDoContrato));
    $("contratos-vazio").hidden = dados.contratos.length > 0;
  } catch (e) {
    mostrarErro("contratos-erro", "Não consegui carregar os contratos.");
  }
}

document.addEventListener("aba:mostrada", (e) => {
  if (e.detail === "contratos") carregarContratos();
});
