"use strict";

// Tudo fica dentro de uma função para não colidir com os nomes globais dos outros scripts (brl, botaoMini...).
(() => {

// Aba Contas: saldo, conciliação com o banco, lançamentos manuais, extrato com saldo e próximo salário.
// Tudo que grava manda confirmado: true. Textos entram com textContent. Usa: $, buscar, mostrarErro, MOEDA.

const contasEstado = { dados: null, previa: null };
const brData = (iso) => iso.split("-").reverse().join("/");
const brl = (centavos) => MOEDA.format(centavos / 100);

// "1.234,56" ou "-50" em centavos inteiros (o saldo pode ser negativo). null se não entender.
function saldoParaCentavos(texto) {
  const limpo = texto.trim().replace(/^R\$\s*/i, "").replace(/\./g, "").replace(",", ".");
  if (!/^-?\d+(\.\d{1,2})?$/.test(limpo)) return null;
  return Math.round(parseFloat(limpo) * 100);
}

async function contasPost(caminho, corpo, idErro, gravando = true) {
  mostrarErro(idErro, "");
  try {
    const r = await fetch(caminho, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(gravando ? { ...corpo, confirmado: true } : corpo),
    });
    if (r.status === 401) window.location.replace("/entrar");
    const dados = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(dados.erro || "Não consegui concluir. Confira os campos.");
    return dados;
  } catch (e) {
    mostrarErro(idErro, e.message);
    return null;
  }
}

function contaEscolhida() {
  return contasEstado.dados.contas.find((c) => c.conta === $("contas-conta").value) || contasEstado.dados.contas[0];
}

function item(texto, valor, classe) {
  const li = document.createElement("li");
  const a = document.createElement("span");
  a.textContent = texto;
  li.append(a);
  if (valor !== undefined) {
    const b = document.createElement("span");
    b.className = "valor";
    b.textContent = valor;
    li.append(b);
  }
  if (classe) li.className = classe;
  return li;
}

function botaoMini(rotulo, aoClicar) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "mini";
  b.textContent = rotulo;
  b.addEventListener("click", aoClicar);
  return b;
}

function mostrarConta() {
  const c = contaEscolhida();
  const temAbertura = c.abertura_data !== null;
  $("contas-operacoes").hidden = !temAbertura;
  $("contas-saldo").textContent = temAbertura ? `Saldo: ${brl(c.saldo_centavos)}` : "Sem saldo de abertura ainda.";
  $("contas-resumo").textContent = temAbertura
    ? `Abertura: ${brl(c.abertura_centavos)} em ${brData(c.abertura_data)}. ` +
      (c.ultima_data
        ? `Última conciliação: ${brData(c.ultima_data)} (banco ${brl(c.ultima_banco_centavos)}, ajuste ${brl(c.ultima_diferenca_centavos)}).`
        : "Nunca conciliada.")
    : "Informe o saldo de abertura para começar.";
  const alertas = [];
  if (c.divergencia_centavos !== 0)
    alertas.push(`O passado conciliado mudou ${brl(c.divergencia_centavos)} desde a última conciliação (talvez um extrato importado depois). Concilie de novo.`);
  if (c.ajustes_repetidos) alertas.push("Os últimos ajustes tiveram diferença várias vezes: confira se falta importar algum extrato.");
  if (temAbertura && c.dias_sem_conciliar !== null && c.dias_sem_conciliar > c.dias_para_avisar)
    alertas.push(`Faz ${c.dias_sem_conciliar} dias que você não concilia esta conta.`);
  const lista = alertas.map((t) => item(t, undefined, "alerta"));
  if (c.sugestao_data !== null) {
    const li = item(`O extrato importado trouxe o saldo do banco: ${brl(c.sugestao_centavos)} em ${brData(c.sugestao_data)}.`);
    li.append(
      botaoMini("Conferir este saldo", () => {
        $("conciliar-data").value = c.sugestao_data;
        $("conciliar-valor").value = (c.sugestao_centavos / 100).toFixed(2).replace(".", ",");
        $("conciliar-form").requestSubmit();
      }),
    );
    lista.push(li);
  }
  $("contas-alertas").replaceChildren(...lista);
  $("conciliar-desfazer").disabled = !c.ultima_data;
  $("conciliar-historico").replaceChildren(
    ...c.historico.map((h) =>
      item(
        `${brData(h.data)} · banco ${brl(h.saldo_banco_centavos)} · ajuste ${brl(h.diferenca_centavos)}${h.desfeita ? " (desfeita)" : ""}`,
      ),
    ),
  );
  esconderPrevia();
}

