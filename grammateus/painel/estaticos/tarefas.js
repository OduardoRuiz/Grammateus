"use strict";

// Aba Tarefas e lembretes. Tudo é montado com textContent (nunca HTML). Todo pedido que grava vai
// em JSON com `confirmado: true`, só depois de um clique do dono (e de um "tem certeza?" ao excluir
// ou cancelar). A lista vem sempre do servidor: depois de cada ação, recarrega.

function dataCurta(iso) {
  const [, m, d] = iso.split("-");
  return `${d}/${m}`;
}

function somarDias(iso, dias) {
  const [a, m, d] = iso.split("-").map(Number);
  const data = new Date(Date.UTC(a, m - 1, d + dias));
  return data.toISOString().slice(0, 10);
}

function rotuloDoDia(iso, hoje) {
  if (iso === hoje) return "hoje";
  if (iso === somarDias(hoje, 1)) return "amanhã";
  if (iso === somarDias(hoje, -1)) return "ontem";
  return dataCurta(iso);
}

function vencimento(t, hoje) {
  if (!t.vence_dia) return "";
  return t.vence_hora ? `${rotuloDoDia(t.vence_dia, hoje)} ${t.vence_hora}` : rotuloDoDia(t.vence_dia, hoje);
}

function mostrarErro(id, texto) {
  const e = $(id);
  e.textContent = texto || "";
  e.hidden = !texto;
}

async function gravar(caminho, corpo, idErro) {
  mostrarErro(idErro, "");
  try {
    const r = await fetch(caminho, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...corpo, confirmado: true }),
    });
    if (r.status === 401) window.location.replace("/entrar");
    const dados = await r.json().catch(() => ({}));
    if (!r.ok) {
      mostrarErro(idErro, r.status === 422 && dados.campos ? "Confira os campos." : dados.erro || "Não consegui concluir.");
      return false;
    }
    await carregarTarefas();
    return true;
  } catch {
    mostrarErro(idErro, "Não consegui falar com o servidor.");
    return false;
  }
}

function botao(texto, classe, aoClicar) {
  const b = el("button", `mini ${classe || ""}`.trim(), texto);
  b.type = "button";
  b.addEventListener("click", aoClicar);
  return b;
}

function itemDeTarefa(t, hoje, ehSub, concluida) {
  const li = el("li", `tarefa${t.atrasada ? " atrasada" : ""}${concluida ? " concluida" : ""}`);
  const marca = document.createElement("input");
  marca.type = "checkbox";
  marca.checked = concluida;
  marca.setAttribute("aria-label", `${concluida ? "Reabrir" : "Concluir"}: ${t.texto}`);
  marca.addEventListener("change", () =>
    gravar(concluida ? "/api/tarefas/reabrir" : "/api/tarefas/concluir", { id: t.id }, "tarefa-erro"),
  );
  const linha = el("div", "linha-tarefa");
  linha.append(marca, el("span", "texto-tarefa", t.texto));
  const quando = vencimento(t, hoje);
  if (quando) linha.append(el("span", `selo${t.atrasada ? " selo-atraso" : ""}`, t.atrasada ? `atrasada · ${quando}` : quando));
  if (t.com_lembrete && !concluida) linha.append(el("span", "selo selo-aviso", "avisa no Telegram"));
  if (concluida && t.concluida_em) linha.append(el("span", "selo", `feita ${t.concluida_em.slice(8, 10)}/${t.concluida_em.slice(5, 7)}`));
  const acoes = el("span", "acoes-tarefa");
  if (!ehSub && !concluida) acoes.append(botao("+ subtarefa", "", () => abrirSub(li, t.id)));
  acoes.append(
    botao("Excluir", "perigo", () => {
      const aviso = ehSub ? `Excluir "${t.texto}"?` : `Excluir "${t.texto}" e as suas subtarefas?`;
      if (window.confirm(aviso)) gravar("/api/tarefas/excluir", { id: t.id }, "tarefa-erro");
    }),
  );
  linha.append(acoes);
  li.append(linha);
  if (t.subtarefas.length) {
    const ul = el("ul", "tarefas subs");
    t.subtarefas.forEach((s) => ul.append(itemDeTarefa(s, hoje, true, s.concluida_em !== null)));
    li.append(ul);
  }
  return li;
}

function abrirSub(li, paiId) {
  if (li.querySelector(".form-sub")) return;
  const form = el("form", "form-sub");
  const campo = document.createElement("input");
  campo.type = "text";
  campo.maxLength = 80;
  campo.required = true;
  campo.placeholder = "Subtarefa…";
  campo.setAttribute("aria-label", "Texto da subtarefa");
  const ok = el("button", "mini", "Adicionar");
  ok.type = "submit";
  form.append(campo, ok);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    await gravar("/api/tarefas", { texto: campo.value, pai_id: paiId }, "tarefa-erro");
  });
  li.append(form);
  campo.focus();
}

