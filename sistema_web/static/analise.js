/* Aba Análise (04/12/2026, só Admin). Sem script embutido (CSP): tudo aqui, dados por JSON.
   - Filtros na URL (?empresa=&de=&ate=&fonte=&conta=): Atualizar refaz a consulta sem recarregar; Limpar volta ao padrão.
   - Gráficos Chart.js (static/vendor, MIT) em canvas; cores pelos tokens da paleta contábil e de texto; redesenha ao trocar o tema.
   - Importação: um arquivo por requisição, em sequência ("Arquivo X de Y"); planilha desconhecida pede o mapeamento de
     colunas e extrato em planilha pede a conta bancária, no próprio item da lista.
   Dados do servidor entram sempre por textContent (nunca innerHTML). */
(function () {
  "use strict";
  var raiz = document.getElementById("analise");
  if (!raiz) return;
  var csrf = document.getElementById("an-csrf").value;
  var NATUREZAS = JSON.parse(raiz.dataset.naturezas || "{}");
  var CAMPOS = JSON.parse(raiz.dataset.campos || "{}");
  var LIMITE = parseInt(raiz.dataset.limiteMb, 10) * 1024 * 1024;
  var reduzido = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  var graficos = {}, seriesOcultas = {};
  var ultimo = null;          // último JSON de /analise/dados
  var caixaEscolhida = false, modoCaixa = "extrato", natComp = "DESPESA", movTipo = "lancamentos", movPagina = 1, movBusca = "";

  // ------------------------------------------------------------------------------------------ utilidades
  var unidadeComp = "valor";
  var moeda = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
  var decimal = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 1 });
  function percentual(v) { return decimal.format(v) + "%"; }
  var inteiro = new Intl.NumberFormat("pt-BR");
  function brl(c) { return c === null || c === undefined ? "—" : moeda.format(c / 100); }
  function curto(c) {
    var valor = c / 100, abs = Math.abs(valor);
    if (abs >= 1e12) return "R$ " + decimal.format(valor / 1e12) + " tri";
    if (abs >= 1e9) return "R$ " + decimal.format(valor / 1e9) + " bi";
    if (abs >= 1e6) return "R$ " + decimal.format(valor / 1e6) + " mi";
    if (abs >= 1e3) return "R$ " + decimal.format(valor / 1e3) + " mil";
    return "R$ " + decimal.format(valor);
  }
  function mesBR(m) { return m.slice(5) + "/" + m.slice(0, 4); }
  function dataBR(d) { return d ? d.slice(8, 10) + "/" + d.slice(5, 7) + "/" + d.slice(0, 4) : ""; }
  function el(tag, attrs, filhos) {
    var e = document.createElement(tag);
    if (attrs) Object.keys(attrs).forEach(function (k) {
      if (k === "texto") e.textContent = attrs[k];
      else if (k === "classe") e.className = attrs[k];
      else e.setAttribute(k, attrs[k]);
    });
    (filhos || []).forEach(function (f) { if (f !== null && f !== undefined) e.appendChild(typeof f === "string" ? document.createTextNode(f) : f); });
    return e;
  }
  function limpar(n) { while (n && n.firstChild) n.removeChild(n.firstChild); }
  function tabela(cabecalho, linhas, numericas) {
    numericas = numericas || [];
    var thead = el("thead", null, [el("tr", null, cabecalho.map(function (c, i) {
      return el("th", { classe: numericas.indexOf(i) >= 0 ? "num" : "", texto: c });
    }))]);
    var tbody = el("tbody", null, linhas.map(function (l) {
      return el("tr", null, l.map(function (v, i) {
        return el("td", { classe: numericas.indexOf(i) >= 0 ? "num" : "", texto: v === null || v === undefined ? "" : String(v) });
      }));
    }));
    return el("div", { classe: "tabela-rolagem" }, [el("table", { classe: "tabela" }, [thead, tbody])]);
  }
  function cor(nome) { return getComputedStyle(raiz).getPropertyValue(nome).trim(); }
  // Cor de fundo real do cartão do gráfico (o halo dos marcadores usa esta cor e some contra o fundo nos 2 temas).
  function fundoDe(id) {
    var n = document.getElementById(id);
    while (n && n.nodeType === 1) {
      var bg = getComputedStyle(n).backgroundColor;
      if (bg && bg !== "transparent" && !/rgba\([^)]*,\s*0\)$/.test(bg)) return bg;
      n = n.parentNode;
    }
    return cor("--superficie");
  }
  function alerta(msg) { var p = el("p", { classe: "msg msg-erro", texto: msg }); return p; }

  // ------------------------------------------------------------------------------------------ filtros
  var form = document.getElementById("an-filtros");
  function paramsDoForm() {
    var p = new URLSearchParams();
    if (!form) return p;
    form.querySelectorAll("input[name=empresa]:checked").forEach(function (i) { p.append("empresa", i.value); });
    p.set("de", form.elements.de.value);
    p.set("ate", form.elements.ate.value);
    form.querySelectorAll("input[name=fonte]:checked").forEach(function (i) { p.append("fonte", i.value); });
    if (!form.elements.conta.disabled && form.elements.conta.value) p.set("conta", form.elements.conta.value);
    return p;
  }
  function formDaUrl() {
    if (!form) return;
    var p = new URLSearchParams(location.search);
    var emp = p.getAll("empresa"), fon = p.getAll("fonte");
    form.querySelectorAll("input[name=empresa]").forEach(function (i) { i.checked = emp.indexOf(i.value) >= 0; });
    form.querySelectorAll("input[name=fonte]").forEach(function (i) { i.checked = fon.indexOf(i.value) >= 0; });
    if (p.get("de")) form.elements.de.value = p.get("de");
    if (p.get("ate")) form.elements.ate.value = p.get("ate");
    form.elements.conta.dataset.pendente = p.get("conta") || "";
  }
  function resumoMulti(det, vazio) {
    var marcados = det.querySelectorAll("input:checked");
    var alvo = det.querySelector("summary > span:last-child");
    if (!marcados.length) alvo.textContent = vazio;
    else if (marcados.length === 1) alvo.textContent = marcados[0].parentNode.textContent.trim();
    else alvo.textContent = marcados.length + " selecionados";
  }
  function empresasMarcadas() {
    return Array.prototype.map.call(form.querySelectorAll("input[name=empresa]:checked"), function (i) { return i.value; });
  }
  function atualizarConta() {
    var sel = form.elements.conta, emp = empresasMarcadas();
    var unica = emp.length === 1 ? emp[0] : (form.querySelectorAll("input[name=empresa]").length === 1 ?
      form.querySelector("input[name=empresa]").value : "");
    limpar(sel);
    sel.appendChild(el("option", { value: "", texto: "Todas" }));
    sel.disabled = !unica;
    if (!unica) { mostrarNaturezas(""); return Promise.resolve(); }
    return fetch(raiz.dataset.urlContas + "?empresa=" + encodeURIComponent(unica), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (j) {
        j.contas.forEach(function (c) { sel.appendChild(el("option", { value: String(c.codigo), texto: c.rotulo })); });
        if (sel.dataset.pendente) { sel.value = sel.dataset.pendente; sel.dataset.pendente = ""; }
        mostrarNaturezas(unica, j.contas);
      })
      .catch(function () { sel.disabled = true; mostrarNaturezas(""); });
  }
  if (form) {
    formDaUrl();
    resumoMulti(document.getElementById("an-empresas"), "Todas");
    resumoMulti(document.getElementById("an-fontes"), "Todos");
    form.addEventListener("change", function (ev) {
      if (ev.target.name === "empresa") { resumoMulti(document.getElementById("an-empresas"), "Todas"); atualizarConta(); }
      if (ev.target.name === "fonte") resumoMulti(document.getElementById("an-fontes"), "Todos");
    });
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      form.querySelectorAll("details[open]").forEach(function (d) { d.open = false; });
      var p = paramsDoForm();
      history.replaceState(null, "", location.pathname + "?" + p.toString());
      movPagina = 1;
      carregar();
    });
    document.addEventListener("click", function (ev) {       // fecha os seletores ao clicar fora
      form.querySelectorAll("details.an-multi[open]").forEach(function (d) { if (!d.contains(ev.target)) d.open = false; });
    });
    atualizarConta().then(carregar);
  }

  function resumoTexto(d) {
    var f = d.filtros, partes = [];
    var nomes = f.empresas.map(function (e) { return d.empresas[e] || e; });
    partes.push("Empresas: " + (nomes.length ? nomes.join(", ") : "nenhuma"));
    if (f.de) partes.push("Período: " + mesBR(f.de) + " a " + mesBR(f.ate));
    var todas = form.querySelectorAll("input[name=fonte]").length;
    if (f.fontes.length < todas) partes.push("Tipos: " + f.fontes.map(function (x) {
      var i = form.querySelector("input[name=fonte][value='" + x + "']"); return i ? i.parentNode.textContent.trim() : x;
    }).join(", "));
    if (f.conta) { var o = form.elements.conta.selectedOptions[0]; partes.push("Conta: " + (o ? o.textContent : f.conta)); }
    return partes.join(" · ");
  }

  // ------------------------------------------------------------------------------------------ painel
  function carregar() {
    var painel = document.getElementById("an-painel");
    if (!painel) return;
    painel.setAttribute("aria-busy", "true");
    var status = raiz.querySelector("[data-painel-status]");
    status.classList.remove("an-falha");
    status.textContent = "Atualizando indicadores e gráficos…";
    return fetch(raiz.dataset.urlDados + "?" + paramsDoForm().toString(), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (d) {
        ultimo = d;
        document.getElementById("an-resumo").textContent = resumoTexto(d);
        kpis(d); desenhar(); alertas(d); carregarMov();
        status.textContent = "Painel atualizado.";
      })
      .catch(function () {
        status.classList.add("an-falha");
        status.textContent = "Falha ao atualizar. Os valores exibidos podem ser da consulta anterior. Confira a conexão e clique em Atualizar para tentar novamente.";
        var a = raiz.querySelector("[data-alertas]");
        limpar(a); a.appendChild(alerta("Não foi possível carregar os dados. Tente Atualizar de novo."));
      })
      .then(function () { painel.setAttribute("aria-busy", "false"); });
  }

  function kpi(nome, valor, dica, negativo) {
    var n = raiz.querySelector("[data-kpi=" + nome + "]"), d = raiz.querySelector("[data-kpi-dica=" + nome + "]");
    n.textContent = valor; n.title = valor; n.classList.toggle("an-neg", !!negativo);
    d.textContent = dica || "";
  }
  function kpis(d) {
    var k = d.kpis, fontes = Object.keys(k.fonte_resultado).map(function (e) { return k.fonte_resultado[e]; });
    var fonte = fontes.length ? (fontes.every(function (x) { return x === fontes[0]; }) ? "pelo " + fontes[0] : "fontes mistas") :
      "sem Razão nem Balancete no filtro";
    kpi("receitas", brl(k.receitas), fonte);
    kpi("custos_despesas", brl(k.custos_despesas), "custos " + curto(k.custos) + " · despesas " + curto(k.despesas));
    kpi("resultado", brl(k.resultado), k.margem === null ? "sem receitas no período" : "margem de " +
      String(k.margem).replace(".", ",") + "%", k.resultado < 0);
    kpi("saldo_disponivel", brl(k.saldo_disponivel), k.saldo_base.length ? k.saldo_base.join(" · ") :
      "precisa do Balancete com saldos", k.saldo_disponivel !== null && k.saldo_disponivel < 0);
    kpi("entradas", brl(k.entradas), inteiro.format(k.transacoes) + " transação(ões) de extrato");
    kpi("saidas", brl(k.saidas), k.transacoes ? "líquido " + brl(k.entradas - k.saidas) : "nenhum extrato no filtro");
    kpi("lancamentos", inteiro.format(k.lancamentos), k.nao_classificadas ? k.nao_classificadas +
      " conta(s) sem natureza" : "do Razão / Lançamentos");
    kpi("alertas", inteiro.format(k.alertas), k.alertas ? "divergências para conferir" : "nenhuma divergência");
    var a = raiz.querySelector("[data-kpi-alerta]");
    a.classList.toggle("vg-kpi-aviso", k.alertas > 0);
  }

  function alertas(d) {
    var box = raiz.querySelector("[data-alertas]");
    limpar(box);
    if (!d.alertas.length) {
      box.appendChild(el("p", { classe: "an-ok", texto: "Nenhuma divergência entre as fontes no filtro escolhido." }));
      return;
    }
    d.alertas.forEach(function (a, i) {
      var corpo = [el("summary", null, [el("span", null, [a.titulo, el("span", { classe: "an-alerta-emp", texto: a.empresa })])]),
                   el("p", { texto: a.detalhe })];
      if (a.itens && a.itens.length) {        // lista (o bloco é estreito para uma tabela de 4 colunas)
        corpo.push(el("ul", { classe: "an-alerta-itens" }, a.itens.map(function (x) {
          return el("li", null, [el("strong", { texto: x.conta }), el("span", { classe: "vg-num", texto:
            a.rotulo_a + " " + brl(x.a) + " · " + a.rotulo_b + " " + brl(x.b) + " · diferença " + brl(x.a - x.b) })]);
        })));
      }
      var det = el("details", { classe: "an-alerta" }, corpo);
      if (i === 0) det.open = true;
      box.appendChild(det);
    });
  }

  // ------------------------------------------------------------------------------------------ gráficos
  function proporcao(valor, total) {
    return total > 0 ? valor / total * 100 : null;
  }

  function base(detalhes, mensal) {
    var texto = cor("--an-eixo"), grade = cor("--an-grade");
    return {
      responsive: true, maintainAspectRatio: false, animation: reduzido ? false : { duration: 150 },
      devicePixelRatio: Math.max(window.devicePixelRatio || 1, 1),
      // mensal: o mês inteiro responde ao mouse (todas as séries na dica); barras horizontais: a barra apontada
      interaction: mensal ? { mode: "index", intersect: false } : { mode: "nearest", axis: "y", intersect: true },
      plugins: {
        legend: { position: "top", align: "start", labels: { color: cor("--texto"), boxWidth: 12, boxHeight: 10, usePointStyle: true,
                  padding: 14, sort: function (a, b) { return a.datasetIndex - b.datasetIndex; },
                  // barra = quadradinho arredondado; linha = traço com o marcador (a linha não se confunde com as barras)
                  generateLabels: function (chart) {
                    return window.Chart.defaults.plugins.legend.labels.generateLabels(chart).map(function (item) {
                      var ds = chart.data.datasets[item.datasetIndex];
                      item.pointStyle = ds.type === "line" ? "line" : "rectRounded";
                      if (ds.type === "line") { item.lineWidth = 3; item.strokeStyle = ds.borderColor; }
                      return item;
                    });
                  },
                  font: { family: "Segoe UI, Roboto, Arial, sans-serif", size: 12 } } },
        // dica em HTML (o canvas não mistura pesos de fonte): uma linha por série, valor em destaque e
        // participação • variação sobre o mês anterior em texto menor
        tooltip: { enabled: false, external: function (ctx) { dica(ctx, detalhes, mensal); } }
      },
      scales: {
        x: { grid: { display: false }, border: { color: grade }, ticks: { color: texto, maxRotation: 0, autoSkipPadding: 12 } },
        y: { grid: { color: grade }, border: { display: false },
             ticks: { color: texto, maxTicksLimit: 6, maxRotation: 0, callback: curto } }
      }
    };
  }

  function detalheParticipacao(valor, total, prefixo) {
    var parte = proporcao(valor, total);
    return parte === null ? [] : [(prefixo ? prefixo + " " : "") + percentual(parte)];
  }

  function dica(ctx, detalhes, mensal) {
    var chart = ctx.chart, t = ctx.tooltip, caixa = chart.canvas.parentNode;
    var div = caixa.querySelector(".an-dica");
    if (!div) { div = el("div", { classe: "an-dica" }); div.setAttribute("aria-hidden", "true"); caixa.appendChild(div); }
    if (!t.opacity || !t.dataPoints || !t.dataPoints.length) { div.classList.remove("an-dica-visivel"); return; }
    var i = t.dataPoints[0].dataIndex;
    limpar(div);
    div.appendChild(el("div", { classe: "an-dica-titulo", texto: String(chart.data.labels[i] || "") }));
    var variou = false;
    t.dataPoints.slice().sort(function (a, b) { return a.datasetIndex - b.datasetIndex; }).forEach(function (p) {
      var ds = p.dataset, valores = ds.valoresOriginais || ds.data, valor = valores[p.dataIndex];
      if (valor === null || valor === undefined) return;
      var extra = detalhes(valor, p.dataIndex, p.datasetIndex).slice();
      var anterior = valores[p.dataIndex - 1];
      if (mensal && Number.isFinite(anterior) && anterior !== 0) {
        var v = (valor - anterior) / Math.abs(anterior) * 100;
        extra.push((v > 0 ? "+" : "") + percentual(v));
        variou = true;
      }
      var marca = el("span", { classe: "an-dica-marca" + (ds.type === "line" ? " an-dica-linha" : "") });
      marca.style.background = ds.type === "line" ? ds.borderColor : ds.backgroundColor;
      div.appendChild(el("div", { classe: "an-dica-linha-serie" }, [
        marca, el("span", { classe: "an-dica-nome", texto: ds.label }),
        el("span", { classe: "an-dica-valor", texto: brl(valor) }),
        extra.length ? el("span", { classe: "an-dica-extra", texto: extra.join(" • ") }) : null
      ]));
    });
    if (variou) div.appendChild(el("div", { classe: "an-dica-nota", texto: "participação • variação sobre o mês anterior" }));
    div.classList.add("an-dica-visivel");
    // posição: ao lado do mês apontado, virando para a esquerda quando não cabe; sempre dentro do gráfico
    var larg = div.offsetWidth, alt = div.offsetHeight, w = caixa.clientWidth, h = caixa.clientHeight;
    var x = t.caretX + 14;
    if (x + larg > w) x = t.caretX - larg - 14;
    var y = Math.min(Math.max(t.caretY - alt / 2, 0), Math.max(h - alt, 0));
    div.style.left = Math.max(0, Math.min(x, w - larg)) + "px";
    div.style.top = y + "px";
  }

  // guia vertical fina e contínua no mês apontado (só nos gráficos mensais), desenhada ATRÁS das séries
  var guiaMes = {
    id: "analise-guia-mes",
    beforeDatasetsDraw: function (chart) {
      var ativo = chart.getActiveElements()[0];
      if (!ativo) return;
      var area = chart.chartArea, x = ativo.element.x, ctx = chart.ctx;
      ctx.save();
      ctx.strokeStyle = cor("--an-grade-forte") || cor("--an-grade");
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(Math.round(x) + 0.5, area.top);
      ctx.lineTo(Math.round(x) + 0.5, area.bottom);
      ctx.stroke();
      ctx.restore();
    }
  };

  function horizontal(opcoes, limite) {
    opcoes.indexAxis = "y";
    opcoes.scales = { x: opcoes.scales.y, y: { grid: { display: false }, border: { color: cor("--an-grade") },
      ticks: { color: cor("--texto"), autoSkip: false, callback: function (v) {
        var t = this.getLabelForValue(v);
        var max = this.chart.width < 420 ? Math.min(limite, 17) : limite;
        return t.length > max ? t.slice(0, max - 1) + "…" : t;
      } } } };
  }

  function barras(rotulo, dados, corSerie) {
    // 4 px arredondados só na ponta do dado (a base fica reta, ancorada no zero); 2 px de respiro entre barras vizinhas
    return { type: "bar", label: rotulo, data: dados, backgroundColor: corSerie, hoverBackgroundColor: corSerie,
             borderRadius: 4, borderSkipped: "start", borderWidth: 0, pointStyle: "rectRounded",
             maxBarThickness: 26, barPercentage: 0.86, categoryPercentage: 0.72 };
  }
  function novo(id, config) {
    if (graficos[id]) {
      seriesOcultas[id] = graficos[id].data.datasets.map(function (_, i) { return !graficos[id].isDatasetVisible(i); });
      graficos[id].destroy();
      delete graficos[id];
    }
    var c = document.getElementById(id);
    if (!c || !window.Chart || c.style.display === "none") return;
    config.data.datasets.forEach(function (serie, i) {
      serie.hidden = !!(seriesOcultas[id] && seriesOcultas[id][i]);
    });
    graficos[id] = new window.Chart(c, config);
    raiz.querySelector('[data-png="' + id + '"]').disabled = false;
  }
  function semDados(id, sem) {
    var c = document.getElementById(id);
    if (!c) return;
    if (sem) raiz.querySelector('[data-png="' + id + '"]').disabled = true;
    var aviso = c.parentNode.querySelector(".an-sem");
    if (sem && !aviso) c.parentNode.appendChild(el("p", { classe: "vg-vazio an-sem", texto: "Sem dados para o filtro escolhido." }));
    if (!sem && aviso) aviso.parentNode.removeChild(aviso);
    if (sem && graficos[id]) { graficos[id].destroy(); delete graficos[id]; }
    c.style.display = sem ? "none" : "";     // o Chart.js põe display:block no canvas: o atributo hidden não basta
    return sem;
  }
  function tabelaEm(nome, cab, linhas, num) {
    var alvo = raiz.querySelector("[data-tabela=" + nome + "]");
    limpar(alvo);
    alvo.appendChild(linhas.length ? tabela(cab, linhas, num) :
      el("p", { classe: "vg-vazio", texto: "Sem valores para o filtro escolhido." }));
  }

  var zoom = raiz.querySelector("[data-evolucao-periodo]");
  var zoomDe = raiz.querySelector("[data-evolucao-de]");
  var zoomAte = raiz.querySelector("[data-evolucao-ate]");
  var zoomRestaurar = raiz.querySelector("[data-evolucao-restaurar]");

  function prepararZoom(meses) {
    var chave = meses.join(",");
    if (zoom.dataset.meses === chave) return;
    zoom.dataset.meses = chave;
    [zoomDe, zoomAte].forEach(function (select) {
      limpar(select);
      meses.forEach(function (m) { select.appendChild(el("option", { value: m, texto: mesBR(m) })); });
    });
    zoomAte.selectedIndex = meses.length - 1;
    zoom.hidden = meses.length < 2;
  }

  function desenhar() {
    var d = ultimo;
    if (!d || !window.Chart) return;
    var s1 = cor("--an-entrada"), s2 = cor("--an-saida"), s3 = cor("--an-resultado"), sup = fundoDe("g-evolucao");
    var meses = d.meses.map(mesBR);

    // 1. evolução por competência, com zoom local e escala em reais
    prepararZoom(d.meses);
    var de = Math.max(0, zoomDe.selectedIndex), ate = zoomAte.selectedIndex;
    zoomRestaurar.disabled = de === 0 && ate === d.meses.length - 1;
    var recorte = d.serie.slice(de, ate + 1);
    semDados("g-evolucao", !recorte.some(function (s) { return s.fonte; }));
    var cfg = base(function (valor, i, serie) {
      var mes = recorte[i];
      if (serie === 2) return detalheParticipacao(valor, mes.receitas, "Margem");
      return detalheParticipacao(Math.abs(valor), Math.abs(mes.receitas) + Math.abs(mes.custos + mes.despesas));
    }, true);
    var br = barras("Receitas", recorte.map(function (s) { return s.fonte ? s.receitas : null; }), s1);
    var bcd = barras("Custos e despesas", recorte.map(function (s) { return s.fonte ? s.custos + s.despesas : null; }), s2);
    br.order = bcd.order = 1;                 // a linha do resultado (order 0) fica por cima das barras
    novo("g-evolucao", { data: { labels: recorte.map(function (s) { return mesBR(s.mes); }), datasets: [br, bcd,
      // linha por cima das barras (order 0 é desenhado por último); curva monotônica: passa exatamente pelos valores,
      // sem inventar picos entre os meses; marcador sólido com halo na cor do cartão para destacar sobre as barras
      { type: "line", label: "Resultado", data: recorte.map(function (s) { return s.fonte ? s.resultado : null; }),
        borderColor: s3, backgroundColor: s3, borderWidth: 2.5, borderCapStyle: "round", borderJoinStyle: "round",
        cubicInterpolationMode: "monotone", tension: 0.3, spanGaps: false, fill: false, order: 0,
        pointStyle: "circle", pointRadius: 0, pointHoverRadius: 3, pointHitRadius: 12,
        pointBackgroundColor: s3, pointHoverBackgroundColor: s3, pointBorderWidth: 0, pointHoverBorderWidth: 0, clip: 8 }
    ] }, options: cfg, plugins: [guiaMes] });
    tabelaEm("evolucao", ["Mês", "Receitas", "Custos", "Despesas", "Resultado", "Fonte"], recorte.map(function (s) {
      var valores = s.fonte ? [s.receitas, s.custos, s.despesas, s.resultado] : [null, null, null, null];
      return [mesBR(s.mes)].concat(valores.map(brl), [s.fonte || "Sem dados contábeis"]);
    }), [1, 2, 3, 4]);

    // 2. entradas x saídas (extrato ou Razão do Disponível); sem extrato no filtro, abre no Razão
    if (!caixaEscolhida) {
      var temExtrato = d.caixa.some(function (c) { return c.extrato_entradas || c.extrato_saidas; });
      modoCaixa = temExtrato ? "extrato" : "razao";
      raiz.querySelectorAll("[data-caixa]").forEach(function (b) { b.setAttribute("aria-pressed", String(b.getAttribute("data-caixa") === modoCaixa)); });
    }
    var ent = modoCaixa === "extrato" ? "extrato_entradas" : "razao_entradas";
    var sai = modoCaixa === "extrato" ? "extrato_saidas" : "razao_saidas";
    semDados("g-caixa", !d.caixa.some(function (c) { return c[ent] || c[sai]; }));
    novo("g-caixa", { data: { labels: meses, datasets: [
      barras("Entradas", d.caixa.map(function (c) { return c[ent]; }), s1),
      barras("Saídas", d.caixa.map(function (c) { return c[sai]; }), s2)
    ] }, plugins: [guiaMes], options: base(function (valor, i) {
      return detalheParticipacao(Math.abs(valor), Math.abs(d.caixa[i][ent]) + Math.abs(d.caixa[i][sai]));
    }, true) });
    tabelaEm("caixa", ["Mês", "Entradas (extrato)", "Saídas (extrato)", "Entradas (Razão)", "Saídas (Razão)",
      modoCaixa === "extrato" ? "Saldo do movimento (extrato)" : "Saldo do movimento (Razão)"],
      d.caixa.map(function (c) {
        return [mesBR(c.mes), brl(c.extrato_entradas), brl(c.extrato_saidas), brl(c.razao_entradas), brl(c.razao_saidas),
                brl(c[ent] - c[sai])];
      }), [1, 2, 3, 4, 5]);

    // 3. composição por grupo (barras horizontais, uma série: sem legenda, o título nomeia)
    var comp = d.composicao[natComp], itens = comp.itens.slice();
    if (comp.outros) itens.push(["Outros grupos", comp.outros]);
    semDados("g-composicao", !itens.length);
    var valores = itens.map(function (x) { return x[1]; });
    var totalGrupo = valores.reduce(function (soma, v) { return soma + Math.abs(v); }, 0);
    var cfgH = base(function (valor) {
      return detalheParticipacao(Math.abs(valor), totalGrupo);
    });
    horizontal(cfgH, 28);
    cfgH.plugins.legend = { display: false };
    var emPercentual = unidadeComp === "percentual";
    if (emPercentual) cfgH.scales.x.ticks.callback = percentual;
    var rotNat = { DESPESA: "Despesas", CUSTO: "Custos", RECEITA: "Receitas" }[natComp];
    var dadosComp = emPercentual ? valores.map(function (v) {
      var parte = proporcao(Math.abs(v), totalGrupo);
      return parte === null ? 0 : parte;
    }) : valores;
    var serieComp = barras(rotNat, dadosComp, natComp === "RECEITA" ? s1 : s2);
    serieComp.valoresOriginais = valores;
    novo("g-composicao", { data: { labels: itens.map(function (x) { return x[0]; }), datasets: [serieComp] }, options: cfgH });
    tabelaEm("composicao", ["Grupo", rotNat, "Participação"], itens.map(function (x) {
      var parte = proporcao(Math.abs(x[1]), totalGrupo);
      return [x[0], brl(x[1]), parte === null ? "—" : percentual(parte)];
    }), [1, 2]);

    // 4. contas com mais movimento
    semDados("g-top", !d.top_contas.length);
    var cfgT = base(function (valor, i) {
      var conta = d.top_contas[i];
      return detalheParticipacao(Math.abs(valor), Math.abs(conta.debito) + Math.abs(conta.credito));
    });
    horizontal(cfgT, 46);
    cfgT.scales.x.stacked = true; cfgT.scales.y.stacked = true;
    var rot = d.top_contas.map(function (c) {
      return c.codigo + " " + c.descricao + (Object.keys(d.empresas).length > 1 ? " (" + c.empresa + ")" : "");
    });
    var bd = barras("Débitos", d.top_contas.map(function (c) { return c.debito; }), s2);
    var bc = barras("Créditos", d.top_contas.map(function (c) { return c.credito; }), s1);
    bd.borderRadius = 0; bd.borderWidth = { right: 2 }; bd.borderColor = sup;
    novo("g-top", { data: { labels: rot, datasets: [bd, bc] }, options: cfgT });
    tabelaEm("top", ["Conta", "Natureza", "Débitos", "Créditos"], d.top_contas.map(function (c, i) {
      return [rot[i], c.natureza, brl(c.debito), brl(c.credito)];
    }), [2, 3]);
  }

  function segmento(attr, cb) {
    raiz.querySelectorAll("[" + attr + "]").forEach(function (b) {
      b.addEventListener("click", function () {
        raiz.querySelectorAll("[" + attr + "]").forEach(function (o) { o.setAttribute("aria-pressed", String(o === b)); });
        cb(b.getAttribute(attr));
      });
    });
  }
  if (zoom) {
    zoomDe.addEventListener("change", function () {
      if (zoomDe.selectedIndex > zoomAte.selectedIndex) zoomAte.selectedIndex = zoomDe.selectedIndex;
      desenhar();
    });
    zoomAte.addEventListener("change", function () {
      if (zoomAte.selectedIndex < zoomDe.selectedIndex) zoomDe.selectedIndex = zoomAte.selectedIndex;
      desenhar();
    });
    zoomRestaurar.addEventListener("click", function () {
      zoomDe.selectedIndex = 0;
      zoomAte.selectedIndex = zoomAte.options.length - 1;
      desenhar();
      zoomDe.focus();
    });
  }
  segmento("data-caixa", function (v) { modoCaixa = v; caixaEscolhida = true; desenhar(); });
  segmento("data-comp", function (v) { natComp = v; desenhar(); });
  segmento("data-comp-unidade", function (v) { unidadeComp = v; desenhar(); });
  segmento("data-mov", function (v) { movTipo = v; movPagina = 1; carregarMov(); });

  raiz.querySelectorAll("[data-png]").forEach(function (botao) {
    botao.addEventListener("click", function () {
      var id = botao.dataset.png, chart = graficos[id];
      if (!chart) return;
      var original = chart.canvas;
      var saida = document.createElement("canvas");
      var escala = chart.currentDevicePixelRatio || 1, margem = 16 * escala;
      saida.width = original.width + 2 * margem;
      saida.height = original.height + 4 * margem;
      var ctx = saida.getContext("2d");
      ctx.fillStyle = cor("--superficie");
      ctx.fillRect(0, 0, saida.width, saida.height);
      ctx.fillStyle = cor("--texto");
      ctx.font = "600 " + (15 * escala) + "px Segoe UI, sans-serif";
      var card = botao.closest("section"), titulo = card.querySelector("h2").firstChild.textContent.trim();
      ctx.fillText(titulo, margem, margem * 1.45, original.width);
      var selecoes = Array.from(card.querySelectorAll('button[aria-pressed="true"]'), function (b) { return b.textContent.trim(); });
      if (id === "g-evolucao" && zoomDe.value) selecoes.push(mesBR(zoomDe.value) + " a " + mesBR(zoomAte.value));
      if (selecoes.length) {
        ctx.font = (12 * escala) + "px Segoe UI, sans-serif";
        ctx.fillText(selecoes.join(" · "), margem, margem * 2.45, original.width);
      }
      ctx.drawImage(original, margem, 3 * margem);
      saida.toBlob(function (blob) {
        if (!blob) return;
        var url = URL.createObjectURL(blob);
        var link = el("a", { href: url, download: "analise-" + id.slice(2) + ".png" });
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
      }, "image/png");
    });
  });

  // tema: tema.js troca data-theme no <html> sem emitir evento
  new MutationObserver(function () { desenhar(); }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

  // ------------------------------------------------------------------------------------------ movimentação
  var esperaBusca;
  var campoBusca = raiz.querySelector("[data-mov-busca]");
  if (campoBusca) campoBusca.addEventListener("input", function () {
    clearTimeout(esperaBusca);
    esperaBusca = setTimeout(function () { movBusca = campoBusca.value.trim(); movPagina = 1; carregarMov(); }, 350);
  });
  function carregarMov() {
    var alvo = raiz.querySelector("[data-mov-tabela]"), pags = raiz.querySelector("[data-mov-paginas]");
    if (!alvo) return;
    alvo.setAttribute("aria-busy", "true");
    var p = paramsDoForm();
    p.set("tipo", movTipo); p.set("pagina", String(movPagina));
    if (movBusca) p.set("busca", movBusca);
    fetch(raiz.dataset.urlMov + "?" + p.toString(), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then(function (j) {
        limpar(alvo); limpar(pags);
        if (!j.linhas.length) { alvo.appendChild(el("p", { classe: "vg-vazio", texto: "Nada encontrado para o filtro." })); return; }
        var t = movTipo === "extrato"
          ? tabela(["Data", "Empresa", "Conta", "Descrição", "Documento", "Valor", "Fonte"], j.linhas.map(function (l) {
              return [dataBR(l.data), l.empresa, l.conta, l.descricao, l.documento, brl(l.valor), l.fonte]; }), [5])
          : tabela(["Data", "Empresa", "Nº", "Débito", "Crédito", "Valor", "Histórico", "Fonte"], j.linhas.map(function (l) {
              return [dataBR(l.data), l.empresa, l.numero, l.debito || "", l.credito || "", brl(l.valor), l.historico, l.fonte];
            }), [5]);
        alvo.appendChild(t);
        var ant = el("button", { type: "button", classe: "botao secundario", texto: "Anterior" });
        var prox = el("button", { type: "button", classe: "botao secundario", texto: "Próxima" });
        ant.disabled = j.pagina <= 1; prox.disabled = j.pagina >= j.paginas;
        ant.addEventListener("click", function () { movPagina--; carregarMov(); });
        prox.addEventListener("click", function () { movPagina++; carregarMov(); });
        pags.appendChild(el("span", { texto: inteiro.format(j.total) + " registro(s) · página " + j.pagina + " de " + j.paginas }));
        pags.appendChild(ant); pags.appendChild(prox);
      })
      .catch(function () {
        limpar(alvo); limpar(pags);
        alvo.appendChild(el("p", { classe: "vg-vazio", texto: "Não foi possível carregar a movimentação. Recarregue a página." }));
      }).then(function () { alvo.setAttribute("aria-busy", "false"); });
  }

  // ------------------------------------------------------------------------------------------ natureza das contas
  var secNat = document.getElementById("naturezas");
  var natContas = [], natEmpresa = "";
  function mostrarNaturezas(empresa, contas) {
    if (!secNat) return;
    secNat.hidden = !empresa;
    natEmpresa = empresa; natContas = contas || [];
    var nome = form ? (form.querySelector("input[name=empresa][value='" + empresa + "']") || {}).parentNode : null;
    secNat.querySelector("[data-nat-empresa]").textContent = nome ? nome.textContent.trim() : "";
    desenharNaturezas();
  }
  function desenharNaturezas() {
    if (!secNat || secNat.hidden) return;
    var alvo = secNat.querySelector("[data-nat-tabela]"), busca = (secNat.querySelector("[data-nat-busca]").value || "").toLowerCase();
    limpar(alvo);
    var lista = natContas.filter(function (c) { return !busca || c.rotulo.toLowerCase().indexOf(busca) >= 0; });
    var tb = el("tbody");
    lista.slice(0, 150).forEach(function (c) {
      var sel = el("select", { "aria-label": "Natureza de " + c.rotulo });
      sel.appendChild(el("option", { value: "", texto: c.manual ? "Automática" : "Automática (" + NATUREZAS[c.natureza] + ")" }));
      Object.keys(NATUREZAS).forEach(function (k) { sel.appendChild(el("option", { value: k, texto: NATUREZAS[k] })); });
      sel.value = c.manual ? c.natureza : "";
      sel.addEventListener("change", function () { salvarNatureza(c, sel); });
      tb.appendChild(el("tr", null, [el("td", { texto: c.rotulo }), el("td", null, [sel])]));
    });
    alvo.appendChild(el("table", { classe: "tabela" }, [el("thead", null, [el("tr", null, [el("th", { texto: "Conta analítica" }),
      el("th", { texto: "Natureza" })])]), tb]));
    if (lista.length > 150) alvo.appendChild(el("p", { classe: "an-nota", texto: "Mostrando 150 de " + lista.length + ": use a busca." }));
  }
  if (secNat) secNat.querySelector("[data-nat-busca]").addEventListener("input", desenharNaturezas);
  function salvarNatureza(c, sel) {
    var fd = new FormData();
    fd.append("csrf", csrf); fd.append("empresa", natEmpresa); fd.append("codigo", c.codigo); fd.append("natureza", sel.value);
    var msg = secNat.querySelector("[data-nat-msg]");
    fetch(raiz.dataset.urlNatureza, { method: "POST", body: fd, credentials: "same-origin" })
      .then(function (r) { return r.json().catch(function () { return { status: "erro", erro: "Não foi possível salvar (HTTP " + r.status + "). Recarregue a página." }; }); })
      .then(function (j) {
        if (j.status !== "ok") { msg.textContent = j.erro || "Não foi possível salvar."; return; }
        c.manual = !!sel.value; if (sel.value) c.natureza = sel.value;
        msg.textContent = "Natureza de " + c.codigo + " salva.";
        carregar();
      })
      .catch(function () { msg.textContent = "Sem conexão com o servidor: a natureza não foi salva."; });
  }

  // ------------------------------------------------------------------------------------------ impressão
  function carimbar() {
    var agora = new Date();
    raiz.querySelectorAll("[data-impressao-data]").forEach(function (s) {
      s.textContent = "Emitido em " + agora.toLocaleDateString("pt-BR") + " às " +
        agora.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit" });
    });
  }
  function redimensionar() { Object.keys(graficos).forEach(function (k) { graficos[k].resize(); }); }
  window.addEventListener("beforeprint", function () { carimbar(); redimensionar(); });
  window.addEventListener("afterprint", redimensionar);
  raiz.querySelectorAll("[data-imprimir]").forEach(function (b) { b.addEventListener("click", function () { window.print(); }); });

  // ------------------------------------------------------------------------------------------ importação
  var formImp = document.getElementById("an-form-importar");
  var entrada = raiz.querySelector("[data-arquivos]"), zona = raiz.querySelector("[data-soltar]");
  var lista = raiz.querySelector("[data-lista-arquivos]"), prog = raiz.querySelector("[data-progresso]");
  var importouAlgo = false;
  var importando = false;
  function totalArquivos() {
    var t = 0; Array.prototype.forEach.call(entrada.files, function (f) { t += f.size; });
    var selecao = raiz.querySelector("[data-selecao]");
    var nomes = raiz.querySelector("[data-selecao-lista]");
    limpar(nomes);
    Array.prototype.forEach.call(entrada.files, function (f) {
      nomes.appendChild(el("li", { texto: f.name + " · " + (f.size / 1048576).toFixed(2).replace(".", ",") + " MB" }));
    });
    selecao.hidden = !entrada.files.length;
    var aviso = raiz.querySelector("[data-total]");
    aviso.textContent = entrada.files.length ? entrada.files.length + " arquivo(s) · " +
      (t / 1048576).toFixed(1).replace(".", ",") + " MB" + (t > LIMITE ? " · acima do limite" : "") : "";
    return t;
  }
  entrada.addEventListener("change", totalArquivos);
  ["dragenter", "dragover"].forEach(function (n) { zona.addEventListener(n, function (e) { e.preventDefault(); if (!importando) zona.classList.add("an-arrastando"); }); });
  ["dragleave", "drop"].forEach(function (n) { zona.addEventListener(n, function () { zona.classList.remove("an-arrastando"); }); });
  zona.addEventListener("drop", function (e) { e.preventDefault(); if (importando) return; entrada.files = e.dataTransfer.files; totalArquivos(); });

  function enviar(arquivo, extras) {
    var fd = new FormData();
    fd.append("csrf", csrf); fd.append("empresa", formImp.elements.empresa.value); fd.append("arquivo", arquivo);
    Object.keys(extras || {}).forEach(function (k) { fd.append(k, extras[k]); });
    return fetch(raiz.dataset.urlImportar, { method: "POST", body: fd, credentials: "same-origin" })
      .then(function (r) {
        return r.json().catch(function () { return { status: "erro", erro: "Resposta inválida do servidor (HTTP " + r.status + ")." }; });
      })
      .catch(function () { return { status: "erro", erro: "Falha de conexão com o servidor." }; });
  }
  function itemArquivo(arquivo) {
    var li = el("li", { "data-sit": "fila" }, [el("span", { classe: "an-arq-nome", texto: arquivo.name }),
      el("span", { classe: "an-arq-sit", texto: "na fila" })]);
    lista.appendChild(li);
    return li;
  }
  function situacao(li, sit, texto) {
    li.setAttribute("data-sit", sit); li.querySelector(".an-arq-sit").textContent = texto;
    Array.prototype.slice.call(li.children, 2).forEach(function (c) { li.removeChild(c); });
  }
  function tratar(li, arquivo, r) {
    if (r.status === "ok") {
      importouAlgo = true;
      situacao(li, "ok", "importado · " + r.tipo_rotulo);
      var per = r.periodo_ini ? dataBR(r.periodo_ini) + " a " + dataBR(r.periodo_fim) + " · " : "";
      li.appendChild(el("div", { classe: "an-arq-det", texto: per + r.novos + " novo(s), " + r.atualizados +
        " atualizado(s), " + r.mantidos + " mantido(s)" + (r.contas_plano ? " · plano com " + r.contas_plano + " contas" : "") }));
      (r.avisos || []).forEach(function (a) { li.appendChild(el("div", { classe: "an-arq-det an-aviso", texto: a })); });
      return;
    }
    if (r.status === "mapear") { situacao(li, "pergunta", "leiaute não reconhecido: indique as colunas"); formMapa(li, arquivo, r.previa); return; }
    if (r.status === "conta") { situacao(li, "pergunta", r.tipo_rotulo + " com " + r.transacoes + " transação(ões): de qual conta bancária?"); formConta(li, arquivo, r.contas); return; }
    situacao(li, "erro", "não importado");
    li.appendChild(el("div", { classe: "an-arq-erro", texto: r.erro || "Erro desconhecido." }));
  }
  function formConta(li, arquivo, contas, mapa) {
    var id = "an-dl-" + Math.random().toString(36).slice(2);
    var dl = el("datalist", { id: id }, contas.map(function (c) { return el("option", { value: c }); }));
    var inp = el("input", { type: "text", list: id, maxlength: "80", placeholder: "Ex.: Itaú c/c 1234-5", "aria-label": "Conta bancária" });
    var bt = el("button", { type: "button", classe: "botao", texto: "Importar nesta conta" });
    bt.addEventListener("click", function () {
      if (!inp.value.trim()) { inp.focus(); return; }
      situacao(li, "enviando", "enviando…");
      var extras = { conta: inp.value.trim() };
      if (mapa) extras.mapa = JSON.stringify(mapa);
      enviar(arquivo, extras).then(function (r) { tratar(li, arquivo, r); fimLote(); });
    });
    li.appendChild(el("div", { classe: "an-mapa" }, [el("div", { classe: "an-mapa-campos" }, [inp, dl, bt])]));
  }
  function formMapa(li, arquivo, previa) {
    var tipo = el("select", { "aria-label": "O arquivo é" }, [el("option", { value: "EXTRATO", texto: "Extrato bancário" }),
      el("option", { value: "LANCAMENTOS", texto: "Lançamentos contábeis" })]);
    var linhaCab = el("input", { type: "number", min: "1", classe: "an-num-curto", value: String(previa.cabecalho_linha + 1), "aria-label": "Linha do cabeçalho" });
    var campos = el("div", { classe: "an-mapa-campos" });
    var seletores = {};
    function montarCampos() {
      limpar(campos); seletores = {};
      var defs = CAMPOS[tipo.value];
      Object.keys(defs).forEach(function (k) {
        var s = el("select", { "aria-label": defs[k] }, [el("option", { value: "", texto: "—" })].concat(previa.colunas.map(function (c, i) {
          return el("option", { value: String(i), texto: c });
        })));
        seletores[k] = s;
        campos.appendChild(el("label", { classe: "an-campo" }, [el("span", { classe: "an-rot", texto: defs[k] }), s]));
      });
    }
    tipo.addEventListener("change", montarCampos);
    montarCampos();
    var bt = el("button", { type: "button", classe: "botao", texto: "Importar com este mapeamento" });
    var erro = el("div", { classe: "an-arq-erro" });
    bt.addEventListener("click", function () {
      var cols = {};
      Object.keys(seletores).forEach(function (k) { if (seletores[k].value !== "") cols[k] = parseInt(seletores[k].value, 10); });
      var mapa = { tipo: tipo.value, cabecalho_linha: Math.max(0, parseInt(linhaCab.value, 10) - 1 || 0), colunas: cols,
                   assinatura: previa.assinatura };
      situacao(li, "enviando", "enviando…");
      enviar(arquivo, { mapa: JSON.stringify(mapa) }).then(function (r) {
        if (r.status === "conta") { situacao(li, "pergunta", "de qual conta bancária é este extrato?"); formConta(li, arquivo, r.contas, mapa); return; }
        if (r.status === "erro") { tratar(li, arquivo, r); formMapa(li, arquivo, previa); return; }
        tratar(li, arquivo, r); fimLote();
      });
    });
    var amostra = tabela(previa.colunas, previa.linhas);
    li.appendChild(el("div", { classe: "an-mapa" }, [
      el("div", { classe: "an-mapa-campos" }, [el("label", { classe: "an-campo" }, [el("span", { classe: "an-rot", texto: "O arquivo é" }), tipo]),
        el("label", { classe: "an-campo" }, [el("span", { classe: "an-rot", texto: "Linha do cabeçalho" }), linhaCab])]),
      campos, el("details", null, [el("summary", { texto: "Prévia das primeiras linhas" }), amostra]), el("div", null, [bt]), erro]));
  }
  function fimLote() {
    if (!importouAlgo || raiz.querySelector("[data-recarregar]")) return;
    var b = el("button", { type: "button", classe: "botao secundario", "data-recarregar": "", texto: "Ver os dados no painel" });
    b.addEventListener("click", function () { location.reload(); });
    raiz.querySelector("[data-progresso-txt]").parentNode.appendChild(b);
  }
  formImp.addEventListener("submit", function (ev) {
    ev.preventDefault();
    if (importando) return;
    var arquivos = Array.prototype.slice.call(entrada.files);
    if (!formImp.elements.empresa.value) { formImp.elements.empresa.focus(); return; }
    if (!arquivos.length) { entrada.click(); return; }
    if (totalArquivos() > LIMITE) {
      alert("Os arquivos somam mais de " + (LIMITE / 1048576) + " MB. Envie em partes.");
      return;
    }
    prog.hidden = false; limpar(lista); importouAlgo = false;
    importando = true; entrada.disabled = true; formImp.elements.empresa.disabled = true;
    formImp.setAttribute("aria-busy", "true");
    var velho = raiz.querySelector("[data-recarregar]"); if (velho) velho.parentNode.removeChild(velho);
    var txt = raiz.querySelector("[data-progresso-txt]"), barra = raiz.querySelector("[data-progresso-barra]");
    barra.max = arquivos.length; barra.value = 0;
    var itens = arquivos.map(itemArquivo);
    var botao = formImp.querySelector("button[type=submit]"); botao.disabled = true;
    arquivos.reduce(function (p, arq, i) {
      return p.then(function () {
        txt.textContent = "Arquivo " + (i + 1) + " de " + arquivos.length;
        situacao(itens[i], "enviando", "enviando e lendo…");
        return enviar(arq).then(function (r) { tratar(itens[i], arq, r); barra.value = i + 1; });
      });
    }, Promise.resolve()).then(function () {
      var ok = lista.querySelectorAll("[data-sit=ok]").length, perg = lista.querySelectorAll("[data-sit=pergunta]").length;
      var erros = lista.querySelectorAll("[data-sit=erro]").length;
      txt.textContent = "Processamento encerrado: " + ok + " de " + arquivos.length + " importado(s)" +
        (erros ? " · " + erros + " com erro" : "") + (perg ? " · " + perg + " aguardando sua resposta" : "");
      importando = false; entrada.disabled = false; formImp.elements.empresa.disabled = false;
      formImp.setAttribute("aria-busy", "false");
      botao.disabled = false; entrada.value = ""; totalArquivos();
      fimLote();
    });
  });
})();
