"use strict";

// Tudo é montado com textContent, nunca com texto interpretado como HTML: nomes de lojas
// e pessoas vêm do extrato e não podem virar código na página. Os gráficos usam o ECharts
// (arquivo local em /estaticos/vendor, sem CDN).

const $ = (id) => document.getElementById(id);
const estado = { mes: null, meses: [], historico: [] };

const COR = {
  texto: "#f4f1ff",
  suave: "#a8a0d6",
  linha: "rgba(255,255,255,.08)",
  fundo: "#151039",
  roxo: "#8b5cf6",
  lilas: "#c4b5fd",
  coral: "#ff8a5b",
  laranja: "#ffb36b",
  dourado: "#ffd27a",
  rosa: "#ec4899",
  bom: "#5eead4",
  ruim: "#ff6b8b",
};
const PALETA = ["#ff8a5b", "#8b5cf6", "#ffd27a", "#ec4899", "#5eead4", "#c4b5fd", "#ffb36b", "#60a5fa", "#a3e635"];
const FONTE = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif";

function degrade(de, ate, vertical = true) {
  return new echarts.graphic.LinearGradient(0, 0, vertical ? 0 : 1, vertical ? 1 : 0, [
    { offset: 0, color: de },
    { offset: 1, color: ate },
  ]);
}

// ---------- utilidades ----------

function el(tag, classe, texto) {
  const e = document.createElement(tag);
  if (classe) e.className = classe;
  if (texto !== undefined && texto !== null) e.textContent = texto;
  return e;
}

function juntar(pai, ...filhos) {
  filhos.filter(Boolean).forEach((f) => pai.append(f));
  return pai;
}

function nomeDoMes(mes) {
  const [ano, m] = mes.split("-").map(Number);
  const texto = new Intl.DateTimeFormat("pt-BR", { month: "long", year: "numeric" }).format(new Date(ano, m - 1, 1));
  return texto.charAt(0).toUpperCase() + texto.slice(1); // "dezembro de 2026" -> "Dezembro de 2026"
}

function mesCurto(mes) {
  const [ano, m] = mes.split("-").map(Number);
  return new Intl.DateTimeFormat("pt-BR", { month: "short" }).format(new Date(ano, m - 1, 1)).replace(".", "");
}

function plural(n, singular, pluralTexto) {
  return `${n} ${n === 1 ? singular : pluralTexto}`;
}

function dia(iso) {
  const [, m, d] = iso.split("-");
  return `${d}/${m}`;
}

const MOEDA = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
const brl = (reais) => MOEDA.format(reais);
const emReais = (dinheiro) => dinheiro.centavos / 100;

function percentual(p) {
  if (p === null || p === undefined) return null;
  const sinal = p > 0 ? "+" : "";
  return `${sinal}${new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 0 }).format(p)}%`;
}

function diasDoMes(mes) {
  const [ano, m] = mes.split("-").map(Number);
  return new Date(ano, m, 0).getDate();
}

function numeroDoCartao(titulo, valor, detalhe, classe) {
  const c = el("section", "cartao");
  juntar(c, el("h2", null, titulo), el("div", `numero ${classe || ""}`.trim(), valor));
  if (detalhe) c.append(el("div", "detalhe", detalhe));
  return c;
}

// ---------- gráficos (ECharts) ----------

const pendentes = []; // gráficos descritos mas ainda não desenhados (precisam estar na página)
const vivos = []; // gráficos já desenhados (para destruir ao trocar de mês)

function agendarGrafico(pai, altura, opcoes, aoClicar) {
  const caixa = el("div", "grafico");
  caixa.style.height = `${altura}px`;
  pai.append(caixa);
  pendentes.push({ caixa, opcoes, aoClicar });
}

