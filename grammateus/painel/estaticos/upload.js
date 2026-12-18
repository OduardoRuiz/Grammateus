"use strict";

// Importar arquivo (aba Ajustes), em duas fases: prévia e, só depois do clique, gravar.
// O arquivo vai como corpo binário (application/octet-stream); o nome nem é enviado. Tudo na
// tela é montado com textContent. Apelido e tipo do contrato vão em cabeçalhos (URL-codificados).

const upload = { token: null, ocupado: false };
const EXTENSOES_DE_CONTRATO = [".pdf", ".md", ".txt"];

function erroDoUpload(texto) {
  mostrarErro("upload-erro", texto);
}

function dataBr(iso) {
  return iso ? iso.split("-").reverse().join("/") : "";
}

function linhaDaPrevia(rotulo, valor) {
  const li = el("li", "previa-item");
  li.append(el("span", "previa-rotulo", rotulo), el("strong", null, valor));
  return li;
}

function linhasDoExtrato(r) {
  const periodo = r.inicio ? (r.inicio === r.fim ? dataBr(r.inicio) : `${dataBr(r.inicio)} a ${dataBr(r.fim)}`) : "—";
  return [
    linhaDaPrevia(r.tipo_conta === "cartao" ? "Cartão" : "Conta", r.conta),
    linhaDaPrevia("Período", periodo),
    linhaDaPrevia("Lançamentos lidos", String(r.lidas)),
    linhaDaPrevia("Novos (serão gravados)", String(r.novas)),
    linhaDaPrevia("Já existem (não duplicam)", String(r.duplicadas)),
    linhaDaPrevia("Total de saídas", MOEDA.format(r.total_saidas_centavos / 100)),
    linhaDaPrevia("Total de entradas", MOEDA.format(r.total_entradas_centavos / 100)),
  ];
}

function linhasDoContrato(r) {
  const linhas = [
    linhaDaPrevia("Contrato", `${r.apelido} (${r.tipo_contrato})`),
    linhaDaPrevia("Páginas", r.paginas === null ? "—" : String(r.paginas)),
    linhaDaPrevia("Trechos", String(r.trechos)),
  ];
  const aviso = el(
    "li",
    "previa-aviso",
    `Ao confirmar, o texto ANONIMIZADO vai para a IA (Mistral) para montar a ficha${r.embeddings ? " e a busca" : ""}. ` +
      "A ficha nasce aguardando a sua revisão (aba Contratos).",
  );
  return [...linhas, aviso];
}

function mostrarPrevia(dados) {
  upload.token = dados.token;
  const r = dados.resumo;
  $("upload-previa-lista").replaceChildren(...(r.tipo === "contrato" ? linhasDoContrato(r) : linhasDoExtrato(r)));
  $("upload-previa").hidden = false;
}

function limparUpload() {
  upload.token = null;
  $("upload-previa").hidden = true;
  $("upload-previa-lista").replaceChildren();
  $("upload-form").reset();
  $("upload-contrato").hidden = true;
}

function ocuparUpload(sim) {
  upload.ocupado = sim;
  ["upload-enviar", "upload-confirmar", "upload-cancelar"].forEach((id) => {
    $(id).disabled = sim;
  });
}

async function postar(caminho, opcoes) {
  const r = await fetch(caminho, { method: "POST", ...opcoes });
  if (r.status === 401) window.location.replace("/entrar");
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(dados.erro || (r.status === 422 ? "Confira os campos." : "Não consegui concluir."));
  return dados;
}

async function pedirPrevia(evento) {
  evento.preventDefault();
  if (upload.ocupado) return;
  const arquivo = $("upload-arquivo").files[0];
  if (!arquivo) return;
  erroDoUpload("");
  $("upload-resultado").hidden = true;
  const cabecalhos = { "Content-Type": "application/octet-stream" };
  if (!$("upload-contrato").hidden) {
    cabecalhos["X-Grammateus-Apelido"] = encodeURIComponent($("upload-apelido").value.trim());
    cabecalhos["X-Grammateus-Tipo"] = encodeURIComponent($("upload-tipo").value.trim());
  }
  ocuparUpload(true);
  try {
    mostrarPrevia(await postar("/api/upload/previa", { headers: cabecalhos, body: arquivo }));
  } catch (e) {
    $("upload-previa").hidden = true;
    erroDoUpload(e.message);
  } finally {
    ocuparUpload(false);
  }
}

function resultadoFinal(r) {
  if (r.tipo === "contrato") {
    return `Contrato "${r.apelido}" gravado (${r.trechos} trechos). A ficha está aguardando a sua revisão. Depois de conferir, apague o original dos Downloads.`;
  }
  return `Importado em ${r.conta}: ${r.novas} novos, ${r.duplicadas} já existiam. Confira no painel e apague o original dos Downloads (o sistema não apaga).`;
}

async function confirmarEnvio() {
  if (upload.ocupado || !upload.token) return;
  ocuparUpload(true);
  erroDoUpload("");
  try {
    const dados = await postar("/api/upload/confirmar", {
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: upload.token, confirmado: true }),
    });
    limparUpload();
    const caixa = $("upload-resultado");
    caixa.textContent = resultadoFinal(dados);
    caixa.hidden = false;
  } catch (e) {
    limparUpload(); // o token é de uso único: depois de uma falha, é preciso enviar de novo
    erroDoUpload(`${e.message} Envie o arquivo de novo.`);
  } finally {
    ocuparUpload(false);
  }
}

async function cancelarEnvio() {
  if (upload.ocupado) return;
  const token = upload.token;
  limparUpload();
  if (!token) return;
  try {
    await postar("/api/upload/cancelar", {
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token, confirmado: true }),
    });
  } catch {
    /* o pedido vence sozinho em 10 minutos */
  }
}

$("upload-form").addEventListener("submit", pedirPrevia);
$("upload-confirmar").addEventListener("click", confirmarEnvio);
$("upload-cancelar").addEventListener("click", cancelarEnvio);
$("upload-arquivo").addEventListener("change", () => {
  const nome = ($("upload-arquivo").files[0]?.name || "").toLowerCase();
  $("upload-contrato").hidden = !EXTENSOES_DE_CONTRATO.some((e) => nome.endsWith(e));
  $("upload-previa").hidden = true;
  erroDoUpload("");
});