function itemDeLembrete(x, hoje) {
  const li = el("li", "tarefa");
  const linha = el("div", "linha-tarefa");
  const [dia, hora] = x.proximo_em.split("T");
  linha.append(el("span", "texto-tarefa", x.texto), el("span", "selo", `${rotuloDoDia(dia, hoje)} ${hora}`));
  if (x.repete_diario) linha.append(el("span", "selo selo-aviso", "todo dia"));
  if (x.exige_confirmacao) linha.append(el("span", "selo selo-aviso", "cobra o feito"));
  const acoes = el("span", "acoes-tarefa");
  acoes.append(
    botao("Editar", "", () => editarLembrete(x)),
    botao("Cancelar", "perigo", () => {
      if (window.confirm(`Cancelar o lembrete "${x.texto}"?`)) gravar("/api/lembretes/cancelar", { id: x.id }, "lembrete-erro");
    }),
  );
  linha.append(acoes);
  li.append(linha);
  return li;
}

function vazio(texto) {
  return el("li", "vazio", texto);
}

function desenharTarefas(d) {
  const hoje = d.agora.slice(0, 10);
  $("tarefa-lista").replaceChildren(...(d.abertas.length ? d.abertas.map((t) => itemDeTarefa(t, hoje, false, false)) : [vazio("Nenhuma tarefa aberta.")]));
  $("tarefa-historico").hidden = d.historico.length === 0;
  $("tarefa-historico-lista").replaceChildren(...d.historico.map((t) => itemDeTarefa(t, hoje, false, true)));
  $("lembrete-lista").replaceChildren(...(d.lembretes.length ? d.lembretes.map((x) => itemDeLembrete(x, hoje)) : [vazio("Nenhum lembrete agendado.")]));
}

async function carregarTarefas() {
  try {
    const r = await fetch("/api/tarefas", { headers: { Accept: "application/json" } });
    if (r.status === 401) window.location.replace("/entrar");
    if (!r.ok) throw new Error(String(r.status));
    desenharTarefas(await r.json());
  } catch {
    mostrarErro("tarefa-erro", "Não consegui carregar as tarefas.");
  }
}

async function enviarTarefa(e) {
  e.preventDefault();
  const corpo = { texto: $("tarefa-texto").value };
  if ($("tarefa-dia").value) corpo.vence_dia = $("tarefa-dia").value;
  if ($("tarefa-hora").value) corpo.vence_hora = $("tarefa-hora").value;
  if (await gravar("/api/tarefas", corpo, "tarefa-erro")) {
    $("tarefa-form").reset();
    $("tarefa-hora").disabled = true;
  }
}

// Edição: o formulário de novo lembrete é reaproveitado (o botão vira "Salvar" e aparece "Cancelar edição").
let lembreteEmEdicao = null;

function editarLembrete(x) {
  lembreteEmEdicao = x.id;
  const [dia, hora] = x.base_em.split("T");
  $("lembrete-texto").value = x.texto;
  $("lembrete-dia").value = dia;
  $("lembrete-hora").value = hora;
  $("lembrete-diario").checked = x.repete_diario;
  $("lembrete-feito").checked = x.exige_confirmacao;
  $("lembrete-salvar").textContent = "Salvar alterações";
  $("lembrete-cancelar-edicao").hidden = false;
  $("lembrete-texto").focus();
}

function sairDaEdicao() {
  lembreteEmEdicao = null;
  $("lembrete-form").reset();
  $("lembrete-salvar").textContent = "Agendar";
  $("lembrete-cancelar-edicao").hidden = true;
}

async function enviarLembrete(e) {
  e.preventDefault();
  const corpo = {
    texto: $("lembrete-texto").value,
    data: $("lembrete-dia").value,
    hora: $("lembrete-hora").value,
    repete_diario: $("lembrete-diario").checked,
    exige_confirmacao: $("lembrete-feito").checked,
  };
  if (lembreteEmEdicao !== null) corpo.id = lembreteEmEdicao;
  const caminho = lembreteEmEdicao !== null ? "/api/lembretes/editar" : "/api/lembretes";
  if (await gravar(caminho, corpo, "lembrete-erro")) sairDaEdicao();
}

$("tarefa-form").addEventListener("submit", enviarTarefa);
$("lembrete-form").addEventListener("submit", enviarLembrete);
$("lembrete-cancelar-edicao").addEventListener("click", sairDaEdicao);
$("tarefa-dia").addEventListener("change", () => {
  $("tarefa-hora").disabled = !$("tarefa-dia").value;
  if (!$("tarefa-dia").value) $("tarefa-hora").value = "";
});
document.addEventListener("aba:mostrada", (e) => {
  if (e.detail === "tarefas") carregarTarefas();
});
