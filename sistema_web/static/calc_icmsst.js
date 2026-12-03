/* ICMS-ST por NF (Fiscal, 01/12/2026) – conversão da CalculadoraMVA.xlsm no padrão das calculadoras "de planilha"
   (calc_planilha.js). Fórmulas em icmsst_regras.js (testadas em tests/test_icmsst_regras.py). Itens e notas ficam só
   neste navegador; o histórico de MVA é gravado no sistema (rotas /fiscal/mva/historico). */
(function () {
  "use strict";
  var CP = window.CalcPlanilha, R = window.IcmsstRegras;
  if (!CP || !R) return;
  var BRL = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  var CAMPOS = ["data", "nf", "desc", "ncm", "cest", "cfop", "cst", "uf", "qtd", "valor", "frete", "seguro", "despesas",
                "desconto", "aliqProp", "redProp", "baseIpi", "aliqIpi", "mvaSt", "aliqInter", "aliqInterna", "mvaAj",
                "redSt", "aliqSt", "recolher", "conferencia", "metodo", "fem", "inclusao", "fundamento", "justificativa", "fonte"];
  var NUMERICOS = ["qtd", "valor", "frete", "seguro", "despesas", "desconto", "aliqProp", "redProp", "baseIpi", "aliqIpi",
                   "mvaSt", "aliqInter", "aliqInterna", "mvaAj", "redSt", "aliqSt", "recolher", "fem"];

  function reais(v) { return v === null || v === undefined ? "" : BRL.format(v); }
  function pct(v) {
    if (v === null || v === undefined) return "";
    return new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 4 }).format(v) + "%";
  }
  function lerNum(s) {   // "1.234,56", "1234.56", "18" -> número; "" -> null; inválido -> NaN
    s = String(s === null || s === undefined ? "" : s).replace(/R\$|%|\s/g, "");
    if (!s) return null;
    if (s.indexOf(",") >= 0) s = s.replace(/\./g, "").replace(",", ".");
    return /^-?\d+(\.\d+)?$/.test(s) ? parseFloat(s) : NaN;
  }
  function txtNum(v) { return v === null || v === undefined || v === "" ? "" : String(v).replace(".", ","); }
  function txtMoeda(v) { return v === null || v === undefined || v === "" ? "" : v.toFixed(2).replace(".", ","); }
  function hoje() { var d = new Date(); return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2) + "-" + ("0" + d.getDate()).slice(-2); }
  function dataBr(iso) { return iso ? iso.slice(8, 10) + "/" + iso.slice(5, 7) + "/" + iso.slice(0, 4) : ""; }
  function novoItem() {
    var it = { xml: null };
    CAMPOS.forEach(function (c) { it[c] = ""; });
    it.conferencia = "PENDENTE"; it.metodo = "ICMS-ST"; it.inclusao = "Não"; it.data = hoje();
    return it;
  }

  // ---------------------------------------------------------------- cálculo
  function numerico(it) {
    var o = {}, invalidos = [];
    NUMERICOS.forEach(function (c) {
      var v = lerNum(it[c]);
      if (typeof v === "number" && isNaN(v)) { invalidos.push(c); v = null; }
      else if (v !== null && v < 0) { invalidos.push(c); v = null; }
      o[c] = v;
    });
    return { valores: o, invalidos: invalidos };
  }
  function situacao(it, c, invalidos) {
    if (c.mvaErro === "MENOR") return ["MVA recusado", "erro"];
    if (c.mvaErro === "ALIQUOTAS") return ["Verificar alíquotas", "erro"];
    if (invalidos.length) return ["Valor inválido", "aviso"];
    if (c.icmsST === null) return ["Incompleto", "aviso"];
    if (it.conferencia === "CONFERIDO") return ["Conferido", "ok"];
    if (it.conferencia === "REVISAR") return ["Revisar", "aviso"];
    return ["Pendente", "neutro"];
  }
  function calcular(e) {
    var tot = { produtos: 0, base: 0, st: 0, recolher: 0, total: 0, icmsProp: 0, ipi: 0 };
    var itens = e.itens.map(function (it, i) {
      var n = numerico(it), c = R.item(n.valores);
      var sit = situacao(it, c, n.invalidos);
      tot.produtos += n.valores.valor || 0; tot.base += c.baseST || 0; tot.st += c.icmsST || 0;
      tot.recolher += n.valores.recolher || 0; tot.total += c.total || 0; tot.icmsProp += c.icmsProp || 0; tot.ipi += c.ipi || 0;
      return { i: i, it: it, v: n.valores, invalidos: n.invalidos, c: c, sit: sit };
    });
    Object.keys(tot).forEach(function (k) { tot[k] = R.r2(tot[k]); });
    // conferência por NF (aba Conferência NF: SUMIF por número da nota)
    var porNf = {}, ordem = [];
    itens.forEach(function (x) {
      var k = (x.it.chave || "") + "|" + (x.it.nf || "(sem número)");
      if (!porNf[k]) { porNf[k] = { nf: x.it.nf || "(sem número)", chave: x.it.chave || "", emitente: x.it.emitente || "", itens: [],
                                    avisos: x.it.avisosNf || [] }; ordem.push(k); }
      porNf[k].itens.push(x);
    });
    var notas = ordem.map(function (k) {
      var g = porNf[k], s = { produtos: 0, icmsProp: 0, ipi: 0, base: 0, st: 0, total: 0 }, cont = { conf: 0, rev: 0, prob: 0 };
      g.itens.forEach(function (x) {
        s.produtos += x.v.valor || 0; s.icmsProp += x.c.icmsProp || 0; s.ipi += x.c.ipi || 0;
        s.base += x.c.baseST || 0; s.st += x.c.icmsST || 0; s.total += x.c.total || 0;
        if (x.sit[1] === "erro" || x.sit[0] === "Incompleto" || x.sit[0] === "Valor inválido") cont.prob++;
        else if (x.it.conferencia === "CONFERIDO") cont.conf++;
        else if (x.it.conferencia === "REVISAR") cont.rev++;
      });
      Object.keys(s).forEach(function (k2) { s[k2] = R.r2(s[k2]); });
      var st = cont.prob ? ["Itens com problema", "erro"] : cont.rev ? ["Revisar", "aviso"] :
        cont.conf === g.itens.length ? ["Conferida", "ok"] : ["Pendente", "neutro"];
      return { nf: g.nf, chave: g.chave, emitente: g.emitente, qtd: g.itens.length, s: s, cont: cont, st: st, avisos: g.avisos };
    });
    var q = e.mva || {};
    var qm = R.mvaAjustado(lerNum(q.mva), lerNum(q.inter), lerNum(q.interna));
    return { itens: itens, tot: tot, notas: notas, mvaRapido: qm };
  }

  // ---------------------------------------------------------------- estado <-> tela
  function dialogo(p) { return p.querySelector("[data-dialogo]"); }
  function ler(p) {
    var e = p._estado || vazio();
    var d = dialogo(p);
    if (d.open && e.itens[p._aberto]) {
      var it = e.itens[p._aberto];
      d.querySelectorAll("[data-f]").forEach(function (f) { it[f.dataset.f] = f.value; });
    }
    e.mva = {};
    ["desc", "mva", "inter", "interna"].forEach(function (k) { e.mva[k] = p.querySelector('[data-f="q_' + k + '"]').value; });
    p._estado = e;
    return e;
  }
  function vazio() { return { itens: [], mva: {} }; }
  function aplicar(p, e) {
    p._estado = { itens: (e.itens || []).map(function (it) { var n = novoItem(); for (var k in it) n[k] = it[k]; return n; }), mva: e.mva || {} };
    ["desc", "mva", "inter", "interna"].forEach(function (k) { p.querySelector('[data-f="q_' + k + '"]').value = (e.mva || {})[k] || ""; });
    var d = dialogo(p); if (d.open) d.close();
  }
  function temDados(p) { return !!(p._estado && p._estado.itens.length); }

  function exibir(p, r) {
    var e = p._estado;
    // indicadores
    [["produtos", r.tot.produtos], ["base", r.tot.base], ["st", r.tot.st], ["recolher", r.tot.recolher], ["total", r.tot.total]]
      .forEach(function (k) { p.querySelector('[data-kpi="' + k[0] + '"] strong').textContent = "R$ " + reais(k[1]); });
    // cartões das notas
    var notas = p.querySelector('[data-saida="notas"]'); notas.textContent = "";
    r.notas.forEach(function (n) {
      var c = CP.el("div", "cp-nota");
      c.appendChild(CP.el("strong", "", "NF " + n.nf));
      c.appendChild(CP.el("span", "dica sem-margem", (n.emitente ? n.emitente + " · " : "") + n.qtd + (n.qtd === 1 ? " item" : " itens") + (n.chave ? " · XML" : " · manual")));
      if (n.chave) { var ch = CP.el("span", "cp-chave", n.chave); ch.title = "Chave da NF-e"; c.appendChild(ch); }
      if (n.avisos.length) { var av = CP.etiqueta("Aviso do XML", "aviso"); av.title = n.avisos.join("\n"); c.appendChild(av); }
      notas.appendChild(c);
    });
    // itens
    var tb = p.querySelector('table[data-lista="itens"] tbody'); tb.textContent = "";
    var modelo = document.getElementById("cp-modelo-itens");
    r.itens.forEach(function (x, i) {
      tb.appendChild(modelo.content.cloneNode(true));
      var tr = tb.lastElementChild; tr.dataset.idx = i;
      var set = function (k, t) { tr.querySelector('[data-c="' + k + '"]').textContent = t; };
      set("n", String(i + 1)); set("nf", x.it.nf || ""); set("desc", x.it.desc || "(sem descrição)"); set("ncm", x.it.ncm || "");
      set("cst", x.it.cst || ""); set("valor", reais(x.v.valor));
      var mvaTd = tr.querySelector('[data-c="mva"]');
      if (x.c.mvaErro === "MENOR") { mvaTd.textContent = pct(x.c.mvaRecusado); mvaTd.className = "num cp-recusado"; mvaTd.title = "Menor que a MVA original: recusado"; }
      else mvaTd.textContent = pct(x.c.mva);
      set("base", reais(x.c.baseST)); set("st", reais(x.c.icmsST));
      CP.preencher(tr.querySelector('[data-c="sit"]'), CP.etiqueta(x.sit[0], x.sit[1]));
    });
    CP.atualizarVazio(p, "itens");
    // seletor "Aplicar ao item"
    var sel = p.querySelector('[data-saida="q_item"]'), atual = sel.value;
    sel.textContent = "";
    e.itens.forEach(function (it, i) { sel.appendChild(new Option((i + 1) + " – " + (it.desc || "(sem descrição)"), String(i))); });
    if (atual && +atual < e.itens.length) sel.value = atual;
    // MVA rápido
    var box = p.querySelector('[data-saida="q_resultado"]'), m = r.mvaRapido;
    box.classList.toggle("cp-recusado", m.erro === "MENOR");
    box.querySelector("strong").textContent = m.erro === "ALIQUOTAS" ? "VERIFICAR ALÍQUOTAS" : pct(m.valor) || "–";
    box.querySelector(".dica").textContent = m.erro === "MENOR" ? "Menor que a MVA original: recusado (não pode ser salvo nem aplicado)." :
      m.erro === "ALIQUOTAS" ? "Percentuais devem ser ≥ 0 e alíquotas menores que 100%." :
      m.valor === null ? "Informe os três percentuais." : "Resultado matemático: confirme a aplicação legal para a operação.";
    // conferência por NF
    var cf = p.querySelector('[data-saida="conferencia"]'); cf.textContent = "";
    if (!r.notas.length) cf.appendChild(CP.el("p", "dica", "Importe um XML ou adicione itens na etapa 1."));
    r.notas.forEach(function (n) {
      var c = CP.el("div", "cp-nf-cartao");
      var cab = CP.el("div", "cp-nf-cab"); cab.appendChild(CP.el("strong", "", "NF " + n.nf)); cab.appendChild(CP.etiqueta(n.st[0], n.st[1]));
      c.appendChild(cab);
      var g = CP.el("dl", "cp-nf-valores");
      [["Itens", String(n.qtd)], ["Valor produtos", reais(n.s.produtos)], ["ICMS próprio", reais(n.s.icmsProp)], ["IPI", reais(n.s.ipi)],
       ["Base ST", reais(n.s.base)], ["ICMS-ST", reais(n.s.st)], ["Total final", reais(n.s.total)]].forEach(function (kv) {
        var d = CP.el("div"); d.appendChild(CP.el("dt", "", kv[0])); d.appendChild(CP.el("dd", "num", kv[1])); g.appendChild(d);
      });
      c.appendChild(g);
      c.appendChild(CP.el("p", "dica sem-margem", n.cont.conf + " conferido(s) · " + n.cont.rev + " a revisar · " + n.cont.prob + " com problema"));
      if (n.avisos.length) {
        var ul = CP.el("ul", "cp-avisos");
        n.avisos.forEach(function (a) { ul.appendChild(CP.el("li", "", a)); });
        c.appendChild(ul);
      }
      cf.appendChild(c);
    });
    if (dialogo(p).open) exibirDialogo(p, r.itens[p._aberto]);
  }

  function linhaXml(tb, rotulo, calc, xml, fmt) {
    var tr = CP.el("tr");
    tr.appendChild(CP.el("td", "", rotulo));
    tr.appendChild(CP.el("td", "num", calc === null || calc === undefined ? "–" : fmt(calc)));
    tr.appendChild(CP.el("td", "num", xml === null || xml === undefined || xml === "" ? "–" : fmt(xml)));
    var td = CP.el("td", "num");
    if (calc !== null && calc !== undefined && xml !== null && xml !== undefined && xml !== "") {
      var dif = R.r2(calc - xml);
      td.appendChild(Math.abs(dif) <= 0.02 ? CP.etiqueta("confere", "ok") : CP.etiqueta(fmt(dif), "aviso"));
    }
    tr.appendChild(td); tb.appendChild(tr);
  }
  function exibirDialogo(p, x) {
    if (!x) return;
    var d = dialogo(p), c = x.c, v = x.v;
    d.querySelector('[data-saida="d_titulo"]').textContent = "Item " + (x.i + 1) + (x.it.desc ? " – " + x.it.desc : "");
    var mv = d.querySelector('[data-saida="d_mva"]');
    mv.classList.toggle("cp-recusado", c.mvaErro === "MENOR");
    mv.textContent = c.mvaErro === "MENOR" ? pct(c.mvaRecusado) : c.mvaErro === "ALIQUOTAS" ? "VERIFICAR ALÍQUOTAS" : (pct(c.mva) || "–");
    d.querySelector('[data-saida="d_mva_dica"]').textContent = c.mvaErro === "MENOR" ? "Menor que a MVA original: recusado, ICMS-ST não calculado." :
      c.mvaOrigem === "informado" ? "MVA ajustado informado à mão." : c.mvaOrigem === "calculado" ? "Calculado pelos três percentuais." : "";
    d.querySelectorAll("[data-f]").forEach(function (f) { f.classList.toggle("cp-invalido", x.invalidos.indexOf(f.dataset.f) >= 0); });
    // comparativo com o XML
    var box = d.querySelector('[data-saida="d_xml_box"]'), tb = d.querySelector('[data-saida="d_xml"] tbody');
    tb.textContent = "";
    box.hidden = !x.it.xml;
    var sug = d.querySelector('[data-saida="d_sugestao"]');
    sug.textContent = "";
    if (x.it.xml) {
      var X = x.it.xml;
      linhaXml(tb, "Base ICMS próprio", c.baseProp, X.bcIcms, reais);
      linhaXml(tb, "ICMS próprio", c.icmsProp, X.vIcms, reais);
      linhaXml(tb, "IPI", c.ipi, X.vIpi, reais);
      linhaXml(tb, "Base ICMS-ST", c.baseST, X.bcSt, reais);
      linhaXml(tb, "ICMS-ST", c.icmsST, X.vSt, reais);
      linhaXml(tb, "MVA (%)", c.mva, X.mva, pct);
      linhaXml(tb, "Alíquota ICMS-ST (%)", v.aliqSt, X.aliqSt, pct);
      linhaXml(tb, "Redução BC-ST (%)", v.redSt, X.redSt, pct);
      if (c.icmsST !== null && X.vSt !== null && X.vSt !== "") sug.textContent = "Diferença: R$ " + reais(Math.max(0, R.r2(c.icmsST - X.vSt)));
    } else sug.textContent = "Sem XML: informe o valor à mão.";
    // memória (fórmulas da aba ICMS-ST)
    var m = [], n = function (k) { return reais(v[k] || 0); };
    m.push("Operação = produtos " + n("valor") + " + frete " + n("frete") + " + seguro " + n("seguro") + " + despesas " + n("despesas") + " − desconto " + n("desconto"));
    if (x.it.freteRateado) m.push("(frete rateado do total da nota pelo valor dos produtos; não estava no item do XML)");
    if (x.it.xml && x.it.xml.grupo) m.push("Grupo de ICMS no XML: " + x.it.xml.grupo);
    if (c.baseProp !== null) m.push("Base ICMS próprio = operação × (1 − " + pct(v.redProp || 0) + ") = " + reais(c.baseProp));
    m.push("ICMS próprio = base × " + (v.aliqProp === null ? "(alíquota não informada)" : pct(v.aliqProp)) + " = " + (c.icmsProp === null ? "–" : reais(c.icmsProp)));
    m.push("IPI = base IPI × alíquota IPI = " + (c.ipi === null ? "–" : reais(c.ipi)));
    if (c.preST !== null) m.push("Operação pré-ST = operação + IPI = " + reais(c.preST));
    if (c.mvaErro === "MENOR") m.push("MVA ajustado = " + pct(c.mvaRecusado) + " < MVA original " + pct(v.mvaSt) + ": RECUSADO (como na planilha).");
    else if (c.mva !== null) m.push("MVA ajustado (" + c.mvaOrigem + ") = " + pct(c.mva));
    if (c.baseST !== null) m.push("Base ICMS-ST = pré-ST × (1 + MVA) × (1 − " + pct(v.redSt || 0) + ") = " + reais(c.baseST));
    if (c.icmsST !== null) m.push("ICMS-ST = ROUND(base ST × " + pct(v.aliqSt) + "; 2) − ICMS próprio = " + reais(c.icmsST));
    if (c.total !== null) m.push("Total final = pré-ST + ICMS-ST = " + reais(c.total));
    if (c.stUnit !== null) m.push("ST unitário = ICMS-ST ÷ quantidade = " + reais(c.stUnit));
    if (c.pendencias.length) m.push("", "Pendências: " + c.pendencias.join("; ") + ".");
    if (x.invalidos.length) m.push("Campos com valor inválido (negativo ou não numérico) foram ignorados.");
    var pre = d.querySelector('[data-saida="d_memoria"]');
    pre.textContent = m.join("\n");
    pre.classList.toggle("calc-erro", c.mvaErro !== "");
  }
  function abrir(p, i) {
    var it = p._estado.itens[i], d = dialogo(p);
    if (!it) return;
    p._aberto = i;
    d.querySelectorAll("[data-f]").forEach(function (f) { f.value = it[f.dataset.f] === undefined ? "" : it[f.dataset.f]; });
    if (!d.open) d.showModal();
    p.dispatchEvent(new Event("change"));
  }

  // ---------------------------------------------------------------- XML da NF-e (validações da macro ImportarXMLNFe_Auditado)
  function filho(pai, nome) {
    if (!pai) return null;
    for (var i = 0; i < pai.children.length; i++) if (pai.children[i].localName === nome) return pai.children[i];
    return null;
  }
  function texto(pai, nome) { var f = filho(pai, nome); return f ? f.textContent.trim() : ""; }
  function numXml(pai, nome) { var t = texto(pai, nome); return t === "" ? null : parseFloat(t); }
  // Ajuste de 01/12/2026 (pedido do usuário): somas em CENTAVOS exatos (a planilha usa Currency; em ponto flutuante a
  // diferença de R$ 0,02 virava 0,0200000001 e bloqueava), tolerância R$ 0,02 como na planilha, frete só no total
  // rateado pelos produtos, XML sem protocolo aceito com aviso. Bloqueia só: não é NF-e 55, XML corrompido, protocolo
  // sem autorização/chave divergente e item repetido no próprio XML.
  var TOLERANCIA_CENT = 2;
  function cent(v) { return v === null || v === undefined ? 0 : Math.round(v * 100); }
  function brCent(c) { return BRL.format(c / 100); }
  function lerXML(conteudo) {
    if (/<!DOCTYPE|<!ENTITY/i.test(conteudo)) throw new Error("XML com DOCTYPE/ENTITY não é aceito.");
    var doc = new DOMParser().parseFromString(conteudo, "application/xml");
    if (doc.getElementsByTagName("parsererror").length) throw new Error("XML inválido ou corrompido.");
    var raiz = doc.documentElement, nfe = null, prot = null, avisos = [];
    if (raiz && raiz.localName === "nfeProc") { nfe = filho(raiz, "NFe"); prot = filho(filho(raiz, "protNFe"), "infProt"); }
    else if (raiz && raiz.localName === "NFe") nfe = raiz;
    var inf = filho(nfe, "infNFe"), ide = filho(inf, "ide");
    if (!inf || !ide) throw new Error("O arquivo não é uma NF-e (esperado nfeProc ou NFe, modelo 55).");
    if (texto(ide, "mod") !== "55") throw new Error("Somente NF-e modelo 55.");
    var chaveId = (inf.getAttribute("Id") || "").replace(/^NFe/, "");
    var chave = prot && texto(prot, "chNFe") ? texto(prot, "chNFe") : chaveId;
    if (prot) {
      if (texto(prot, "cStat") !== "100") throw new Error("NF-e sem autorização (cStat " + (texto(prot, "cStat") || "ausente") + ").");
      if (chaveId && chave !== chaveId) throw new Error("Chave do protocolo diferente da chave da NF-e.");
    } else avisos.push("XML sem protocolo de autorização: confira se a NF-e foi autorizada.");
    var nf = texto(ide, "nNF"), emit = filho(inf, "emit"), dest = filho(inf, "dest");
    var uf = texto(filho(dest, "enderDest"), "UF");
    var emitente = texto(emit, "xNome");
    if (!/^\d{44}$/.test(chave) || !nf) throw new Error("NF-e sem chave de acesso válida (44 dígitos) ou sem número.");
    var data = (texto(ide, "dhEmi") || texto(ide, "dEmi")).slice(0, 10);
    var itens = [], vistos = {}, soma = { vProd: 0, vFrete: 0, vSeg: 0, vOutro: 0, vDesc: 0 };
    for (var i = 0; i < inf.children.length; i++) {
      var det = inf.children[i];
      if (det.localName !== "det") continue;
      var nItem = det.getAttribute("nItem") || "";
      if (!nItem || vistos[nItem]) throw new Error("Número do item ausente ou repetido no XML (item " + (nItem || "?") + ").");
      vistos[nItem] = 1;
      var prod = filho(det, "prod"), imp = filho(det, "imposto");
      // qualquer grupo de ICMS (ICMS00 ... ICMS90, ICMSSN101 ... ICMSSN900): o primeiro filho de <ICMS>
      var grpIcms = filho(imp, "ICMS"), icms = grpIcms && grpIcms.children.length ? grpIcms.children[0] : null;
      var ipiTrib = filho(filho(imp, "IPI"), "IPITrib");
      var vProd = numXml(prod, "vProd");
      if (vProd === null || isNaN(vProd)) throw new Error("Item " + nItem + " sem valor do produto (vProd).");
      Object.keys(soma).forEach(function (k) { soma[k] += cent(numXml(prod, k)); });
      var it = novoItem();
      it.data = data; it.nf = nf; it.chave = chave; it.emitente = emitente; it.nItem = nItem;
      it.desc = texto(prod, "xProd"); it.ncm = texto(prod, "NCM"); it.cest = texto(prod, "CEST"); it.cfop = texto(prod, "CFOP");
      it.cst = icms ? (texto(icms, "CST") || texto(icms, "CSOSN")) : ""; it.uf = uf;
      it.qtd = txtNum(numXml(prod, "qCom")); it.valor = txtMoeda(vProd); it.frete = txtMoeda(numXml(prod, "vFrete"));
      it.seguro = txtMoeda(numXml(prod, "vSeg")); it.despesas = txtMoeda(numXml(prod, "vOutro")); it.desconto = txtMoeda(numXml(prod, "vDesc"));
      it.aliqProp = txtNum(icms ? numXml(icms, "pICMS") : null); it.redProp = txtNum(icms ? numXml(icms, "pRedBC") : null);
      it.baseIpi = txtMoeda(ipiTrib ? numXml(ipiTrib, "vBC") : null); it.aliqIpi = txtNum(ipiTrib ? numXml(ipiTrib, "pIPI") : null);
      it.redSt = txtNum(icms ? numXml(icms, "pRedBCST") : null); it.aliqSt = txtNum(icms ? numXml(icms, "pICMSST") : null);
      it.xml = { cProd: texto(prod, "cProd"), vUn: numXml(prod, "vUnCom"), grupo: icms ? icms.localName : "",
                 bcIcms: icms ? numXml(icms, "vBC") : null, vIcms: icms ? numXml(icms, "vICMS") : null,
                 bcSt: icms ? numXml(icms, "vBCST") : null, vSt: icms ? numXml(icms, "vICMSST") : null,
                 mva: icms ? numXml(icms, "pMVAST") : null, aliqSt: icms ? numXml(icms, "pICMSST") : null,
                 redSt: icms ? numXml(icms, "pRedBCST") : null, vIpi: ipiTrib ? numXml(ipiTrib, "vIPI") : null,
                 vProd: vProd, vFrete: numXml(prod, "vFrete") };
      itens.push(it);
    }
    if (!itens.length) throw new Error("XML sem itens (det).");
    // conferência com o total da nota (ICMSTot), em centavos
    var tot = filho(filho(inf, "total"), "ICMSTot");
    var nomes = { vProd: "produtos", vFrete: "frete", vSeg: "seguro", vOutro: "outras despesas", vDesc: "desconto" };
    Object.keys(soma).forEach(function (k) {
      if (!texto(tot, k)) return;
      var total = cent(numXml(tot, k)), dif = total - soma[k];
      if (k === "vFrete" && soma[k] === 0 && total > 0) {   // frete só no total: rateio pelo valor dos produtos
        var base = soma.vProd, usado = 0;
        itens.forEach(function (it, j) {
          var parte = j === itens.length - 1 ? total - usado : Math.round(total * cent(it.xml.vProd) / base);
          usado += parte; it.frete = txtMoeda(parte / 100); it.freteRateado = true;
        });
        avisos.push("Frete de R$ " + brCent(total) + " só no total da nota: rateado pelo valor dos produtos (centavos no último item).");
      } else if (Math.abs(dif) > TOLERANCIA_CENT) {
        avisos.push("Soma de " + nomes[k] + " dos itens (R$ " + brCent(soma[k]) + ") difere do total da nota (R$ " + brCent(total) + "): confira.");
      } else if (dif !== 0) {
        avisos.push("Soma de " + nomes[k] + " dos itens difere R$ " + brCent(Math.abs(dif)) + " do total da nota (arredondamento do emissor; valores do XML mantidos).");
      }
    });
    itens.forEach(function (it) { it.avisosNf = avisos.slice(); });
    return { chave: chave, nf: nf, emitente: emitente, itens: itens, avisos: avisos };
  }
  function importar(p, arquivos) {
    var status = p.querySelector(".cp-status"), msgs = [], pend = arquivos.length;
    if (!pend) return;
    Array.prototype.forEach.call(arquivos, function (f) {
      var rd = new FileReader();
      rd.onload = function () {
        try {
          var r = lerXML(String(rd.result)), e = p._estado, novos = 0, repetidos = 0;
          r.itens.forEach(function (it) {
            var ja = e.itens.some(function (x) { return x.chave === it.chave && x.nItem === it.nItem; });
            if (ja) repetidos++; else { e.itens.push(it); novos++; }
          });
          msgs.push("NF " + r.nf + ": " + novos + " item(ns) importado(s)" + (repetidos ? ", " + repetidos + " já importado(s) e ignorado(s)" : "") + "." + (r.avisos.length && novos ? " Aviso: " + r.avisos.join(" ") : ""));
        } catch (err) { msgs.push(f.name + ": " + err.message); }
        pend--;
        if (!pend) { p.dispatchEvent(new Event("change")); status.textContent = msgs.join(" "); }
      };
      rd.onerror = function () { msgs.push(f.name + ": não foi possível ler o arquivo."); pend--; if (!pend) status.textContent = msgs.join(" "); };
      rd.readAsText(f);
    });
  }

  // ---------------------------------------------------------------- histórico de MVA (no sistema)
  function historico(p, busca) {
    fetch(p.dataset.urlHistorico + "?busca=" + encodeURIComponent(busca || ""), { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (j) { mostrarHistorico(p, j.itens || []); })
      .catch(function () { /* sem conexão: a tabela fica como está */ });
  }
  function mostrarHistorico(p, itens) {
    var tb = p.querySelector('[data-saida="historico"] tbody'); tb.textContent = "";
    if (!itens.length) { var tr0 = CP.el("tr"), td0 = CP.el("td", "dica", "Nenhum cálculo no histórico."); td0.colSpan = 8; tr0.appendChild(td0); tb.appendChild(tr0); }
    itens.forEach(function (h) {
      var tr = CP.el("tr");
      [dataBr(h.criado_em.slice(0, 10)), h.descricao, pct(+h.mva_st), pct(+h.aliq_inter), pct(+h.aliq_interna), pct(+h.mva_ajustada), h.criado_por]
        .forEach(function (t, i) { tr.appendChild(CP.el("td", i >= 2 && i <= 5 ? "num" : "", t)); });
      var td = CP.el("td", "nao-imprimir"), b = CP.el("button", "botao secundario botao-pequeno", "Usar");
      b.type = "button"; b.dataset.acao = "mva-usar"; b.dataset.h = JSON.stringify(h);
      td.appendChild(b); tr.appendChild(td); tb.appendChild(tr);
    });
  }
  function salvarHistorico(p, dados, depois) {
    var f = new FormData(); f.append("csrf", p.dataset.csrf); f.append("dados", JSON.stringify(dados));
    var status = p.querySelector(".cp-status");
    fetch(p.dataset.urlHistoricoSalvar, { method: "POST", credentials: "same-origin", body: f })
      .then(function (r) { return r.json(); })
      .then(function (j) {
        if (j.erros) { status.textContent = j.erros.join(" "); return; }
        mostrarHistorico(p, j.itens || []); status.textContent = "Cálculo gravado no histórico de MVA."; if (depois) depois();
      })
      .catch(function () { status.textContent = "Falha ao gravar o histórico (sessão expirada ou sem conexão)."; });
  }

  // ---------------------------------------------------------------- exemplo, resumo e Excel
  function exemplo() {
    var a = novoItem(), b = novoItem(), c = novoItem();
    a.nf = "1001"; a.desc = "Produto exemplo A"; a.ncm = "00000000"; a.cfop = "6403"; a.cst = "10"; a.uf = "MG"; a.qtd = "10";
    a.valor = "1000,00"; a.aliqProp = "12"; a.mvaSt = "45"; a.aliqInter = "12"; a.aliqInterna = "18"; a.aliqSt = "18";
    b.nf = "1001"; b.desc = "Produto exemplo B"; b.ncm = "00000000"; b.cfop = "6403"; b.cst = "10"; b.uf = "MG"; b.qtd = "5";
    b.valor = "500,00"; b.frete = "20,00"; b.baseIpi = "520,00"; b.aliqIpi = "10"; b.aliqProp = "4"; b.mvaAj = "69,76"; b.aliqSt = "18";
    b.conferencia = "CONFERIDO";
    c.nf = "1002"; c.desc = "Produto exemplo C (MVA recusado)"; c.ncm = "00000000"; c.cfop = "6403"; c.cst = "10"; c.uf = "SP"; c.qtd = "2";
    c.valor = "300,00"; c.aliqProp = "18"; c.mvaSt = "45"; c.aliqInter = "18"; c.aliqInterna = "4"; c.aliqSt = "18";
    return { itens: [a, b, c], mva: { desc: "Exemplo", mva: "45", inter: "4", interna: "18" } };
  }
  function resumo(r) {
    var l = ["ICMS-ST por NF", "Total produtos: R$ " + reais(r.tot.produtos), "Base de cálculo ST: R$ " + reais(r.tot.base),
             "Total ICMS-ST: R$ " + reais(r.tot.st), "ST a recolher: R$ " + reais(r.tot.recolher), "Total final NF: R$ " + reais(r.tot.total), ""];
    r.notas.forEach(function (n) {
      l.push("NF " + n.nf + (n.emitente ? " (" + n.emitente + ")" : "") + ": " + n.qtd + " itens, base ST R$ " + reais(n.s.base) +
             ", ICMS-ST R$ " + reais(n.s.st) + ", total R$ " + reais(n.s.total) + " – " + n.st[0]);
    });
    l.push("", "Itens:");
    r.itens.forEach(function (x, i) {
      l.push((i + 1) + ". " + (x.it.desc || "(sem descrição)") + " | MVA " + (x.c.mvaErro === "MENOR" ? pct(x.c.mvaRecusado) + " RECUSADO" : pct(x.c.mva)) +
             " | base ST R$ " + reais(x.c.baseST) + " | ICMS-ST R$ " + reais(x.c.icmsST) + " | " + x.sit[0]);
    });
    return l.join("\n");
  }
  function excel(r) {
    var dest = { "Conferido": "ok", "Conferida": "ok", "confere": "ok", "Pendente": "neutro", "Revisar": "aviso", "Incompleto": "aviso",
                 "Valor inválido": "aviso", "MVA recusado": "erro", "Verificar alíquotas": "erro", "Itens com problema": "erro" };
    var col = ["Nº", "NF", "Chave NF-e", "Data", "Descrição", "NCM", "CEST", "CFOP", "CST/CSOSN", "UF", "Quantidade",
               "Valor produtos", "Frete", "Seguro", "Despesas", "Desconto", "Alíq. ICMS próprio %", "Red. BC próprio %",
               "Base IPI", "Alíq. IPI %", "MVA ST %", "Alíq. interestadual %", "Alíq. interna %", "MVA ajustado %",
               "Red. BC ST %", "Alíq. ICMS-ST %", "Base ICMS próprio", "ICMS próprio", "IPI", "Operação pré-ST",
               "Base ICMS-ST", "ICMS-ST", "Total final", "ST unitário", "ST a recolher", "Situação", "Conferência fiscal",
               "Método", "Fundamento legal", "Justificativa", "Fonte legal", "FEM %", "Inclusão ICMS na base"];
    var linhas = r.itens.map(function (x, i) {
      var v = x.v, c = x.c, it = x.it;
      return [i + 1, it.nf, it.chave || "", dataBr(it.data), it.desc, it.ncm, it.cest, it.cfop, it.cst, it.uf, txtNum(v.qtd),
              reais(v.valor), reais(v.frete), reais(v.seguro), reais(v.despesas), reais(v.desconto), pct(v.aliqProp), pct(v.redProp),
              reais(v.baseIpi), pct(v.aliqIpi), pct(v.mvaSt), pct(v.aliqInter), pct(v.aliqInterna),
              c.mvaErro === "MENOR" ? pct(c.mvaRecusado) + " (recusado)" : pct(c.mva), pct(v.redSt), pct(v.aliqSt),
              reais(c.baseProp), reais(c.icmsProp), reais(c.ipi), reais(c.preST), reais(c.baseST), reais(c.icmsST), reais(c.total),
              reais(c.stUnit), reais(v.recolher), x.sit[0], it.conferencia, it.metodo, it.fundamento, it.justificativa, it.fonte,
              pct(v.fem), it.inclusao];
    });
    var comp = [];
    r.itens.forEach(function (x, i) {
      var X = x.it.xml; if (!X) return;
      [["Base ICMS próprio", x.c.baseProp, X.bcIcms], ["ICMS próprio", x.c.icmsProp, X.vIcms], ["IPI", x.c.ipi, X.vIpi],
       ["Base ICMS-ST", x.c.baseST, X.bcSt], ["ICMS-ST", x.c.icmsST, X.vSt]].forEach(function (k) {
        var ok = k[1] !== null && k[2] !== null && Math.abs(R.r2(k[1] - k[2])) <= 0.02;
        comp.push([i + 1, x.it.nf, x.it.desc, k[0], reais(k[1]), reais(k[2]),
                   k[1] === null || k[2] === null ? "" : (ok ? "confere" : reais(R.r2(k[1] - k[2])))]);
      });
    });
    var abas = [
      { nome: "Resumo", titulo: "ICMS-ST por NF – resumo", colunas: ["Indicador", "Valor (R$)"],
        linhas: [["Total produtos", reais(r.tot.produtos)], ["Base de cálculo ST", reais(r.tot.base)], ["Total ICMS-ST", reais(r.tot.st)],
                 ["ST a recolher", reais(r.tot.recolher)], ["Total final NF", reais(r.tot.total)]] },
      { nome: "Itens", titulo: "Itens e memória de cálculo", colunas: col, linhas: linhas, destaques: dest },
      { nome: "Conferência NF", titulo: "Conferência por NF", destaques: dest,
        colunas: ["NF", "Emitente", "Chave", "Itens", "Valor produtos", "ICMS próprio", "IPI", "Base ST", "ICMS-ST", "Total final", "Situação", "Avisos do XML"],
        linhas: r.notas.map(function (n) { return [n.nf, n.emitente, n.chave, n.qtd, reais(n.s.produtos), reais(n.s.icmsProp), reais(n.s.ipi),
                                                    reais(n.s.base), reais(n.s.st), reais(n.s.total), n.st[0], n.avisos.join(" | ")]; }) }
    ];
    if (comp.length) abas.push({ nome: "Comparativo XML", titulo: "Calculado × destacado no XML", destaques: dest,
                                 colunas: ["Nº", "NF", "Descrição", "Campo", "Calculado", "No XML", "Diferença"], linhas: comp });
    var nfs = r.notas.map(function (n) { return n.nf; }).slice(0, 3).join("-");
    return { titulo: "ICMS-ST por NF", arquivo: "ICMS-ST_NF_" + (nfs || "itens"), abas: abas };
  }

  // ---------------------------------------------------------------- ações próprias
  function novaLinha(p) {
    p._estado.itens.push(novoItem());
    setTimeout(function () { abrir(p, p._estado.itens.length - 1); }, 0);
  }
  function ligar(p) {
    var arquivo = p.querySelector("[data-xml]");
    arquivo.addEventListener("change", function () { var fs = arquivo.files; importar(p, fs); arquivo.value = ""; });
    var tbusca = null;
    p.querySelector("[data-busca-historico]").addEventListener("input", function (ev) {
      ev.stopPropagation();
      clearTimeout(tbusca); var v = ev.target.value; tbusca = setTimeout(function () { historico(p, v); }, 300);
    });
    var d = dialogo(p);
    d.addEventListener("close", function () { p._aberto = null; });
    p.addEventListener("click", function (ev) {
      var b = ev.target.closest("[data-acao]");
      if (!b || !p.contains(b)) return;
      var acao = b.dataset.acao, idx = b.closest("tr") ? +b.closest("tr").dataset.idx : null;
      if (acao === "importar") arquivo.click();
      else if (acao === "detalhes") abrir(p, idx);
      else if (acao === "fechar") d.close();
      else if (acao === "remover-item") {
        var it = p._estado.itens[idx];
        if (!window.confirm("Remover o item " + (idx + 1) + (it.desc ? " (" + it.desc + ")" : "") + "?")) return;
        p._estado.itens.splice(idx, 1); p.dispatchEvent(new Event("change"));
      } else if (acao === "sugerir-recolher") {
        var x = p._ultimo.r.itens[p._aberto];
        if (!x || !x.it.xml || x.c.icmsST === null || x.it.xml.vSt === null) return;
        var campo = d.querySelector('[data-f="recolher"]');
        campo.value = txtNum(Math.max(0, R.r2(x.c.icmsST - x.it.xml.vSt)).toFixed(2));
        p.dispatchEvent(new Event("change"));
      } else if (acao === "mva-salvar" || acao === "mva-aplicar") {
        var q = p._estado.mva, m = p._ultimo.r.mvaRapido;
        var status = p.querySelector(".cp-status");
        if (m.erro === "MENOR") { status.textContent = "MVA ajustado menor que a MVA original: recusado."; return; }
        if (m.erro || m.valor === null) { status.textContent = "Verificar alíquotas."; return; }
        var alvo = acao === "mva-aplicar" ? +p.querySelector('[data-saida="q_item"]').value : null;
        if (acao === "mva-aplicar" && (isNaN(alvo) || !p._estado.itens[alvo])) { status.textContent = "Escolha o item."; return; }
        var desc = (q.desc || "").trim() || (alvo !== null ? p._estado.itens[alvo].desc : "");
        if (!desc) { status.textContent = "Informe a descrição do item para gravar no histórico."; return; }
        salvarHistorico(p, { descricao: desc, item: alvo !== null ? String(alvo + 1) : "", mva_st: lerNum(q.mva),
                             aliq_inter: lerNum(q.inter), aliq_interna: lerNum(q.interna) }, function () {
          if (alvo === null) return;
          var it2 = p._estado.itens[alvo];
          it2.mvaSt = q.mva; it2.aliqInter = q.inter; it2.aliqInterna = q.interna; it2.mvaAj = "";
          p.dispatchEvent(new Event("change"));
          status.textContent = "MVA aplicado ao item " + (alvo + 1) + " e gravado no histórico.";
        });
      } else if (acao === "mva-usar") {
        var h = JSON.parse(b.dataset.h);
        p.querySelector('[data-f="q_desc"]').value = h.descricao;
        p.querySelector('[data-f="q_mva"]').value = txtNum(+h.mva_st);
        p.querySelector('[data-f="q_inter"]').value = txtNum(+h.aliq_inter);
        p.querySelector('[data-f="q_interna"]').value = txtNum(+h.aliq_interna);
        p.dispatchEvent(new Event("change"));
        p.querySelector('[data-f="q_mva"]').scrollIntoView({ block: "center" });
      }
    });
    historico(p, "");
  }

  CP.registrar("stnf", { ler: ler, calcular: calcular, exibir: exibir, vazio: vazio, exemplo: exemplo, aplicar: aplicar,
                         temDados: temDados, resumo: resumo, excel: excel, novaLinha: novaLinha, ligar: ligar });
})();