function montarGraficos() {
  pendentes.splice(0).forEach(({ caixa, opcoes, aoClicar }) => {
    const grafico = echarts.init(caixa, null, { renderer: "canvas" });
    const tooltipBase = {
      backgroundColor: "#1d1650",
      borderColor: "rgba(255,255,255,.14)",
      textStyle: { color: COR.texto, fontFamily: FONTE },
      valueFormatter: (v) => brl(v),
    };
    grafico.setOption({
      backgroundColor: "transparent",
      textStyle: { fontFamily: FONTE, color: COR.suave },
      aria: { enabled: true },
      animationDuration: 700,
      ...opcoes,
      tooltip: { ...tooltipBase, ...opcoes.tooltip }, // mescla: não perde as cores do tema
    });
    if (aoClicar) grafico.on("click", aoClicar);
    const observador = new ResizeObserver(() => grafico.resize());
    observador.observe(caixa);
    vivos.push({ grafico, observador });
  });
}

function destruirGraficos() {
  pendentes.length = 0;
  vivos.splice(0).forEach(({ grafico, observador }) => {
    observador.disconnect();
    grafico.dispose();
  });
}

const eixoY = (formato = (v) => brl(v)) => ({
  type: "value",
  axisLabel: { color: COR.suave, formatter: (v) => formato(v) },
  splitLine: { lineStyle: { color: COR.linha } },
});

const abreviar = (v) => (v >= 1000 ? `${Math.round(v / 100) / 10}k` : String(Math.round(v)));

function opcaoEvolucao(d) {
  const meses = estado.historico.map((m) => m.mes);
  const saiu = estado.historico.map((m, i) => ({
    value: emReais(m.saiu_total),
    itemStyle: {
      borderRadius: [8, 8, 2, 2],
      color: meses[i] === estado.mes ? degrade(COR.dourado, COR.coral) : degrade("#5b43c9", "#2a2063"),
    },
  }));
  const limite = d.limite_centavos ? d.limite_centavos / 100 : null;
  return {
    grid: { left: 8, right: 12, top: 28, bottom: 4, containLabel: true },
    legend: { top: 0, right: 0, textStyle: { color: COR.suave }, itemWidth: 14, itemHeight: 8 },
    tooltip: {
      trigger: "axis",
      formatter: (ps) =>
        [nomeDoMes(ps[0].axisValue), ...ps.filter((p) => p.seriesType !== "line" || p.value !== undefined).map((p) => `${p.seriesName}: ${brl(p.value)}`)].join("<br/>"),
    },
    xAxis: {
      type: "category",
      data: meses,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: COR.linha } },
      axisLabel: { color: COR.suave, formatter: (m) => mesCurto(m) },
    },
    yAxis: eixoY(abreviar),
    series: [
      {
        name: "Saiu",
        type: "bar",
        data: saiu,
        itemStyle: { color: COR.coral }, // cor da legenda (cada barra tem a sua)
        barMaxWidth: 28,
        emphasis: { itemStyle: { color: degrade(COR.dourado, COR.coral) } },
        markLine: limite
          ? {
              silent: true,
              symbol: "none",
              lineStyle: { color: COR.rosa, type: "dashed", width: 1.5 },
              label: { color: COR.rosa, formatter: "limite", position: "insideEndTop" },
              data: [{ yAxis: limite }],
            }
          : undefined,
      },
      {
        name: "Entrou",
        type: "line",
        data: estado.historico.map((m) => emReais(m.entradas)),
        smooth: true,
        symbolSize: 6,
        lineStyle: { color: COR.lilas, width: 2.5 },
        itemStyle: { color: COR.lilas },
      },
    ],
  };
}

function opcaoRosca(d) {
  const itens = d.categorias.categorias;
  const total = itens.reduce((s, i) => s + i.total.centavos, 0) / 100;
  return {
    color: PALETA,
    tooltip: { trigger: "item", formatter: (p) => `${p.name}: ${brl(p.value)} (${p.percent.toFixed(0)}%)` },
    legend: { bottom: 0, type: "scroll", textStyle: { color: COR.suave }, pageTextStyle: { color: COR.suave }, itemWidth: 10, itemHeight: 10 },
    graphic: [
      { type: "text", left: "center", top: "36%", style: { text: "Total", fill: COR.suave, font: `500 13px ${FONTE}` } },
      { type: "text", left: "center", top: "44%", style: { text: brl(total), fill: COR.texto, font: `800 20px ${FONTE}` } },
    ],
    series: [
      {
        type: "pie",
        radius: ["52%", "74%"],
        center: ["50%", "46%"],
        avoidLabelOverlap: true,
        itemStyle: { borderRadius: 8, borderColor: COR.fundo, borderWidth: 3 },
        label: { show: false },
        emphasis: { scaleSize: 6 },
        data: itens.map((i) => ({ name: i.categoria, value: emReais(i.total) })),
      },
    ],
  };
}

