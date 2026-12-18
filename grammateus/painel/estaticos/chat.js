"use strict";

// Aba de chat. Tudo é montado com textContent (nunca HTML). O navegador guarda só o TEXTO
// da conversa; o servidor corta o histórico e nunca recebe resultados de ferramentas.
// Quando a IA quer gravar algo, aparece um pedido: só executa depois do clique em Confirmar.

const conversa = { turnos: [], ocupado: false, disponivel: false };
const MAX_TURNOS_ENVIADOS = 10;

function mensagem(papel, texto, extra) {
  const m = el("div", `msg ${papel}${extra ? " " + extra : ""}`, texto);
  $("chat-conversa").append(m);
  m.scrollIntoView({ block: "end" });
}

function ocupar(sim) {
  conversa.ocupado = sim;
  $("chat-enviar").disabled = sim || !conversa.disponivel;
  $("chat-pergunta").disabled = !conversa.disponivel;
}

async function enviarJson(caminho, corpo) {
  const r = await fetch(caminho, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(corpo),
  });
  const dados = await r.json().catch(() => ({}));
  if (r.status === 401) window.location.replace("/entrar");
  if (!r.ok) throw new Error(dados.erro || "Não consegui concluir. Tente de novo.");
  return dados;
}

function mostrarResposta(dados) {
  mensagem("assistente", dados.texto);
  conversa.turnos.push({ papel: "assistente", texto: dados.texto });
  mostrarPendente(dados.pendente);
}

function mostrarPendente(pendente) {
  const caixa = $("chat-pendente");
  caixa.replaceChildren();
  caixa.hidden = !pendente;
  if (!pendente) return;
  const confirmar = el("button", null, "Confirmar");
  const cancelar = el("button", null, "Cancelar");
  [confirmar, cancelar].forEach((b) => (b.type = "button"));
  confirmar.addEventListener("click", () => decidir("/api/chat/confirmar", pendente.token, true));
  cancelar.addEventListener("click", () => decidir("/api/chat/cancelar", pendente.token, false));
  juntar(caixa, el("div", null, `A IA quer executar: ${pendente.resumo}`), juntar(el("div", "botoes"), confirmar, cancelar));
}

async function decidir(caminho, token, gravou) {
  mostrarPendente(null);
  try {
    const dados = await enviarJson(caminho, { token });
    mostrarResposta(dados);
    if (gravou && estado.mes) await abrirMes(estado.mes);
  } catch (erro) {
    mensagem("assistente", erro.message, "erro");
  }
}

async function perguntar(evento) {
  evento.preventDefault();
  const campo = $("chat-pergunta");
  const pergunta = campo.value.trim();
  if (!pergunta || conversa.ocupado || !conversa.disponivel) return;
  campo.value = "";
  mostrarPendente(null);
  mensagem("usuario", pergunta);
  const historico = conversa.turnos.slice(-MAX_TURNOS_ENVIADOS);
  conversa.turnos.push({ papel: "usuario", texto: pergunta });
  ocupar(true);
  try {
    mostrarResposta(await enviarJson("/api/chat", { pergunta, historico }));
  } catch (erro) {
    mensagem("assistente", erro.message, "erro");
  } finally {
    ocupar(false);
    campo.focus();
  }
}

function mostrarAba(chat) {
  $("conteudo").hidden = chat;
  $("chat").hidden = !chat;
  $("navegacao-mes").hidden = chat;
  [["aba-painel", !chat], ["aba-chat", chat]].forEach(([id, ativa]) => {
    $(id).classList.toggle("ativa", ativa);
    $(id).setAttribute("aria-pressed", String(ativa));
  });
  if (chat) $("chat-pergunta").focus();
}

async function iniciarChat() {
  $("aba-painel").addEventListener("click", () => mostrarAba(false));
  $("aba-chat").addEventListener("click", () => mostrarAba(true));
  $("chat-form").addEventListener("submit", perguntar);
  try {
    conversa.disponivel = (await (await fetch("/api/chat/status")).json()).disponivel === true;
  } catch {
    conversa.disponivel = false;
  }
  if (!conversa.disponivel) {
    mensagem("assistente", "O chat está desligado: falta a chave da API (MISTRAL_CHAVE_API) no .env.", "erro");
  } else {
    mensagem("assistente", "Oi! Pergunte sobre seus gastos. Eu consulto os números e não invento valores.");
  }
  ocupar(false);
}

iniciarChat();
