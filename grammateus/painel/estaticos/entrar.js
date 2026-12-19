"use strict";

// Página de entrada. Mensagens sempre com textContent (nunca HTML). A senha e o código só
// vão no corpo do POST; nada fica guardado no navegador além do cookie de sessão (HttpOnly).

const porId = (id) => document.getElementById(id);

function mostrar(id, texto) {
  const e = porId(id);
  e.textContent = texto;
  e.hidden = !texto;
}

const emTexto = (b) =>
  btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const emBytes = (t) => {
  const base = t.replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(base + "=".repeat((4 - (base.length % 4)) % 4)), (c) => c.charCodeAt(0));
};

async function entrarComFaceId() {
  mostrar("entrada-erro", "");
  try {
    const d = await (
      await fetch("/api/acesso/passkey/desafio-login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      })
    ).json();
    const c = await navigator.credentials.get({
      publicKey: { challenge: emBytes(d.desafio), rpId: d.rp_id, userVerification: "required", timeout: 120000 },
    });
    const r = await fetch("/api/acesso/passkey/entrar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id: c.id,
        dados_do_autenticador: emTexto(c.response.authenticatorData),
        dados_do_cliente: emTexto(c.response.clientDataJSON),
        assinatura: emTexto(c.response.signature),
      }),
    });
    if (r.ok) {
      window.location.replace("/");
      return;
    }
    const dados = await r.json().catch(() => ({}));
    mostrar("entrada-erro", dados.erro || "Não consegui entrar com o Face ID.");
  } catch (e) {
    mostrar("entrada-erro", e.name === "NotAllowedError" ? "O Face ID foi cancelado." : "Não consegui entrar com o Face ID.");
  }
}

async function iniciar() {
  try {
    const estado = await (await fetch("/api/acesso/estado")).json();
    if (estado.autenticado && estado.exigido) {
      window.location.replace("/");
      return;
    }
    if (estado.passkey && window.PublicKeyCredential && window.isSecureContext) {
      porId("entrada-passkey").hidden = false;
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
porId("entrada-passkey").addEventListener("click", entrarComFaceId);
iniciar();