function opcaoCategoriasContraMedia(d) {
  const comparadas = new Map(d.comparacao.categorias.map((c) => [c.categoria, c]));
  const itens = [...d.categorias.categorias].reverse(); // o eixo vertical lê de baixo para cima
  const nomes = itens.map((i) => (comparadas.get(i.categoria)?.acima_do_normal ? `▲ ${i.categoria}` : i.categoria));
  return {
    grid: { left: 4, right: 16, top: 26, bottom: 4, containLabel: true },
    legend: { top: 0, right: 0, textStyle: { color: COR.suave }, itemWidth: 14, itemHeight: 8 },
    tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
    xAxis: { ...eixoY(abreviar), axisLabel: { color: COR.suave, formatter: (v) => abreviar(v) } },
    yAxis: { type: "category", data: nomes, axisTick: { show: false }, axisLine: { show: false }, axisLabel: { color: COR.texto, width: 135, overflow: "truncate" } },
    series: [
      {
        name: "Este mês",
        type: "bar",
        barMaxWidth: 14,
        itemStyle: { color: COR.coral }, // cor da legenda (cada barra tem a sua)
        data: itens.map((i) => ({
          value: emReais(i.total),
          itemStyle: {
            borderRadius: [0, 8, 8, 0],
            color: comparadas.get(i.categoria)?.acima_do_normal ? degrade(COR.coral, COR.rosa, false) : degrade(COR.dourado, COR.coral, false),
          },
        })),
      },
      {
        name: "Média anterior",
        type: "bar",
        barMaxWidth: 8,
        itemStyle: { color: "rgba(196,181,253,.7)" },
        data: itens.map((i) => {
          const m = comparadas.get(i.categoria)?.media_dos_anteriores;
          return { value: m ? emReais(m) : 0, itemStyle: { borderRadius: [0, 6, 6, 0], color: "rgba(196,181,253,.55)" } };
        }),
      },
    ],
  };
}

function seriesDoRitmo(d) {
  const total = diasDoMes(d.mes);
  const porData = new Map(d.por_dia.dias.map((x) => [x.data, emReais(x.total)]));
  const ultimo = d.e_mes_atual ? Number(d.hoje.slice(8, 10)) : total;
  const acumulado = [];
  let soma = 0;
  for (let n = 1; n <= total; n += 1) {
    soma += porData.get(`${d.mes}-${String(n).padStart(2, "0")}`) || 0;
    acumulado.push(n <= ultimo ? Math.round(soma * 100) / 100 : null);
  }
  return { total, ultimo, acumulado };
}

