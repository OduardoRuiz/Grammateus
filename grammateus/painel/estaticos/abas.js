"use strict";

// Abas por módulo: Finanças, Chat, Projeção, Contas, Tarefas, Contratos e Ajustes. Cada aba mostra a sua seção
// (data-secao) e esconde as outras; o seletor de mês só aparece em Finanças. A aba fica no
// endereço (#tarefas), então recarregar a página volta para ela. Quem quiser reagir à troca
// escuta o evento "aba:mostrada" (detail = nome da aba).

const ABAS = ["financas", "chat", "projecao", "contas", "tarefas", "contratos", "ajustes"];

function mostrarAba(nome) {
  if (!ABAS.includes(nome)) nome = "financas";
  document.querySelectorAll("[data-secao]").forEach((s) => {
    s.hidden = s.dataset.secao !== nome;
  });
  $("navegacao-mes").hidden = nome !== "financas";
  document.querySelectorAll("[data-aba]").forEach((b) => {
    const ativa = b.dataset.aba === nome;
    b.classList.toggle("ativa", ativa);
    b.setAttribute("aria-pressed", String(ativa));
  });
  document.dispatchEvent(new CustomEvent("aba:mostrada", { detail: nome }));
}

function abaDoEndereco() {
  return window.location.hash.replace("#", "");
}

document.querySelectorAll("[data-aba]").forEach((b) => {
  b.addEventListener("click", () => {
    window.history.replaceState(null, "", b.dataset.aba === "financas" ? "#" : `#${b.dataset.aba}`);
    mostrarAba(b.dataset.aba);
  });
});
mostrarAba(abaDoEndereco());