function mostrarSalario(s) {
  $("salario-data").value = s.data || "";
  $("salario-valor").value = s.valor_centavos ? (s.valor_centavos / 100).toFixed(2).replace(".", ",") : "";
  const itens = [];
  if (!s.disponivel) {
    itens.push(item(s.motivo));
  } else {
    itens.push(item(`Saldo hoje`, brl(s.saldo_centavos)));
    s.compromissos.forEach((c) => itens.push(item(`− ${c.nome}`, brl(c.valor_centavos))));
    itens.push(item(`Sobra até o salário (${s.dias} dias)`, brl(s.disponivel_centavos)));
    itens.push(item("Pode gastar por dia", brl(s.por_dia_centavos)));
  }
  $("salario-lista").replaceChildren(...itens);
}

function mostrar(dados) {
  contasEstado.dados = dados;
  const temContas = dados.contas.length > 0;
  $("contas-vazio").hidden = temContas;
  $("contas-corpo").hidden = !temContas;
  if (!temContas) return;
  const atual = $("contas-conta").value;
  $("contas-conta").replaceChildren(
    ...dados.contas.map((c) => {
      const o = document.createElement("option");
      o.value = o.textContent = c.conta;
      return o;
    }),
  );
  if (dados.contas.some((c) => c.conta === atual)) $("contas-conta").value = atual;
  mostrarConta();
  mostrarSalario(dados.salario);
  const hoje = dados.hoje;
  [$("abertura-data"), $("conciliar-data"), $("manual-data"), $("extrato-fim")].forEach((i) => {
    i.max = hoje;
    if (!i.value) i.value = hoje;
  });
  if (!$("extrato-inicio").value) {
    const d = new Date(hoje + "T00:00:00");
    d.setDate(d.getDate() - 30);
    $("extrato-inicio").value = d.toISOString().slice(0, 10);
  }
}

async function carregarContas() {
  try {
    mostrar(await buscar("/api/contas"));
  } catch (e) {
    mostrarErro("contas-erro", "Não consegui carregar as contas.");
  }
}

async function gravarContas(caminho, corpo, idErro = "contas-erro") {
  const dados = await contasPost(caminho, corpo, idErro);
  if (dados) {
    mostrar(dados);
    return true;
  }
  return false;
}

function esconderPrevia() {
  contasEstado.previa = null;
  $("conciliar-previa").hidden = true;
}

async function conferir(evento) {
  evento.preventDefault();
  const centavos = saldoParaCentavos($("conciliar-valor").value);
  if (centavos === null) return mostrarErro("contas-erro", "Saldo do banco inválido. Use algo como 1.234,56.");
  const corpo = { conta: contaEscolhida().conta, data: $("conciliar-data").value, saldo_banco_centavos: centavos };
  const p = await contasPost("/api/contas/conciliar/previa", corpo, "contas-erro", false);
  if (!p) return;
  contasEstado.previa = p;
  $("conciliar-previa-lista").replaceChildren(
    item(`Saldo calculado em ${brData(p.data)}`, brl(p.saldo_calculado_centavos)),
    item("Saldo do banco", brl(p.saldo_banco_centavos)),
    item(p.diferenca_centavos === 0 ? "Bateu: sem diferença" : "Diferença (vira ajuste)", brl(p.diferenca_centavos)),
    item(
      `Desde ${brData(p.desde)}: ${p.lancamentos_no_trecho} lançamentos, entraram ${brl(p.entradas_no_trecho_centavos)} e saíram ${brl(p.saidas_no_trecho_centavos)}`,
    ),
  );
  $("conciliar-aceitar").textContent =
    p.diferenca_centavos === 0 ? "Confirmar conciliação" : `Aceitar ajuste de ${brl(p.diferenca_centavos)}`;
  $("conciliar-previa").hidden = false;
}