function opcaoRitmo(d) {
  const { total, ultimo, acumulado } = seriesDoRitmo(d);
  const dias = Array.from({ length: total }, (_, i) => String(i + 1));
  const limite = d.limite_centavos ? d.limite_centavos / 100 : null;
  const series = [
    {
      name: "Gasto acumulado",
      type: "line",
      data: acumulado,
      smooth: true,
      showSymbol: false,
      itemStyle: { color: COR.coral },
      lineStyle: { width: 3, color: degrade(COR.dourado, COR.coral, false) },
      areaStyle: { color: degrade("rgba(255,138,91,.35)", "rgba(255,138,91,0)") },
      z: 3,
    },
  ];
  if (limite) {
    series.push({
      name: "Ritmo do limite",
      type: "line",
      data: dias.map((_, i) => Math.round((limite * (i + 1)) / total * 100) / 100),
      showSymbol: false,
      itemStyle: { color: COR.rosa },
      lineStyle: { width: 1.5, type: "dashed", color: COR.rosa },
    });
  }
  const projecao = d.mentor && d.mentor.disponivel ? emReais(d.mentor.projecao_fim_do_mes) : null;
  if (projecao !== null && ultimo < total) {
    const linha = dias.map(() => null);
    linha[ultimo - 1] = acumulado[ultimo - 1];
    linha[total - 1] = projecao;
    series.push({
      name: "Projeção",
      type: "line",
      data: linha,
      connectNulls: true,
      showSymbol: false,
      itemStyle: { color: COR.lilas },
      lineStyle: { width: 2, type: "dotted", color: COR.lilas },
    });
  }
  return {
    grid: { left: 8, right: 14, top: 30, bottom: 4, containLabel: true },
    legend: { top: 0, right: 0, textStyle: { color: COR.suave }, itemWidth: 14, itemHeight: 8 },
    tooltip: {
      trigger: "axis",
      formatter: (ps) => [`Dia ${ps[0].axisValue}`, ...ps.filter((p) => p.value !== null && p.value !== undefined).map((p) => `${p.seriesName}: ${brl(p.value)}`)].join("<br/>"),
    },
    xAxis: { type: "category", data: dias, boundaryGap: false, axisTick: { show: false }, axisLine: { lineStyle: { color: COR.linha } }, axisLabel: { color: COR.suave, interval: Math.ceil(total / 8) - 1 } },
    yAxis: eixoY(abreviar),
    series,
  };
}

function opcaoCalendario(d) {
  const total = diasDoMes(d.mes);
  const ultimo = d.e_mes_atual ? Number(d.hoje.slice(8, 10)) : total;
  const porData = new Map(d.por_dia.dias.map((x) => [x.data, emReais(x.total)]));
  const dados = [];
  for (let n = 1; n <= ultimo; n += 1) {
    const data = `${d.mes}-${String(n).padStart(2, "0")}`;
    dados.push([data, porData.get(data) || 0]);
  }
  const maior = Math.max(1, ...dados.map((x) => x[1]));
  // número do dia: claro nas células escuras, escuro nas células de cor viva
  const celulas = dados.map((x) => ({ value: x, label: { color: x[1] / maior > 0.4 ? "#0b0820" : "#f4f1ff" } }));
  return {
    tooltip: { formatter: (p) => `${dia(p.value[0])}: ${brl(p.value[1])}` },
    visualMap: {
      show: false,
      min: 0,
      max: maior,
      inRange: { color: ["#241b57", "#6d4be0", COR.coral, COR.dourado] },
    },
    calendar: {
      range: d.mes,
      left: 30,
      right: 4,
      top: 26,
      bottom: 6,
      cellSize: ["auto", "auto"],
      orient: "horizontal",
      dayLabel: { firstDay: 0, nameMap: ["D", "S", "T", "Q", "Q", "S", "S"], color: COR.suave, margin: 8 },
      monthLabel: { show: false },
      yearLabel: { show: false },
      splitLine: { show: false },
      itemStyle: { color: "rgba(255,255,255,.04)", borderColor: COR.fundo, borderWidth: 4, borderRadius: 6 },
    },
    series: [
      {
        type: "heatmap",
        coordinateSystem: "calendar",
        data: celulas,
        itemStyle: { borderRadius: 6, borderColor: COR.fundo, borderWidth: 4 },
        label: { show: true, formatter: (p) => Number(p.value[0].slice(8)), color: "#0b0820", fontSize: 11, fontWeight: 700 },
      },
    ],
  };
}

function opcaoAnel(percentualUsado, passou) {
  const valor = Math.max(0, Math.min(100, percentualUsado));
  return {
    tooltip: { show: false },
    series: [
      {
        type: "gauge",
        startAngle: 220,
        endAngle: -40,
        min: 0,
        max: 100,
        radius: "92%",
        center: ["50%", "56%"],
        progress: { show: true, width: 16, roundCap: true, itemStyle: { color: passou ? degrade(COR.coral, COR.ruim) : degrade(COR.dourado, COR.coral) } },
        axisLine: { roundCap: true, lineStyle: { width: 16, color: [[1, "#241b57"]] } },
        pointer: { show: false },
        axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: { show: false },
        title: { offsetCenter: [0, "42%"], color: COR.suave, fontSize: 12, fontFamily: FONTE },
        detail: { valueAnimation: true, offsetCenter: [0, "4%"], fontSize: 30, fontWeight: 800, fontFamily: FONTE, color: COR.texto, formatter: () => `${Math.round(percentualUsado)}%` },
        data: [{ value: valor, name: "do limite" }],
      },
    ],
  };
}

