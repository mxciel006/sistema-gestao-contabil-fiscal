/* Escala 5x2 (DP) – regras de uma planilha de escala 5x2 (01/12/2026).
   Cálculo só no navegador; usa CalcPlanilha (calc_planilha.js). Horas em minutos inteiros. */
(function () {
  "use strict";
  var CP = window.CalcPlanilha;
  if (!CP) return;
  var DIAS = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"];
  var PEND_CARGO = ["Informar cargo", "Cargo duplicado", "Preencher 7 mínimos", "Usar inteiros ≥ 0"];

  function hhmm(min) {
    if (min === null || min === undefined || isNaN(min)) return "";
    var h = Math.floor(min / 60), m = min % 60;
    return (h < 10 ? "0" : "") + h + ":" + (m < 10 ? "0" : "") + m;
  }
  function horasRef(min) { return min % 60 === 0 ? (min / 60) + "h" : hhmm(min); }
  function chaveNome(s) { return String(s || "").trim().toLowerCase(); }
  function lerMinimo(s) {   // número (aceita vírgula) ou null quando vazio/não numérico
    s = String(s === undefined || s === null ? "" : s).trim();
    if (!/^-?\d+([.,]\d+)?$/.test(s)) return null;
    return parseFloat(s.replace(",", "."));
  }
  function mesAtual() { var d = new Date(); return d.getFullYear() + "-" + ("0" + (d.getMonth() + 1)).slice(-2); }
  function compBr(c) { return c ? c.slice(5, 7) + "/" + c.slice(0, 4) : ""; }

  // ------------------------------------------------------------------ regras (fiéis à planilha)
  function calcular(e, painel) {
    var jornada = +e.jornada || 44, carga = jornada * 60 / 5;          // minutos/dia (44h -> 528 = 08:48)
    // 1. cargos (coluna Conferência, M23)
    var nomes = {};
    e.cargos.forEach(function (c) { var k = chaveNome(c.nome); if (k) nomes[k] = (nomes[k] || 0) + 1; });
    var cargos = e.cargos.map(function (c) {
      var mins = c.minimos.map(lerMinimo), st;
      var vazio = !String(c.nome || "").trim() && c.minimos.every(function (v) { return String(v || "").trim() === ""; });
      if (vazio) st = "";
      else if (!String(c.nome || "").trim()) st = "Informar cargo";
      else if (nomes[chaveNome(c.nome)] > 1) st = "Cargo duplicado";
      else if (mins.some(function (v) { return v === null; })) st = "Preencher 7 mínimos";
      else if (mins.some(function (v) { return v < 0 || v !== Math.floor(v); })) st = "Usar inteiros ≥ 0";
      else st = "OK";
      return { nome: String(c.nome || "").trim(), mins: mins, st: st };
    });
    // 2. colaboradores (O32) + semana (F32:L32, M32, N32)
    var pessoas = e.pessoas.map(function (p) {
      var nome = String(p.nome || "").trim(), st;
      var vazio = !nome && !p.cargo && !p.f1 && !p.f2;
      if (vazio) st = "";
      else if (!nome || !p.cargo || !p.f1 || !p.f2) st = "Completar cadastro";
      else if (nomes[chaveNome(p.cargo)] !== 1) st = "Conferir cargo";
      else if (p.f1 === p.f2 || DIAS.indexOf(p.f1) < 0 || DIAS.indexOf(p.f2) < 0) st = "Conferir folgas";
      else st = "OK";
      var r = { nome: nome, cargo: p.cargo || "", f1: p.f1 || "", f2: p.f2 || "", st: st, semana: null, minutos: null, jornada: "" };
      if (st === "OK") {
        r.semana = DIAS.map(function (d) { return d === p.f1 || d === p.f2 ? "F" : "T"; });
        r.minutos = r.semana.filter(function (x) { return x === "T"; }).length * carga;
        r.jornada = r.minutos === jornada * 60 ? "Na escala" : (r.minutos > jornada * 60 ? "Acima da escala" : "Abaixo da escala");
      }
      return r;
    });
    var ok = pessoas.filter(function (p) { return p.st === "OK"; });
    // 3. cobertura por cargo (linhas 13-18) e situação do dia (linha 19)
    var cobertura = cargos.filter(function (c) { return c.st !== ""; }).map(function (c) {
      var doCargo = ok.filter(function (p) { return chaveNome(p.cargo) === chaveNome(c.nome); });
      var r = { nome: c.nome, naEscala: c.nome ? doCargo.length : null, minTeorico: null, dias: null, mins: c.mins, st: "" };
      if (c.st !== "OK") { r.st = "Revisar mínimos"; return r; }
      var soma = c.mins.reduce(function (a, b) { return a + b; }, 0);
      r.minTeorico = Math.max(Math.max.apply(null, c.mins), Math.ceil(soma / 5));
      r.dias = DIAS.map(function (_d, i) { return doCargo.filter(function (p) { return p.semana[i] === "T"; }).length; });
      var abaixo = r.dias.some(function (n, i) { return n < c.mins[i]; });
      r.st = r.naEscala < r.minTeorico ? "Equipe insuficiente" : (abaixo ? "Ajustar folgas" : "Coberto");
      return r;
    });
    var pendCargos = cargos.filter(function (c) { return c.st && c.st !== "OK"; }).length;
    var pendPessoas = pessoas.filter(function (p) { return p.st && p.st !== "OK"; }).length;
    var temCargoOk = cargos.some(function (c) { return c.st === "OK"; });
    var diaSt = DIAS.map(function (_d, i) {
      var falta = cobertura.some(function (c) { return c.dias && c.dias[i] < c.mins[i]; });
      if (falta) return "FALTA";
      // decisão do usuário (01/12/2026): REVISAR também com pendência de colaborador (a planilha só olha os cargos)
      if (pendCargos + pendPessoas > 0) return "REVISAR";
      return temCargoOk ? "OK" : "";
    });
    // 4. projeção mensal (U30:AY61, S32, T32)
    var mes = null, comp = e.comp || "";
    if (/^\d{4}-\d{2}$/.test(comp)) {
      var ano = +comp.slice(0, 4), m = +comp.slice(5, 7), ult = new Date(ano, m, 0).getDate(), feriados = e.feriados || {};
      var datas = [];
      for (var d = 1; d <= ult; d++) {
        var dow = (new Date(ano, m - 1, d).getDay() + 6) % 7;   // 0 = Seg
        var iso = comp + "-" + ("0" + d).slice(-2);
        datas.push({ dia: d, dow: dow, sem: DIAS[dow], feriado: feriados[iso] || "" });
      }
      mes = {
        comp: comp, datas: datas,
        pessoas: ok.map(function (p) {
          var marcas = datas.map(function (x) { return p.semana[x.dow]; });
          var dias = marcas.filter(function (t) { return t === "T"; }).length;
          return { nome: p.nome, cargo: p.cargo, marcas: marcas, dias: dias, minutos: dias * carga };
        })
      };
    }
    return {
      jornada: jornada, carga: carga, mensal: carga * 25, cargos: cargos, pessoas: pessoas, cobertura: cobertura,
      diaSt: diaSt, mes: mes,
      kpis: {
        pessoas: e.pessoas.filter(function (p) { return String(p.nome || "").trim(); }).length,
        falta: diaSt.filter(function (s) { return s === "FALTA"; }).length,
        pendencias: pendCargos + pendPessoas
      }
    };
  }

  // ------------------------------------------------------------------ tela
  function tipoSt(s) {
    if (s === "OK" || s === "Coberto" || s === "Na escala") return "ok";
    if (s === "FALTA" || s === "Equipe insuficiente") return "erro";
    if (!s) return "neutro";
    return "aviso";
  }
  function feriadosDe(painel) { try { return JSON.parse(painel.dataset.feriados || "{}"); } catch (x) { return {}; } }

  function ler(painel) {
    var campo = function (id) { return painel.querySelector('[data-campo="' + id + '"]'); };
    return {
      jornada: campo("es_jornada").value, comp: campo("es_comp").value, feriados: feriadosDe(painel),
      cargos: CP.linhas(painel, "cargos").map(function (tr) {
        return { nome: tr.querySelector('[data-col="nome"]').value,
                 minimos: Array.prototype.map.call(tr.querySelectorAll('[data-col="min"]'), function (i) { return i.value; }) };
      }),
      pessoas: CP.linhas(painel, "pessoas").map(function (tr) {
        var v = function (c) { return tr.querySelector('[data-col="' + c + '"]').value; };
        return { nome: v("nome"), cargo: v("cargo"), f1: v("f1"), f2: v("f2") };
      })
    };
  }
  function opcoesCargo(painel, estado) {
    var nomes = [], vistos = {};
    estado.cargos.forEach(function (c) { var n = String(c.nome || "").trim(); if (n && !vistos[n.toLowerCase()]) { vistos[n.toLowerCase()] = 1; nomes.push(n); } });
    CP.linhas(painel, "pessoas").forEach(function (tr) {
      var sel = tr.querySelector('[data-col="cargo"]'), atual = sel.value;
      sel.textContent = "";
      sel.appendChild(new Option("Escolha…", ""));
      nomes.forEach(function (n) { sel.appendChild(new Option(n, n)); });
      if (atual && nomes.indexOf(atual) < 0) sel.appendChild(new Option(atual + " (cargo não existe)", atual));
      sel.value = atual;
    });
  }
  function exibir(painel, r, estado) {
    opcoesCargo(painel, estado);
    painel.querySelector('[data-saida="carga"]').textContent = hhmm(r.carga);
    painel.querySelector('[data-saida="mensal"]').textContent = horasRef(r.mensal);
    // indicadores
    [["pessoas", r.kpis.pessoas], ["falta", r.kpis.falta], ["pendencias", r.kpis.pendencias]].forEach(function (k) {
      var box = painel.querySelector('[data-kpi="' + k[0] + '"]');
      box.querySelector("strong").textContent = String(k[1]);
      box.classList.toggle("cp-kpi-alerta", k[0] !== "pessoas" && k[1] > 0);
    });
    // etapa 1
    CP.linhas(painel, "cargos").forEach(function (tr, i) {
      var st = r.cargos[i].st;
      CP.preencher(tr.querySelector('[data-saida="st"]'), st ? CP.etiqueta(st, tipoSt(st)) : null);
      tr.classList.toggle("cp-linha-aviso", !!st && st !== "OK");
    });
    // etapa 2
    CP.linhas(painel, "pessoas").forEach(function (tr, i) {
      var p = r.pessoas[i];
      var sem = tr.querySelector('[data-saida="semana"]');
      sem.textContent = "";
      if (p.semana) {
        var faixa = CP.el("span", "cp-semana");
        p.semana.forEach(function (t, j) {
          var b = CP.el("span", "cp-dia-marca " + (t === "T" ? "cp-t" : "cp-f"), DIAS[j].charAt(0));
          b.title = DIAS[j] + ": " + (t === "T" ? "Trabalho" : "Folga");
          faixa.appendChild(b);
        });
        sem.appendChild(faixa);
      }
      tr.querySelector('[data-saida="horas"]').textContent = p.minutos === null ? "" : hhmm(p.minutos);
      CP.preencher(tr.querySelector('[data-saida="jornada"]'), p.jornada ? CP.etiqueta(p.jornada, tipoSt(p.jornada)) : null);
      CP.preencher(tr.querySelector('[data-saida="st"]'), p.st ? CP.etiqueta(p.st, tipoSt(p.st)) : null);
      tr.classList.toggle("cp-linha-aviso", !!p.st && p.st !== "OK");
    });
    // etapa 3
    var tab = painel.querySelector('[data-saida="cobertura"]'), tb = tab.querySelector("tbody");
    tb.textContent = "";
    if (!r.cobertura.length) {
      var vazio = CP.el("tr"), td0 = CP.el("td", "dica", "Cadastre os cargos na etapa 1.");
      td0.colSpan = 11; vazio.appendChild(td0); tb.appendChild(vazio);
    }
    r.cobertura.forEach(function (c) {
      var tr = CP.el("tr");
      tr.appendChild(CP.el("td", "cp-forte", c.nome || "(sem nome)"));
      tr.appendChild(CP.el("td", "num", c.naEscala === null ? "" : String(c.naEscala)));
      tr.appendChild(CP.el("td", "num", c.minTeorico === null ? "" : String(c.minTeorico)));
      DIAS.forEach(function (_d, i) {
        var td = CP.el("td", "num");
        if (c.dias) {
          var falta = c.dias[i] < c.mins[i];
          var chip = CP.el("span", "cp-cob " + (falta ? "cp-cob-falta" : (c.mins[i] > 0 ? "cp-cob-ok" : "cp-cob-zero")), c.dias[i] + "/" + c.mins[i]);
          chip.title = DIAS[i] + ": " + c.dias[i] + " escalado(s) para mínimo de " + c.mins[i];
          td.appendChild(chip);
        }
        tr.appendChild(td);
      });
      var tdst = CP.el("td"); tdst.appendChild(CP.etiqueta(c.st, tipoSt(c.st))); tr.appendChild(tdst);
      tb.appendChild(tr);
    });
    tab.querySelectorAll("tfoot [data-dia]").forEach(function (td) {
      var s = r.diaSt[+td.dataset.dia];
      CP.preencher(td, s ? CP.etiqueta(s, tipoSt(s)) : null);
    });
    // etapa 4
    var mes = painel.querySelector('[data-saida="mes"]');
    mes.textContent = "";
    if (!r.mes) { mes.appendChild(CP.el("p", "dica", "Escolha o mês e o ano no topo.")); return; }
    if (!r.mes.pessoas.length) { mes.appendChild(CP.el("p", "dica", "Nenhum colaborador com cadastro completo ainda.")); return; }
    var fer = r.mes.datas.filter(function (x) { return x.feriado; });
    if (fer.length) {
      mes.appendChild(CP.el("p", "dica cp-feriados", "Feriados nacionais em " + compBr(r.mes.comp) + ": " +
        fer.map(function (x) { return x.dia + " – " + x.feriado; }).join("; ") + "."));
    }
    r.mes.pessoas.forEach(function (p) {
      var det = CP.el("details", "cp-pessoa-mes");
      var sum = CP.el("summary");
      sum.appendChild(CP.el("span", "cp-forte", p.nome));
      sum.appendChild(CP.el("span", "dica sem-margem", " · " + p.cargo));
      var tot = CP.el("span", "cp-mes-tot");
      tot.appendChild(CP.el("span", "", p.dias + " dias de trabalho"));
      tot.appendChild(CP.el("strong", "num", hhmm(p.minutos) + " h"));
      sum.appendChild(tot);
      det.appendChild(sum);
      var cal = CP.el("div", "cp-cal");
      DIAS.forEach(function (d, i) { cal.appendChild(CP.el("span", "cp-cal-cab" + (i >= 5 ? " cp-cal-fds" : ""), d)); });
      for (var k = 0; k < r.mes.datas[0].dow; k++) cal.appendChild(CP.el("span", "cp-cal-vazio"));
      r.mes.datas.forEach(function (x, j) {
        var t = p.marcas[j];
        var c = CP.el("span", "cp-cal-dia " + (t === "T" ? "cp-t" : "cp-f") + (x.feriado ? " cp-cal-feriado" : "") + (x.dow >= 5 ? " cp-cal-fds" : ""));
        c.appendChild(CP.el("small", "", String(x.dia)));
        c.appendChild(CP.el("b", "", t));
        c.title = x.dia + " (" + x.sem + "): " + (t === "T" ? "Trabalho" : "Folga") + (x.feriado ? " – feriado: " + x.feriado : "");
        cal.appendChild(c);
      });
      det.appendChild(cal);
      mes.appendChild(det);
    });
  }

  // ------------------------------------------------------------------ dados (vazio, exemplo, aplicar)
  function vazio() { return { jornada: "44", comp: mesAtual(), cargos: [], pessoas: [] }; }
  function exemplo() {   // o mesmo exemplo da planilha Escala_5x2.xlsx
    var m = function (n) { return [n, n, n, n, n, n, n].map(String); };
    return {
      jornada: "44", comp: mesAtual(),
      cargos: [{ nome: "Caixa", minimos: m(2) }, { nome: "Motoboy", minimos: m(1) }, { nome: "Repositor", minimos: m(3) }],
      pessoas: [
        { nome: "Caixa 1", cargo: "Caixa", f1: "Seg", f2: "Ter" }, { nome: "Caixa 2", cargo: "Caixa", f1: "Qua", f2: "Qui" },
        { nome: "Caixa 3", cargo: "Caixa", f1: "Sex", f2: "Sáb" }, { nome: "Motoboy 1", cargo: "Motoboy", f1: "Sáb", f2: "Dom" },
        { nome: "Repositor 1", cargo: "Repositor", f1: "Seg", f2: "Ter" }, { nome: "Repositor 2", cargo: "Repositor", f1: "Seg", f2: "Qua" },
        { nome: "Repositor 3", cargo: "Repositor", f1: "Ter", f2: "Qui" }, { nome: "Repositor 4", cargo: "Repositor", f1: "Sex", f2: "Sáb" },
        { nome: "Repositor 5", cargo: "Repositor", f1: "Sáb", f2: "Dom" }]
    };
  }
  function aplicar(painel, e) {
    var campo = function (id) { return painel.querySelector('[data-campo="' + id + '"]'); };
    campo("es_jornada").value = ["44", "42", "40"].indexOf(String(e.jornada)) >= 0 ? String(e.jornada) : "44";
    campo("es_comp").value = /^\d{4}-\d{2}$/.test(e.comp || "") ? e.comp : mesAtual();
    CP.esvaziar(painel, "cargos"); CP.esvaziar(painel, "pessoas");
    (e.cargos || []).forEach(function (c) {
      var tr = CP.adicionar(painel, "cargos");
      tr.querySelector('[data-col="nome"]').value = c.nome || "";
      tr.querySelectorAll('[data-col="min"]').forEach(function (i, k) { i.value = (c.minimos || [])[k] || ""; });
    });
    opcoesCargo(painel, { cargos: e.cargos || [] });
    (e.pessoas || []).forEach(function (p) {
      var tr = CP.adicionar(painel, "pessoas");
      tr.querySelector('[data-col="nome"]').value = p.nome || "";
      var sel = tr.querySelector('[data-col="cargo"]');
      if (p.cargo && !Array.prototype.some.call(sel.options, function (o) { return o.value === p.cargo; })) {
        sel.appendChild(new Option(p.cargo + " (cargo não existe)", p.cargo));
      }
      sel.value = p.cargo || "";
      tr.querySelector('[data-col="f1"]').value = p.f1 || "";
      tr.querySelector('[data-col="f2"]').value = p.f2 || "";
    });
  }
  function temDados(painel) { return CP.linhas(painel, "cargos").length + CP.linhas(painel, "pessoas").length > 0; }

  // ------------------------------------------------------------------ resumo e Excel
  function cabecalho(r) {
    return ["Jornada semanal: " + r.jornada + "h", "Carga diária: " + hhmm(r.carga), "Referência mensal (5 semanas): " + horasRef(r.mensal),
            "Mês de referência: " + (r.mes ? compBr(r.mes.comp) : "–")];
  }
  function resumo(r) {
    var l = ["Escala 5x2 – planejamento semanal"].concat(cabecalho(r));
    l.push("", "Pessoas cadastradas: " + r.kpis.pessoas, "Dias com falta de pessoal: " + r.kpis.falta,
           "Pendências de preenchimento: " + r.kpis.pendencias, "", "Cobertura por cargo (escalados/mínimo):");
    r.cobertura.forEach(function (c) {
      l.push("- " + (c.nome || "(sem nome)") + ": " + c.st + (c.dias ? " | na escala " + c.naEscala + ", mínimo teórico " + c.minTeorico +
        " | " + DIAS.map(function (d, i) { return d + " " + c.dias[i] + "/" + c.mins[i]; }).join(", ") : ""));
    });
    l.push("", "Situação do dia: " + DIAS.map(function (d, i) { return d + " " + (r.diaSt[i] || "–"); }).join(", "));
    var pend = r.pessoas.filter(function (p) { return p.st && p.st !== "OK"; });
    if (pend.length) { l.push("", "Cadastros a conferir:"); pend.forEach(function (p) { l.push("- " + (p.nome || "(sem nome)") + ": " + p.st); }); }
    if (r.mes && r.mes.pessoas.length) {
      l.push("", "Projeção de " + compBr(r.mes.comp) + ":");
      r.mes.pessoas.forEach(function (p) { l.push("- " + p.nome + " (" + p.cargo + "): " + p.dias + " dias, " + hhmm(p.minutos) + " h"); });
    }
    return l.join("\n");
  }
  function excel(r) {
    var dest = { "OK": "ok", "Coberto": "ok", "Na escala": "ok", "FALTA": "erro", "Equipe insuficiente": "erro",
                 "Ajustar folgas": "aviso", "Revisar mínimos": "aviso", "REVISAR": "aviso", "Acima da escala": "aviso",
                 "Abaixo da escala": "aviso", "Informar cargo": "aviso", "Cargo duplicado": "aviso", "Preencher 7 mínimos": "aviso",
                 "Usar inteiros ≥ 0": "aviso", "Completar cadastro": "aviso", "Conferir cargo": "aviso", "Conferir folgas": "aviso",
                 "T": "info", "F": "neutro", "Trabalho": "info", "Folga": "neutro" };
    var info = cabecalho(r);
    var cob = r.cobertura.map(function (c) {
      return [c.nome || "(sem nome)", c.naEscala === null ? "" : c.naEscala, c.minTeorico === null ? "" : c.minTeorico]
        .concat(DIAS.map(function (_d, i) { return c.dias ? c.dias[i] + "/" + c.mins[i] : ""; })).concat([c.st]);
    });
    cob.push(["Situação do dia", "", ""].concat(r.diaSt).concat([""]));
    var abas = [
      { nome: "Resumo", titulo: "Escala 5x2 – resumo", info: info, colunas: ["Indicador", "Valor"],
        linhas: [["Pessoas cadastradas", r.kpis.pessoas], ["Dias com falta de pessoal", r.kpis.falta], ["Pendências de preenchimento", r.kpis.pendencias]] },
      { nome: "Cargos", titulo: "1 – Demanda mínima por cargo", colunas: ["Cargo"].concat(DIAS).concat(["Conferência"]), destaques: dest,
        linhas: r.cargos.filter(function (c) { return c.st; }).map(function (c) {
          return [c.nome].concat(c.mins.map(function (v) { return v === null ? "" : v; })).concat([c.st]); }) },
      { nome: "Colaboradores", titulo: "2 – Colaboradores e folgas", info: info, destaques: dest,
        colunas: ["Nome", "Cargo", "Folga 1", "Folga 2"].concat(DIAS).concat(["Horas semanais", "Status da jornada", "Conferência"]),
        linhas: r.pessoas.filter(function (p) { return p.st; }).map(function (p) {
          return [p.nome, p.cargo, p.f1, p.f2].concat(p.semana ? p.semana.map(function (t) { return t === "T" ? "Trabalho" : "Folga"; }) : ["", "", "", "", "", "", ""])
            .concat([p.minutos === null ? "" : hhmm(p.minutos), p.jornada, p.st]); }) },
      { nome: "Cobertura", titulo: "3 – Cobertura por cargo (escalados/mínimo)", info: info, destaques: dest,
        colunas: ["Cargo", "Na escala", "Mín. teórico"].concat(DIAS).concat(["Situação"]), linhas: cob }
    ];
    if (r.mes) {
      abas.push({ nome: "Mensal", titulo: "4 – Projeção de " + compBr(r.mes.comp), destaques: dest,
        info: info.concat(r.mes.datas.filter(function (x) { return x.feriado; }).map(function (x) { return "Feriado nacional: " + x.dia + " – " + x.feriado + " (conta como trabalho)"; })),
        colunas: ["Nome", "Cargo", "Dias de trabalho", "Horas previstas"].concat(r.mes.datas.map(function (x) { return x.dia + " " + x.sem + (x.feriado ? " *" : ""); })),
        linhas: r.mes.pessoas.map(function (p) { return [p.nome, p.cargo, p.dias, hhmm(p.minutos)].concat(p.marcas); }) });
    }
    return { titulo: "Escala 5x2", arquivo: "Escala_5x2_" + (r.mes ? r.mes.comp : "semana"), abas: abas };
  }

  CP.registrar("escala", { ler: ler, calcular: calcular, exibir: exibir, vazio: vazio, exemplo: exemplo, aplicar: aplicar,
                           temDados: temDados, resumo: resumo, excel: excel });
  window.EscalaCalc = { calcular: calcular, hhmm: hhmm };   // para conferência/testes
})();
