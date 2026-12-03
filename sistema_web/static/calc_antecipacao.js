/* Antecipação (Fiscal, 03/12/2026) – conversão da Calculadora_Antecipacao_500_itens.xlsm ("Memória de antecipação")
   no padrão das calculadoras "de planilha" (calc_planilha.js), com o mesmo fluxo da ICMS-ST por NF (calc_icmsst.js).
   Fórmulas em antecipacao_regras.js (testadas em tests/test_antecipacao_regras.py). Itens e notas ficam só neste
   navegador (rascunho por usuário); nada é gravado no sistema além do Excel pedido pela pessoa.
   Decisões do usuário (03/12/2026): alíquota interna digitada item a item (na linha da lista ou no detalhe), sem
   preenchimento em lote; campos herdados da ICMS-ST que não entram em conta nenhuma (redução BC ST, alíquota ICMS-ST,
   ST a recolher, Status, Fundamento legal) ficam fora: o ICMS-ST destacado no XML aparece só no comparativo. */
(function () {
  "use strict";
  var CP = window.CalcPlanilha, R = window.AntecipacaoRegras;
  if (!CP || !R) return;
  var LISTA = "aitens";
  var BRL = new Intl.NumberFormat("pt-BR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  var CAMPOS = ["data", "nf", "desc", "ncm", "cest", "cfop", "cst", "uf", "qtd", "valor", "frete", "seguro", "despesas",
                "desconto", "aliqInter", "redProp", "baseIpi", "aliqIpi", "aliqInterna", "fem", "inclusao", "conferencia",
                "justificativa", "fonte"];
  var NUMERICOS = ["qtd", "valor", "frete", "seguro", "despesas", "desconto", "aliqInter", "redProp", "baseIpi", "aliqIpi",
                   "aliqInterna", "fem"];
  var PERCENTUAIS = ["aliqInter", "redProp", "aliqIpi", "aliqInterna", "fem"];   // planilha: entre 0% e 100%

  function reais(v) { return v === null || v === undefined ? "" : BRL.format(R.r2(v)); }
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
  function dataBr(iso) { return iso ? iso.slice(8, 10) + "/" + iso.slice(5, 7) + "/" + iso.slice(0, 4) : ""; }
  function novoItem() {
    var it = { xml: null };
    CAMPOS.forEach(function (c) { it[c] = ""; });
    it.conferencia = "PENDENTE"; it.inclusao = "Não";   // data de entrada: digitada (a importação não grava, como na planilha)
    return it;
  }

  // ---------------------------------------------------------------- cálculo
  function numerico(it) {
    var o = {}, invalidos = [];
    NUMERICOS.forEach(function (c) {
      var v = lerNum(it[c]);
      if (typeof v === "number" && isNaN(v)) { invalidos.push(c); v = null; }
      else if (v !== null && (v < 0 || (PERCENTUAIS.indexOf(c) >= 0 && v > 100))) { invalidos.push(c); v = null; }
      o[c] = v;
    });
    return { valores: o, invalidos: invalidos };
  }
  function situacao(it, c, invalidos) {
    if (c.erro === "INTERNA") return ["Verificar alíquota interna", "erro"];
    if (invalidos.length) return ["Valor inválido", "aviso"];
    if (c.diferencial === null) return ["Incompleto", "aviso"];
    if (it.conferencia === "CONFERIDO") return ["Conferido", "ok"];
    if (it.conferencia === "REVISAR") return ["Revisar", "aviso"];
    return ["Pendente", "neutro"];
  }
  function calcular(e) {
    // totais = SUBTOTAL da planilha (soma dos valores cheios), exibidos com 2 casas
    var tot = { produtos: 0, base: 0, diferencial: 0, total: 0, icmsInter: 0, icmsDestino: 0 };
    var itens = e.itens.map(function (it, i) {
      var n = numerico(it), c = R.item(n.valores);
      tot.produtos += n.valores.valor || 0; tot.base += c.base || 0; tot.diferencial += c.diferencial || 0;
      tot.total += c.total || 0; tot.icmsInter += c.icmsInter || 0; tot.icmsDestino += c.icmsDestino || 0;
      return { i: i, it: it, v: n.valores, invalidos: n.invalidos, c: c, sit: situacao(it, c, n.invalidos) };
    });
    Object.keys(tot).forEach(function (k) { tot[k] = R.r2(tot[k]); });
    // conferência por NF (aba Conferência NF: ROUND(SUMIF(...); 2) por número da nota)
    var porNf = {}, ordem = [];
    itens.forEach(function (x) {
      var k = (x.it.chave || "") + "|" + (x.it.nf || "(sem número)");
      if (!porNf[k]) { porNf[k] = { nf: x.it.nf || "(sem número)", chave: x.it.chave || "", emitente: x.it.emitente || "", itens: [],
                                    avisos: x.it.avisosNf || [] }; ordem.push(k); }
      porNf[k].itens.push(x);
    });
    var notas = ordem.map(function (k) {
      var g = porNf[k], s = { produtos: 0, icmsInter: 0, ipi: 0, base: 0, diferencial: 0, total: 0 }, cont = { conf: 0, rev: 0, prob: 0 };
      g.itens.forEach(function (x) {
        s.produtos += x.v.valor || 0; s.icmsInter += x.c.icmsInter || 0; s.ipi += x.c.ipi || 0;
        s.base += x.c.base || 0; s.diferencial += x.c.diferencial || 0; s.total += x.c.total || 0;
        if (x.sit[1] === "erro" || x.sit[0] === "Incompleto" || x.sit[0] === "Valor inválido") cont.prob++;
        else if (x.it.conferencia === "CONFERIDO") cont.conf++;
        else if (x.it.conferencia === "REVISAR") cont.rev++;
      });
      Object.keys(s).forEach(function (k2) { s[k2] = R.r2(s[k2]); });
      var st = cont.prob ? ["Itens com problema", "erro"] : cont.rev ? ["Revisar", "aviso"] :
        cont.conf === g.itens.length ? ["Conferida", "ok"] : ["Pendente", "neutro"];
      return { nf: g.nf, chave: g.chave, emitente: g.emitente, qtd: g.itens.length, s: s, cont: cont, st: st, avisos: g.avisos };
    });
    return { itens: itens, tot: tot, notas: notas };
  }

  // ---------------------------------------------------------------- estado <-> tela
  function dialogo(p) { return p.querySelector("[data-dialogo]"); }
  function corpoLista(p) { return p.querySelector('table[data-lista="' + LISTA + '"] tbody'); }
  function ler(p) {
    var e = p._estado || vazio();
    // alíquota interna digitada na própria linha da lista (como a coluna AH da planilha)
    corpoLista(p).querySelectorAll("[data-interna]").forEach(function (f) {
      var it = e.itens[+f.closest("tr").dataset.idx];
      if (it) it.aliqInterna = f.value;
    });
    var d = dialogo(p);
    if (d.open && e.itens[p._aberto]) {
      var it = e.itens[p._aberto];
      d.querySelectorAll("[data-f]").forEach(function (f) { it[f.dataset.f] = f.value; });
    }
    p._estado = e;
    return e;
  }
  function vazio() { return { itens: [] }; }
  function aplicar(p, e) {
    p._estado = { itens: (e.itens || []).map(function (it) { var n = novoItem(); for (var k in it) n[k] = it[k]; return n; }) };
    corpoLista(p).textContent = "";   // a lista é refeita no exibir com os itens novos
    var d = dialogo(p); if (d.open) d.close();
  }
  function temDados(p) { return !!(p._estado && p._estado.itens.length); }

  function preencherLinha(tr, x, i) {
    var set = function (k, t) { tr.querySelector('[data-c="' + k + '"]').textContent = t; };
    tr.dataset.idx = i;
    set("n", String(i + 1)); set("nf", x.it.nf || ""); set("desc", x.it.desc || "(sem descrição)"); set("cst", x.it.cst || "");
    set("valor", reais(x.v.valor)); set("inter", pct(x.v.aliqInter)); set("base", reais(x.c.base));
    set("dif", reais(x.c.diferencial));
    var campo = tr.querySelector("[data-interna]");
    if (document.activeElement !== campo) campo.value = x.it.aliqInterna || "";
    campo.classList.toggle("cp-invalido", x.invalidos.indexOf("aliqInterna") >= 0 || x.c.erro === "INTERNA");
    campo.setAttribute("aria-label", "Alíquota interna do item " + (i + 1));
    CP.preencher(tr.querySelector('[data-c="sit"]'), CP.etiqueta(x.sit[0], x.sit[1]));
  }
  function exibir(p, r) {
    [["produtos", r.tot.produtos], ["base", r.tot.base], ["diferencial", r.tot.diferencial], ["total", r.tot.total]]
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
    // itens: refaz a lista só quando muda a quantidade (assim o campo de alíquota interna não perde o foco)
    var tb = corpoLista(p), modelo = document.getElementById("cp-modelo-" + LISTA);
    if (tb.children.length !== r.itens.length) {
      tb.textContent = "";
      r.itens.forEach(function () { tb.appendChild(modelo.content.cloneNode(true)); });
    }
    r.itens.forEach(function (x, i) { preencherLinha(tb.children[i], x, i); });
    CP.atualizarVazio(p, LISTA);
    // conferência por NF
    var cf = p.querySelector('[data-saida="conferencia"]'); cf.textContent = "";
    if (!r.notas.length) cf.appendChild(CP.el("p", "dica", "Importe um XML ou adicione itens na etapa 1."));
    r.notas.forEach(function (n) {
      var c = CP.el("div", "cp-nf-cartao");
      var cab = CP.el("div", "cp-nf-cab"); cab.appendChild(CP.el("strong", "", "NF " + n.nf)); cab.appendChild(CP.etiqueta(n.st[0], n.st[1]));
      c.appendChild(cab);
      var g = CP.el("dl", "cp-nf-valores");
      [["Itens", String(n.qtd)], ["Valor produtos", reais(n.s.produtos)], ["ICMS interestadual", reais(n.s.icmsInter)], ["IPI", reais(n.s.ipi)],
       ["Base recomposta", reais(n.s.base)], ["Diferencial", reais(n.s.diferencial)], ["Total final", reais(n.s.total)]].forEach(function (kv) {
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
  function comparativo(x) {   // [rótulo, calculado, no XML, formato]; ICMS-ST do XML só informativo (sem cálculo aqui)
    var X = x.it.xml, l = [];
    if (!X) return l;
    l.push(["Base ICMS (valor dos produtos)", x.v.valor, X.bcIcms, reais], ["ICMS interestadual", x.c.icmsInter, X.vIcms, reais]);
    if (x.c.ipi !== null || (X.vIpi !== null && X.vIpi !== undefined)) l.push(["IPI", x.c.ipi, X.vIpi, reais]);
    [["Base ICMS-ST (destacada no XML)", X.bcSt, reais], ["ICMS-ST (destacado no XML)", X.vSt, reais], ["MVA (XML)", X.mva, pct],
     ["Alíquota ICMS-ST (XML)", X.aliqSt, pct], ["Redução BC-ST (XML)", X.redSt, pct]].forEach(function (k) {
      if (k[1] !== null && k[1] !== undefined) l.push([k[0], null, k[1], k[2]]);
    });
    return l;
  }
  function exibirDialogo(p, x) {
    if (!x) return;
    var d = dialogo(p), c = x.c, v = x.v;
    d.querySelector('[data-saida="d_titulo"]').textContent = "Item " + (x.i + 1) + (x.it.desc ? " – " + x.it.desc : "");
    d.querySelectorAll("[data-f]").forEach(function (f) {
      f.classList.toggle("cp-invalido", x.invalidos.indexOf(f.dataset.f) >= 0 || (f.dataset.f === "aliqInterna" && c.erro === "INTERNA"));
    });
    var box = d.querySelector('[data-saida="d_xml_box"]'), tb = d.querySelector('[data-saida="d_xml"] tbody');
    tb.textContent = "";
    box.hidden = !x.it.xml;
    comparativo(x).forEach(function (k) { linhaXml(tb, k[0], k[1], k[2], k[3]); });
    // memória (fórmulas W:AD da aba ICMS-ST da planilha)
    var m = [], n = function (k) { return reais(v[k] || 0); };
    if (x.it.xml && x.it.xml.grupo) m.push("Grupo de ICMS no XML: " + x.it.xml.grupo);
    m.push("ICMS interestadual = valor " + n("valor") + " × " + (v.aliqInter === null ? "(alíquota não informada)" : pct(v.aliqInter)) +
           " = " + (c.icmsInter === null ? "–" : reais(c.icmsInter)));
    if (c.base !== null) m.push("Base recomposta = (valor − ICMS interestadual) ÷ (1 − " + pct(v.aliqInterna) + ") = " + reais(c.base));
    else m.push("Base recomposta = (valor − valor × interestadual) ÷ (1 − interna) = –");
    if (c.icmsDestino !== null) m.push("ICMS destino = base recomposta × " + pct(v.aliqInterna) + " = " + reais(c.icmsDestino));
    if (c.diferencial !== null) m.push("Diferencial = ICMS destino − ICMS interestadual = " + reais(c.diferencial));
    m.push("IPI = ROUND(base IPI × alíquota IPI; 2) = " + (c.ipi === null ? "–" : reais(c.ipi)));
    if (c.preST !== null) m.push("Operação pré-ST = ROUND(produtos " + n("valor") + " + frete " + n("frete") + " + seguro " + n("seguro") +
                                 " + despesas " + n("despesas") + " − desconto " + n("desconto") + " + IPI; 2) = " + reais(c.preST));
    if (x.it.freteRateado) m.push("(frete rateado do total da nota pelo valor dos produtos; não estava no item do XML)");
    if (c.total !== null) m.push("Total final = ROUND(pré-ST + diferencial; 2) = " + reais(c.total));
    if (c.unitario !== null) m.push("Diferencial unitário = diferencial ÷ quantidade = " + reais(c.unitario));
    m.push("Etapas sem arredondamento (como a planilha): os valores aparecem com 2 casas.");
    if (x.it.xml && x.it.xml.vSt !== null && x.it.xml.vSt !== undefined && x.it.xml.vSt > 0)
      m.push("O XML traz ICMS-ST destacado de R$ " + reais(x.it.xml.vSt) + " (veja o comparativo).");
    if (c.pendencias.length) m.push("", "Pendências: " + c.pendencias.join("; ") + ".");
    if (x.invalidos.length) m.push("Campos com valor inválido (negativo, percentual acima de 100% ou não numérico) foram ignorados.");
    var pre = d.querySelector('[data-saida="d_memoria"]');
    pre.textContent = m.join("\n");
    pre.classList.toggle("calc-erro", c.erro !== "");
  }
  function abrir(p, i) {
    var it = p._estado.itens[i], d = dialogo(p);
    if (!it) return;
    p._aberto = i;
    d.querySelectorAll("[data-f]").forEach(function (f) { f.value = it[f.dataset.f] === undefined ? "" : it[f.dataset.f]; });
    if (!d.open) d.showModal();
    p.dispatchEvent(new Event("change"));
  }

  // ---------------------------------------------------------------- XML da NF-e
  // Mesma macro da ICMS-ST por NF (ImportarXMLNFe_Acumulativo) e as mesmas regras ajustadas lá em 01/12/2026 (pedido do
  // usuário): somas em CENTAVOS exatos, tolerância R$ 0,02, frete só no total rateado pelos produtos, raiz nfeProc ou
  // NFe (sem protocolo = aviso), qualquer grupo ICMS. Bloqueia só: não é NF-e 55, XML corrompido, protocolo sem
  // autorização/chave divergente e item repetido no próprio XML.
  function filho(pai, nome) {
    if (!pai) return null;
    for (var i = 0; i < pai.children.length; i++) if (pai.children[i].localName === nome) return pai.children[i];
    return null;
  }
  function texto(pai, nome) { var f = filho(pai, nome); return f ? f.textContent.trim() : ""; }
  function numXml(pai, nome) { var t = texto(pai, nome); return t === "" ? null : parseFloat(t); }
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
    var uf = texto(filho(dest, "enderDest"), "UF"), emitente = texto(emit, "xNome");
    if (!/^\d{44}$/.test(chave) || !nf) throw new Error("NF-e sem chave de acesso válida (44 dígitos) ou sem número.");
    var itens = [], vistos = {}, soma = { vProd: 0, vFrete: 0, vSeg: 0, vOutro: 0, vDesc: 0 };
    for (var i = 0; i < inf.children.length; i++) {
      var det = inf.children[i];
      if (det.localName !== "det") continue;
      var nItem = det.getAttribute("nItem") || "";
      if (!nItem || vistos[nItem]) throw new Error("Número do item ausente ou repetido no XML (item " + (nItem || "?") + ").");
      vistos[nItem] = 1;
      var prod = filho(det, "prod"), imp = filho(det, "imposto");
      var grpIcms = filho(imp, "ICMS"), icms = grpIcms && grpIcms.children.length ? grpIcms.children[0] : null;
      var ipiTrib = filho(filho(imp, "IPI"), "IPITrib");
      var vProd = numXml(prod, "vProd");
      if (vProd === null || isNaN(vProd)) throw new Error("Item " + nItem + " sem valor do produto (vProd).");
      Object.keys(soma).forEach(function (k) { soma[k] += cent(numXml(prod, k)); });
      var it = novoItem();
      it.nf = nf; it.chave = chave; it.emitente = emitente; it.nItem = nItem;
      it.desc = texto(prod, "xProd"); it.ncm = texto(prod, "NCM"); it.cest = texto(prod, "CEST"); it.cfop = texto(prod, "CFOP");
      it.cst = icms ? (texto(icms, "CST") || texto(icms, "CSOSN")) : ""; it.uf = uf;
      it.qtd = txtNum(numXml(prod, "qCom")); it.valor = txtMoeda(vProd); it.frete = txtMoeda(numXml(prod, "vFrete"));
      it.seguro = txtMoeda(numXml(prod, "vSeg")); it.despesas = txtMoeda(numXml(prod, "vOutro")); it.desconto = txtMoeda(numXml(prod, "vDesc"));
      it.aliqInter = txtNum(icms ? numXml(icms, "pICMS") : null); it.redProp = txtNum(icms ? numXml(icms, "pRedBC") : null);
      it.baseIpi = txtMoeda(ipiTrib ? numXml(ipiTrib, "vBC") : null); it.aliqIpi = txtNum(ipiTrib ? numXml(ipiTrib, "pIPI") : null);
      it.xml = { cProd: texto(prod, "cProd"), vUn: numXml(prod, "vUnCom"), grupo: icms ? icms.localName : "",
                 bcIcms: icms ? numXml(icms, "vBC") : null, vIcms: icms ? numXml(icms, "vICMS") : null,
                 bcSt: icms ? numXml(icms, "vBCST") : null, vSt: icms ? numXml(icms, "vICMSST") : null,
                 mva: icms ? numXml(icms, "pMVAST") : null, aliqSt: icms ? numXml(icms, "pICMSST") : null,
                 redSt: icms ? numXml(icms, "pRedBCST") : null, vIpi: ipiTrib ? numXml(ipiTrib, "vIPI") : null,
                 vProd: vProd, vFrete: numXml(prod, "vFrete") };
      itens.push(it);
    }
    if (!itens.length) throw new Error("XML sem itens (det).");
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
          msgs.push("NF " + r.nf + ": " + novos + " item(ns) importado(s)" + (repetidos ? ", " + repetidos + " já importado(s) e ignorado(s)" : "") +
                    "." + (novos ? " Informe a alíquota interna de cada item." : "") + (r.avisos.length && novos ? " Aviso: " + r.avisos.join(" ") : ""));
        } catch (err) { msgs.push(f.name + ": " + err.message); }
        pend--;
        if (!pend) { p.dispatchEvent(new Event("change")); status.textContent = msgs.join(" "); }
      };
      rd.onerror = function () { msgs.push(f.name + ": não foi possível ler o arquivo."); pend--; if (!pend) status.textContent = msgs.join(" "); };
      rd.readAsText(f);
    });
  }

  // ---------------------------------------------------------------- exemplo, resumo e Excel
  function exemplo() {   // fictício; valores = 3 itens que a própria planilha calculou (total final 71,37 / 95,94 / 101,31)
    var a = novoItem(), b = novoItem(), c = novoItem(), d = novoItem();
    [[a, "Produto exemplo A", "1", "66,50", "12"], [b, "Produto exemplo B", "1", "89,40", "12"], [c, "Produto exemplo C", "8", "94,40", "12"]]
      .forEach(function (k) {
        var it = k[0]; it.nf = "1001"; it.desc = k[1]; it.ncm = "00000000"; it.cfop = "6102"; it.cst = "00"; it.uf = "MG";
        it.qtd = k[2]; it.valor = k[3]; it.aliqInter = k[4]; it.aliqInterna = "18"; it.data = "2026-10-06";
      });
    b.conferencia = "CONFERIDO";
    d.nf = "1002"; d.desc = "Produto exemplo D (com frete e IPI)"; d.ncm = "00000000"; d.cfop = "6102"; d.cst = "00"; d.uf = "MG";
    d.qtd = "4"; d.valor = "1000,00"; d.frete = "50,00"; d.baseIpi = "1000,00"; d.aliqIpi = "5"; d.aliqInter = "4"; d.aliqInterna = "18";
    return { itens: [a, b, c, d] };
  }
  function resumo(r) {
    var l = ["Antecipação – memória de cálculo", "Total produtos: R$ " + reais(r.tot.produtos), "Base recomposta: R$ " + reais(r.tot.base),
             "Total diferencial: R$ " + reais(r.tot.diferencial), "Total final NF: R$ " + reais(r.tot.total), ""];
    r.notas.forEach(function (n) {
      l.push("NF " + n.nf + (n.emitente ? " (" + n.emitente + ")" : "") + ": " + n.qtd + " itens, base recomposta R$ " + reais(n.s.base) +
             ", diferencial R$ " + reais(n.s.diferencial) + ", total R$ " + reais(n.s.total) + " – " + n.st[0]);
    });
    l.push("", "Itens:");
    r.itens.forEach(function (x, i) {
      l.push((i + 1) + ". " + (x.it.desc || "(sem descrição)") + " | interestadual " + pct(x.v.aliqInter) + " | interna " + pct(x.v.aliqInterna) +
             " | base R$ " + reais(x.c.base) + " | diferencial R$ " + reais(x.c.diferencial) + " | " + x.sit[0]);
    });
    return l.join("\n");
  }
  function excel(r) {
    var dest = { "Conferido": "ok", "Conferida": "ok", "confere": "ok", "Pendente": "neutro", "Revisar": "aviso", "Incompleto": "aviso",
                 "Valor inválido": "aviso", "Verificar alíquota interna": "erro", "Itens com problema": "erro" };
    var col = ["Nº", "Data de entrada", "NF", "Chave NF-e", "Descrição", "NCM", "CEST", "CFOP", "CST/CSOSN", "UF de destino", "Quantidade",
               "Valor produtos", "Frete", "Seguro", "Despesas", "Desconto", "Alíq. ICMS interestadual %", "Red. BC próprio %",
               "Base IPI", "Alíq. IPI %", "Alíq. interna %", "ICMS interestadual", "Base recomposta", "ICMS destino",
               "Diferencial", "IPI", "Operação pré-ST", "Total final", "Diferencial unitário", "Situação", "Conferência fiscal",
               "FEM %", "Inclusão ICMS na base", "Justificativa / exceção", "Fonte legal / conferência"];
    var linhas = r.itens.map(function (x, i) {
      var v = x.v, c = x.c, it = x.it;
      return [i + 1, dataBr(it.data), it.nf, it.chave || "", it.desc, it.ncm, it.cest, it.cfop, it.cst, it.uf, txtNum(v.qtd),
              reais(v.valor), reais(v.frete), reais(v.seguro), reais(v.despesas), reais(v.desconto), pct(v.aliqInter), pct(v.redProp),
              reais(v.baseIpi), pct(v.aliqIpi), pct(v.aliqInterna), reais(c.icmsInter), reais(c.base), reais(c.icmsDestino),
              reais(c.diferencial), reais(c.ipi), reais(c.preST), reais(c.total), reais(c.unitario), x.sit[0], it.conferencia,
              pct(v.fem), it.inclusao, it.justificativa, it.fonte];
    });
    var comp = [];
    r.itens.forEach(function (x, i) {
      comparativo(x).forEach(function (k) {
        var fmt = k[3], tem = k[1] !== null && k[1] !== undefined && k[2] !== null && k[2] !== undefined;
        var dif = tem ? R.r2(k[1] - k[2]) : null;
        comp.push([i + 1, x.it.nf, x.it.desc, k[0], k[1] === null || k[1] === undefined ? "" : fmt(k[1]), fmt(k[2]),
                   tem ? (Math.abs(dif) <= 0.02 ? "confere" : fmt(dif)) : ""]);
      });
    });
    var abas = [
      { nome: "Resumo", titulo: "Antecipação – resumo", colunas: ["Indicador", "Valor (R$)"],
        info: ["Etapas sem arredondamento, como a planilha; valores exibidos com 2 casas."],
        linhas: [["Total produtos", reais(r.tot.produtos)], ["Base recomposta", reais(r.tot.base)], ["ICMS destino", reais(r.tot.icmsDestino)],
                 ["ICMS interestadual", reais(r.tot.icmsInter)], ["Total diferencial", reais(r.tot.diferencial)], ["Total final NF", reais(r.tot.total)]] },
      { nome: "Itens", titulo: "Itens e memória de cálculo", colunas: col, linhas: linhas, destaques: dest },
      { nome: "Conferência NF", titulo: "Conferência por NF", destaques: dest,
        colunas: ["NF", "Emitente", "Chave", "Itens", "Valor produtos", "ICMS interestadual", "IPI", "Base recomposta", "Diferencial", "Total final", "Situação", "Avisos do XML"],
        linhas: r.notas.map(function (n) { return [n.nf, n.emitente, n.chave, n.qtd, reais(n.s.produtos), reais(n.s.icmsInter), reais(n.s.ipi),
                                                    reais(n.s.base), reais(n.s.diferencial), reais(n.s.total), n.st[0], n.avisos.join(" | ")]; }) }
    ];
    if (comp.length) abas.push({ nome: "Comparativo XML", titulo: "Calculado × destacado no XML", destaques: dest,
                                 colunas: ["Nº", "NF", "Descrição", "Campo", "Calculado", "No XML", "Diferença"], linhas: comp });
    var nfs = r.notas.map(function (n) { return n.nf; }).slice(0, 3).join("-");
    return { titulo: "Antecipação", arquivo: "Antecipacao_NF_" + (nfs || "itens"), abas: abas };
  }

  // ---------------------------------------------------------------- ações próprias
  function novaLinha(p) {
    p._estado.itens.push(novoItem());
    setTimeout(function () { abrir(p, p._estado.itens.length - 1); }, 0);
  }
  function ligar(p) {
    var arquivo = p.querySelector("[data-xml]");
    arquivo.addEventListener("change", function () { var fs = arquivo.files; importar(p, fs); arquivo.value = ""; });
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
        p._estado.itens.splice(idx, 1);
        corpoLista(p).textContent = "";   // linhas antigas apontam para os índices de antes: a lista é refeita
        p.dispatchEvent(new Event("change"));
      }
    });
  }

  CP.registrar("antec", { ler: ler, calcular: calcular, exibir: exibir, vazio: vazio, exemplo: exemplo, aplicar: aplicar,
                          temDados: temDados, resumo: resumo, excel: excel, novaLinha: novaLinha, ligar: ligar });
})();