// ---------- blocos da tela ----------

function blocoResumo(d) {
  const r = d.resumo;
  const grade = el("div", "grade");
  const comp = d.comparacao;
  const variacao = percentual(comp.variacao_percentual_do_total);
  let detalheSaiu = null;
  if (r.fatura_paga_do_cartao.centavos > 0) detalheSaiu = `Inclui fatura paga: ${r.fatura_paga_do_cartao.texto}`;
  grade.append(numeroDoCartao("Saiu no mês", r.saiu_total.texto, detalheSaiu));
  grade.append(numeroDoCartao("Entrou", r.entradas.texto));
  if (variacao !== null && comp.meses_anteriores_comparados.length > 0) {
    const sobe = comp.variacao_percentual_do_total > 0;
    grade.append(
      numeroDoCartao(
        "Contra a média",
        variacao,
        `Média de ${plural(comp.meses_anteriores_comparados.length, "mês", "meses")}: ${comp.media_saiu_total_dos_anteriores.texto}`,
        sobe ? "alerta" : "bom",
      ),
    );
  }
  return grade;
}

function blocoMentor(d) {
  const m = d.mentor;
  if (!m) return null;
  const c = el("section", "cartao secao");
  c.append(el("h2", null, "Quanto ainda posso gastar"));
  if (!m.disponivel) {
    c.append(el("p", "aviso", m.motivo));
    return c;
  }
  const passou = m.restante.centavos < 0;
  const usado = m.limite.centavos > 0 ? (m.gasto_ate_hoje.centavos / m.limite.centavos) * 100 : 0;
  const corpo = el("div", "mentor");
  agendarGrafico(corpo, 190, opcaoAnel(usado, passou));
  const grade = el("div", "grade");
  grade.append(
    numeroDoCartao("Restante no mês", m.restante.texto, `Limite ${m.limite.texto}`, passou ? "ruim" : "bom"),
    numeroDoCartao("Por dia", m.por_dia.texto, `${plural(m.dias_restantes_contando_hoje, "dia", "dias")}, contando hoje`),
    numeroDoCartao(
      "Projeção do mês",
      m.projecao_fim_do_mes.texto,
      m.projecao_acima_do_limite ? "Acima do limite" : "Dentro do limite",
      m.projecao_acima_do_limite ? "ruim" : "bom",
    ),
  );
  corpo.append(grade);
  corpo.append(
    el("div", "detalhe rodape-mentor", `Já saiu ${m.gasto_ate_hoje.texto} e faltam fixos de ${m.fixos_pendentes_total.texto}.`),
  );
  c.append(corpo);
  return c;
}

function blocoGrafico(titulo, altura, opcoes, aoClicar, vazio) {
  const c = el("section", "cartao secao");
  c.append(el("h2", null, titulo));
  if (vazio) {
    c.append(el("p", "aviso", vazio));
    return c;
  }
  agendarGrafico(c, altura, opcoes, aoClicar);
  return c;
}

function blocoLista(titulo, itens, montar, vazio) {
  const c = el("section", "cartao secao");
  c.append(el("h2", null, titulo));
  if (itens.length === 0) {
    c.append(el("p", "aviso", vazio));
    return c;
  }
  const ul = el("ul", "lista");
  itens.forEach((i) => ul.append(montar(i)));
  c.append(ul);
  return c;
}

function itemLista(nome, valor, sub, comCategoria = false) {
  const li = el("li");
  juntar(li, el("span", "nome", nome), el("span", "valor", valor));
  if (sub) li.append(el("span", "sub", sub));
  if (comCategoria) li.append(botaoCategoria(nome));
  return li;
}

// Trocar a categoria de um nome é a ÚNICA ação do painel que grava: pede confirmação explícita.
let categoriasPermitidas = null;

