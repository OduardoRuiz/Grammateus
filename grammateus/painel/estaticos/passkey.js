"use strict";

// Face ID / passkey no painel (aba Ajustes): cadastrar este aparelho, listar e apagar.
// Usa: $, buscar, mostrarErro (outros arquivos). O navegador faz tudo com a API WebAuthn; o servidor confere.

const passkeyEmTexto = (buffer) =>
  btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const passkeyEmBytes = (texto) => {
  const base = texto.replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(base + "=".repeat((4 - (base.length % 4)) % 4)), (c) => c.charCodeAt(0));
};

async function passkeyPost(caminho, corpo) {
  const r = await fetch(caminho, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(corpo),
  });
  if (r.status === 401) window.location.replace("/entrar");
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(dados.erro || "Não consegui concluir.");
  return dados;
}

function mostrarPasskeys(d) {
  $("passkey-cartao").hidden = false;
  $("passkey-aviso").hidden = d.ligada;
  $("passkey-form").hidden = !d.ligada;
  const ul = $("passkey-lista");
  ul.replaceChildren(
    ...d.passkeys.map((p) => {
      const li = document.createElement("li");
      const nome = document.createElement("span");
      nome.textContent = `${p.apelido} (cadastrado em ${p.criada_em.replace("T", " ")})`;
      const apagar = document.createElement("button");
      apagar.type = "button";
      apagar.className = "mini";
      apagar.textContent = "Apagar";
      apagar.addEventListener("click", async () => {
        if (!window.confirm(`Apagar o acesso por Face ID de "${p.apelido}"?`)) return;
        try {
          await passkeyPost("/api/acesso/passkey/apagar", { id: p.id, confirmado: true });
          carregarPasskeys();
        } catch (e) {
          mostrarErro("passkey-erro", e.message);
        }
      });
      li.append(nome, apagar);
      return li;
    }),
  );
}

async function carregarPasskeys() {
  try {
    mostrarPasskeys(await buscar("/api/acesso/passkeys"));
  } catch (e) {
    mostrarErro("passkey-erro", "Não consegui carregar o Face ID.");
  }
}

async function cadastrarPasskey(evento) {
  evento.preventDefault();
  mostrarErro("passkey-erro", "");
  if (!window.PublicKeyCredential || !window.isSecureContext) {
    mostrarErro("passkey-erro", "Este navegador não permite passkey aqui (precisa do endereço HTTPS do painel).");
    return;
  }
  try {
    const o = await passkeyPost("/api/acesso/passkey/desafio-registro", {});
    const credencial = await navigator.credentials.create({
      publicKey: {
        challenge: passkeyEmBytes(o.desafio),
        rp: { id: o.rp_id, name: "Grammateus" },
        user: { id: passkeyEmBytes(o.usuario_id), name: "dono", displayName: "Dono" },
        pubKeyCredParams: [{ type: "public-key", alg: -7 }],
        excludeCredentials: o.ja_cadastradas.map((id) => ({ type: "public-key", id: passkeyEmBytes(id) })),
        authenticatorSelection: { residentKey: "required", userVerification: "required" },
        attestation: "none",
        timeout: 120000,
      },
    });
    await passkeyPost("/api/acesso/passkey/registrar", {
      apelido: $("passkey-apelido").value,
      dados_do_cliente: passkeyEmTexto(credencial.response.clientDataJSON),
      atestacao: passkeyEmTexto(credencial.response.attestationObject),
      confirmado: true,
    });
    $("passkey-form").reset();
    carregarPasskeys();
  } catch (e) {
    mostrarErro("passkey-erro", e.name === "NotAllowedError" ? "O cadastro foi cancelado no aparelho." : e.message);
  }
}

$("passkey-form").addEventListener("submit", cadastrarPasskey);
document.addEventListener("aba:mostrada", (e) => {
  if (e.detail === "ajustes") carregarPasskeys();
});
