"use strict";

// Página de entrada. Mensagens sempre com textContent (nunca HTML). A senha e o código só
// vão no corpo do POST; nada fica guardado no navegador além do cookie de sessão (HttpOnly).

const porId = (id) => document.getElementById(id);

function mostrar(id, texto) {
  const e = porId(id);
  e.textContent = texto;
  e.hidden = !texto;
}

async function iniciar() {
  try {
    const estado = await (await fetch("/api/acesso/estado")).json();
    if (estado.autenticado && estado.exigido) {
      window.location.replace("/");
      return;
    }
    if (!estado.configurado) {
      mostrar(
        "entrada-aviso",
        "O acesso ainda não foi configurado. No computador, rode: python -m scripts.configurar_acesso",
      );
      porId("entrada-enviar").disabled = true;
    }
  } catch {
    mostrar("entrada-aviso", "Não consegui falar com o servidor.");
  }
}

async function enviar(evento) {
  evento.preventDefault();
  mostrar("entrada-erro", "");
  porId("entrada-enviar").disabled = true;
  try {
    const r = await fetch("/api/acesso/entrar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ senha: porId("entrada-senha").value, codigo: porId("entrada-codigo").value.trim() }),
    });
    const dados = await r.json().catch(() => ({}));
    porId("entrada-senha").value = "";
    porId("entrada-codigo").value = "";
    if (r.ok) {
      window.location.replace("/");
      return;
    }
    mostrar("entrada-erro", r.status === 422 ? "O código tem 6 números." : dados.erro || "Não consegui entrar.");
  } catch {
    mostrar("entrada-erro", "Não consegui falar com o servidor.");
  }
  porId("entrada-enviar").disabled = false;
}

porId("entrada-form").addEventListener("submit", enviar);
iniciar();