function botaoCategoria(nome) {
  const caixa = el("div", "categoria");
  const abrir = el("button", "link", "Mudar categoria");
  abrir.type = "button";
  abrir.addEventListener("click", async () => {
    abrir.remove();
    try {
      categoriasPermitidas = categoriasPermitidas || (await buscar("/api/categorias")).categorias;
    } catch {
      caixa.append(el("span", "detalhe", "Não consegui carregar as categorias."));
      return;
    }
    const lista = el("select");
    lista.setAttribute("aria-label", `Nova categoria de ${nome}`);
    lista.append(new Option("Escolha…", ""));
    categoriasPermitidas.forEach((c) => lista.append(new Option(c, c)));
    const salvar = el("button", null, "Salvar");
    salvar.type = "button";
    salvar.addEventListener("click", () => trocarCategoria(nome, lista.value, caixa));
    juntar(caixa, lista, salvar);
  });
  caixa.append(abrir);
  return caixa;
}

async function trocarCategoria(nome, categoria, caixa) {
  if (!categoria) return;
  const texto = `Trocar a categoria de "${nome}" para "${categoria}"? Vale para todos os lançamentos com esse nome.`;
  if (!window.confirm(texto)) return;
  try {
    const r = await fetch("/api/reclassificar", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ nome, categoria, confirmado: true }),
    });
    if (!r.ok) throw new Error(String(r.status));
    const dados = await r.json();
    await abrirMes(estado.mes);
    if (dados.sugestao_de_regra) await oferecerRegra(dados.sugestao_de_regra);
  } catch {
    caixa.append(el("span", "detalhe", "Não consegui trocar a categoria."));
  }
}

// Depois de trocar uma categoria, propõe virar regra para os nomes parecidos (só grava se o dono confirmar).
async function oferecerRegra(s) {
  const lista = s.nomes_afetados.join(", ") + (s.total_afetados > s.nomes_afetados.length ? ", ..." : "");
  const texto = `Criar a regra: todo nome com a palavra "${s.palavra}" vira "${s.categoria}"? Isso muda ${s.total_afetados} outro(s) nome(s): ${lista}. A troca manual de um nome continua valendo mais que a regra.`;
  if (!window.confirm(texto)) return;
  try {
    const r = await fetch("/api/categorias/regra", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ palavra: s.palavra, categoria: s.categoria, confirmado: true }),
    });
    if (!r.ok) throw new Error(String(r.status));
    await abrirMes(estado.mes);
  } catch {
    window.alert("Não consegui criar a regra.");
  }
}

function blocoFixos(d) {
  if (!d.fixos) return null;
  return blocoLista(
    "Gastos fixos do mês",
    d.fixos.fixos,
    (f) =>
      itemLista(
        f.nome,
        f.valor_esperado.texto,
        f.pendente ? `Ainda falta pagar (costuma ser dia ${f.dia_tipico})` : `Pago: ${f.pago_no_mes.texto}`,
      ),
    "Nenhum gasto fixo detectado ainda (precisa de 3 meses de histórico).",
  );
}

function blocoAvisos(d) {
  const r = d.resumo;
  const avisos = [];
  if (r.fatura_paga_ja_detalhada.centavos > 0) {
    avisos.push(
      `A fatura paga do cartão (${r.fatura_paga_ja_detalhada.texto}) não entra no total: as compras do cartão já estão nos gastos.`,
    );
  }
  if (d.comparacao.meses_anteriores_comparados.length === 0) avisos.push("Sem meses anteriores para comparar.");
  if (d.extrato && d.extrato.desatualizado) {
    avisos.push(
      `Extrato desatualizado: a última importação foi há ${d.extrato.dias} dias (limite: ${d.extrato.limite_dias}). Os números do mês e o "quanto posso gastar" podem estar errados.`,
    );
  }
  return avisos.map((a) => el("p", "aviso", a));
}

// ---------- carregar e desenhar ----------

async function buscar(caminho) {
  const r = await fetch(caminho, { headers: { Accept: "application/json" } });
  if (r.status === 401) window.location.replace("/entrar");
  if (!r.ok) throw new Error(`Erro ${r.status}`);
  return r.json();
}