async function aceitar() {
  const p = contasEstado.previa;
  if (!p) return;
  await gravarContas("/api/contas/conciliar", {
    conta: p.conta,
    data: p.data,
    saldo_banco_centavos: p.saldo_banco_centavos,
    saldo_calculado_centavos: p.saldo_calculado_centavos,
  });
  esconderPrevia();
}

async function ver(evento) {
  if (evento) evento.preventDefault();
  mostrarErro("contas-erro", "");
  try {
    const q = new URLSearchParams({
      conta: contaEscolhida().conta,
      inicio: $("extrato-inicio").value,
      fim: $("extrato-fim").value,
    });
    const r = await fetch(`/api/contas/extrato?${q}`);
    if (r.status === 401) window.location.replace("/entrar");
    const e = await r.json();
    if (!r.ok) throw new Error(e.erro || "Não consegui carregar o extrato.");
    $("extrato-fluxo").textContent =
      `Saldo inicial ${brl(e.saldo_inicial_centavos)} · entradas ${brl(e.entradas_centavos)} · saídas ${brl(e.saidas_centavos)}${e.ajustes_centavos ? ` · ajustes ${brl(e.ajustes_centavos)}` : ""} · saldo final ${brl(e.saldo_final_centavos)}` +
      (e.cortado ? " (mostrando só as últimas linhas)" : "");
    $("extrato-lista").replaceChildren(
      ...e.linhas.map((l) => {
        const li = item(`${brData(l.data)} · ${l.descricao}${l.origem === "extrato" ? "" : ` (${l.origem})`}`, `${brl(l.valor_centavos)} → ${brl(l.saldo_apos_centavos)}`);
        if (l.origem === "manual")
          li.append(
            botaoMini("Apagar", async () => {
              if (!window.confirm("Apagar este lançamento manual?")) return;
              if (await gravarContas("/api/contas/manual/apagar", { id: l.id_manual })) ver();
            }),
          );
        return li;
      }),
    );
  } catch (e) {
    mostrarErro("contas-erro", e.message);
  }
}

$("contas-conta").addEventListener("change", mostrarConta);
$("abertura-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const centavos = saldoParaCentavos($("abertura-valor").value);
  if (centavos === null) return mostrarErro("contas-erro", "Saldo inválido. Use algo como 1.234,56.");
  if (await gravarContas("/api/contas/abertura", { conta: contaEscolhida().conta, data: $("abertura-data").value, saldo_centavos: centavos }))
    $("abertura-valor").value = "";
});
$("conciliar-form").addEventListener("submit", conferir);
$("conciliar-aceitar").addEventListener("click", aceitar);
$("conciliar-cancelar").addEventListener("click", esconderPrevia);
$("conciliar-desfazer").addEventListener("click", async () => {
  if (window.confirm("Desfazer a conciliação mais recente? O ajuste dela será removido.")) {
    await gravarContas("/api/contas/conciliar/desfazer", { conta: contaEscolhida().conta });
  }
});
$("manual-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const centavos = saldoParaCentavos($("manual-valor").value);
  if (centavos === null || centavos <= 0) return mostrarErro("contas-erro", "Valor inválido. Use algo como 50,00.");
  const ok = await gravarContas("/api/contas/manual/novo", {
    conta: contaEscolhida().conta,
    data: $("manual-data").value,
    tipo: $("manual-tipo").value,
    valor_centavos: centavos,
    motivo: $("manual-motivo").value,
  });
  if (ok) {
    $("manual-valor").value = $("manual-motivo").value = "";
    ver();
  }
});
$("extrato-form").addEventListener("submit", ver);
$("salario-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const texto = $("salario-valor").value.trim();
  const valor = texto === "" ? null : saldoParaCentavos(texto);
  if (texto !== "" && (valor === null || valor <= 0)) return mostrarErro("salario-erro", "Valor inválido.");
  if (!$("salario-data").value) return mostrarErro("salario-erro", "Informe a data do próximo salário.");
  await gravarContas("/api/contas/salario", { data: $("salario-data").value, valor_centavos: valor }, "salario-erro");
});
$("salario-limpar").addEventListener("click", () => gravarContas("/api/contas/salario", { data: null, valor_centavos: null }, "salario-erro"));
document.addEventListener("aba:mostrada", (e) => {
  if (e.detail === "contas") carregarContas();
});
})();