function desenharSeletor() {
  const sel = $("mes-escolhido");
  sel.replaceChildren(
    ...estado.meses.map((m) => {
      const o = el("option", null, nomeDoMes(m));
      o.value = m;
      return o;
    }),
  );
  sel.value = estado.mes;
  const i = estado.meses.indexOf(estado.mes);
  $("mes-anterior").disabled = i <= 0;
  $("mes-seguinte").disabled = i < 0 || i >= estado.meses.length - 1;
}

function desenhar(d) {
  destruirGraficos();
  const raiz = $("conteudo");
  raiz.replaceChildren();
  const semGastos = d.categorias.categorias.length === 0;
  const ritmo = el("div", "duas");
  juntar(
    ritmo,
    blocoGrafico("Ritmo do mês", 260, opcaoRitmo(d)),
    blocoGrafico("Dia a dia", 260, opcaoCalendario(d), null, semGastos ? "Sem gastos neste mês." : null),
  );
  const categorias = el("div", "duas");
  juntar(
    categorias,
    blocoGrafico("Para onde foi", 320, semGastos ? {} : opcaoRosca(d), null, semGastos ? "Sem gastos neste mês." : null),
    blocoGrafico(
      "Categorias contra a média",
      Math.max(260, d.categorias.categorias.length * 44 + 60),
      semGastos ? {} : opcaoCategoriasContraMedia(d),
      null,
      semGastos ? "Sem gastos neste mês." : null,
    ),
  );
  const listas = el("div", "duas");
  juntar(
    listas,
    blocoLista(
      "Maiores gastos",
      d.maiores_gastos.gastos,
      (g) => itemLista(g.contraparte || g.operacao, g.valor.texto, `${dia(g.data)} · ${g.operacao}`, true),
      "Sem gastos neste mês.",
    ),
    blocoLista(
      "Com quem mais gastei",
      d.com_quem.nomes,
      (n) => itemLista(n.nome, n.total.texto, plural(n.quantidade, "lançamento", "lançamentos"), true),
      "Sem gastos com nome neste mês.",
    ),
  );
  juntar(
    raiz,
    blocoResumo(d),
    ...blocoAvisos(d),
    blocoMentor(d),
    blocoGrafico("Quanto saiu por mês", 260, opcaoEvolucao(d), (p) => {
      if (p.componentType === "series" && p.seriesType === "bar") abrirMes(estado.historico[p.dataIndex].mes);
    }),
    ritmo,
    categorias,
    listas,
    blocoFixos(d),
  );
  montarGraficos();
}

async function abrirMes(mes) {
  estado.mes = mes;
  desenharSeletor();
  try {
    desenhar(await buscar(`/api/mes?mes=${encodeURIComponent(mes)}`));
  } catch {
    destruirGraficos();
    $("conteudo").replaceChildren(el("p", "aviso", "Não consegui carregar os dados deste mês."));
  }
}

function mover(passo) {
  const i = estado.meses.indexOf(estado.mes) + passo;
  if (i >= 0 && i < estado.meses.length) abrirMes(estado.meses[i]);
}

async function prepararSaida() {
  try {
    const e = await (await fetch("/api/acesso/estado")).json();
    if (!e.exigido) return;
    $("sair").hidden = false;
    $("sair").addEventListener("click", async () => {
      await fetch("/api/acesso/sair", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      window.location.replace("/entrar");
    });
  } catch {
    /* sem o botão: o painel continua funcionando */
  }
}

async function iniciar() {
  prepararSaida();
  $("mes-anterior").addEventListener("click", () => mover(-1));
  $("mes-seguinte").addEventListener("click", () => mover(1));
  $("mes-escolhido").addEventListener("change", (e) => abrirMes(e.target.value));
  try {
    const h = await buscar("/api/historico");
    estado.historico = h.meses.slice(-12);
    estado.meses = h.meses.map((m) => m.mes);
    await abrirMes(h.hoje.slice(0, 7));
  } catch {
    $("conteudo").replaceChildren(el("p", "aviso", "Não consegui falar com o servidor."));
  }
}

iniciar();
