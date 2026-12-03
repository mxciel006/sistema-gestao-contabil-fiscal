/* Cálculos do Dep. Contábil (arquivo próprio: a CSP do sistema não permite script embutido).
   Tudo roda no navegador; nada é enviado nem gravado. Valores em centavos inteiros para não acumular erro. */
(function () {
  "use strict";
  var BRL = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
  function num(v, min, max) {
    return new Intl.NumberFormat("pt-BR", { minimumFractionDigits: min, maximumFractionDigits: max }).format(v);
  }
  function reais(c) { return BRL.format(c / 100); }
  function pct(v) { return num(v, 2, 4) + "%"; }

  // aceita 1.234,56 · 1234,56 · 1234.56 · R$ 1.234 — vazio = null, inválido = NaN
  function lerNumero(texto) {
    var s = String(texto || "").replace(/R\$|%|\s/g, "");
    if (!s) return null;
    if (s.indexOf(",") >= 0) {
      s = s.replace(/\./g, "").replace(",", ".");
    } else {
      var p = s.split(".");
      if (p.length > 2 || (p.length === 2 && p[1].length === 3)) s = p.join("");
    }
    return /^-?\d+(\.\d+)?$/.test(s) ? Number(s) : NaN;
  }
  function formatar(input) {
    var v = lerNumero(input.value);
    if (v === null || isNaN(v)) return;
    var t = input.dataset.tipo;
    input.value = t === "moeda" ? num(v, 2, 2) : t === "pct" ? num(v, 2, 4) : num(v, 0, 2);
  }
  function filtrar(input) {
    var limpo = input.value.replace(/[^\d.,-]/g, "");
    if (limpo !== input.value) input.value = limpo;
  }

  function Erro(msg) { this.msg = msg; }
  function campo(painel, id) { return painel.querySelector('[data-campo="' + id + '"]'); }
  // obrigatorio: lança Erro com o nome do campo quando vazio/inválido
  function valor(painel, id, nome, opc) {
    opc = opc || {};
    var v = lerNumero(campo(painel, id).value);
    if (v === null) {
      if (opc.padrao !== undefined) return opc.padrao;
      throw new Erro("Informe " + nome + ".");
    }
    if (isNaN(v)) throw new Erro(nome.charAt(0).toUpperCase() + nome.slice(1) + ": número inválido.");
    if (v < 0) throw new Erro(nome.charAt(0).toUpperCase() + nome.slice(1) + " não pode ser negativo.");
    if (opc.positivo && v === 0) throw new Erro(nome.charAt(0).toUpperCase() + nome.slice(1) + " precisa ser maior que zero.");
    return v;
  }
  function centavos(v) { return Math.round(v * 100); }

  // divide 'total' (centavos) proporcionalmente aos pesos; a sobra do arredondamento vai para o maior peso
  function repartir(total, pesos) {
    var soma = pesos.reduce(function (a, b) { return a + b; }, 0);
    var partes = pesos.map(function (p) { return Math.round(total * p / soma); });
    var dif = total - partes.reduce(function (a, b) { return a + b; }, 0);
    var maior = 0;
    pesos.forEach(function (p, i) { if (p > pesos[maior]) maior = i; });
    partes[maior] += dif;
    return { partes: partes, ajuste: dif, maior: maior };
  }
  function linhas(painel) {
    var out = [];
    painel.querySelectorAll(".calc-linhas tbody tr").forEach(function (tr, i) {
      var nome = tr.querySelector('[data-col="nome"]').value.trim();
      var bruto = tr.querySelector('[data-col="valor"]').value;
      var v = lerNumero(bruto);
      if (!nome && v === null) return;                       // linha em branco: ignora
      if (v === null || isNaN(v) || v < 0) throw new Erro("Linha " + (i + 1) + ": valor inválido.");
      out.push({ nome: nome || "Linha " + (i + 1), valor: v });
    });
    return out;
  }

  var CALC = {
    depreciacao: function (p) {
      var bem = centavos(valor(p, "dep_valor", "o valor do bem", { positivo: true }));
      var res = centavos(valor(p, "dep_residual", "o valor residual", { padrao: 0 }));
      var vida = valor(p, "dep_vida", "a vida útil", { positivo: true });
      var anos = campo(p, "dep_unidade").value === "anos";
      if (res >= bem) throw new Erro("O valor residual precisa ser menor que o valor do bem.");
      var meses = anos ? vida * 12 : vida;
      var base = bem - res;
      var mensal = Math.round(base / meses);
      var anual = Math.min(base, Math.round(base * 12 / meses));
      var taxa = 1200 / meses;
      var mem = [
        "Base depreciável = " + reais(bem) + " − " + reais(res) + " = " + reais(base),
        "Vida útil = " + num(vida, 0, 2) + (anos ? " ano(s) × 12 = " + num(meses, 0, 2) + " meses" : " meses"),
        "Depreciação mensal = " + reais(base) + " ÷ " + num(meses, 0, 2) + " = " + reais(mensal),
        "Depreciação anual = " + reais(base) + " × 12 ÷ " + num(meses, 0, 2) + " = " + reais(anual),
        "Taxa anual = 12 ÷ " + num(meses, 0, 2) + " × 100 = " + pct(taxa) + " a.a. (sobre a base depreciável)"
      ];
      if (Number.isInteger(meses)) {
        var ultimo = base - mensal * (meses - 1);
        if (ultimo !== mensal) mem.push("Ajuste de arredondamento: a última parcela (mês " + meses + ") fica em " + reais(ultimo) + " para fechar " + reais(base) + ".");
      } else {
        mem.push("Atenção: a vida útil não dá um número inteiro de meses.");
      }
      return { kpis: [["Depreciação mensal", reais(mensal)], ["Depreciação anual", reais(anual)],
                      ["Taxa anual", pct(taxa)], ["Base depreciável", reais(base)]], memoria: mem };
    },

    juros: function (p) {
      var principal = centavos(valor(p, "jm_principal", "o valor principal", { positivo: true }));
      var dias = valor(p, "jm_dias", "os dias de atraso (ou as datas)");
      if (!Number.isInteger(dias)) throw new Erro("Dias de atraso: use um número inteiro.");
      var multa = valor(p, "jm_multa", "a multa", { padrao: 0 });
      var juros = valor(p, "jm_juros", "os juros", { padrao: 0 });
      var aoDia = campo(p, "jm_periodo").value === "dia";
      var vMulta = dias > 0 ? Math.round(principal * multa / 100) : 0;
      var taxaDia = aoDia ? juros : juros / 30;
      var vJuros = Math.round(principal * taxaDia / 100 * dias);
      var total = principal + vMulta + vJuros;
      var mem = ["Principal = " + reais(principal), "Dias de atraso = " + dias];
      if (dias === 0) mem.push("Sem atraso: não há multa nem juros.");
      else {
        mem.push("Multa = " + reais(principal) + " × " + pct(multa) + " = " + reais(vMulta));
        mem.push(aoDia
          ? "Juros = " + reais(principal) + " × " + pct(juros) + " ao dia × " + dias + " dia(s) = " + reais(vJuros)
          : "Juros = " + reais(principal) + " × (" + pct(juros) + " ao mês ÷ 30) × " + dias + " dia(s) = " + reais(vJuros));
      }
      mem.push("Total atualizado = " + reais(principal) + " + " + reais(vMulta) + " + " + reais(vJuros) + " = " + reais(total));
      return { kpis: [["Dias de atraso", String(dias)], ["Multa", reais(vMulta)], ["Juros", reais(vJuros)],
                      ["Total atualizado", reais(total)]], memoria: mem };
    },

    rateio: function (p) {
      var total = centavos(valor(p, "rt_total", "o valor a ratear", { positivo: true }));
      var porPct = campo(p, "rt_criterio").value === "pct";
      var ls = linhas(p);
      if (!ls.length) throw new Erro("Informe ao menos um centro de custo.");
      var soma = ls.reduce(function (a, l) { return a + l.valor; }, 0);
      if (!soma) throw new Erro(porPct ? "Informe os percentuais." : "Informe as bases.");
      if (porPct && Math.abs(soma - 100) > 0.00001)
        throw new Erro("A soma dos percentuais é " + pct(soma) + "; precisa ser 100%" +
                       (soma < 100 ? " (faltam " + pct(100 - soma) + ")." : " (sobram " + pct(soma - 100) + ")."));
      var r = repartir(total, ls.map(function (l) { return l.valor; }));
      var mem = [porPct ? "Critério: percentual por centro de custo" : "Critério: proporcional à base (soma das bases = " + num(soma, 0, 4) + ")"];
      ls.forEach(function (l, i) {
        var part = l.valor / soma * 100;
        mem.push(l.nome + ": " + (porPct ? pct(l.valor) : num(l.valor, 0, 4) + " ÷ " + num(soma, 0, 4) + " = " + pct(part)) +
                 " × " + reais(total) + " = " + reais(r.partes[i]));
      });
      if (r.ajuste) mem.push("Arredondamento: " + reais(r.ajuste) + " lançado em " + ls[r.maior].nome + ".");
      mem.push("Total rateado = " + reais(total));
      return { kpis: [["Total rateado", reais(total)], ["Centros de custo", String(ls.length)],
                      [porPct ? "Soma dos percentuais" : "Soma das bases", porPct ? pct(soma) : num(soma, 0, 4)]], memoria: mem };
    },

    lucros: function (p) {
      if (p.classList.contains("dl-modo-empresa")) return lucrosEmpresa(p);
      var lucro = centavos(valor(p, "dl_lucro", "o lucro a distribuir", { positivo: true }));
      var ls = linhas(p);
      if (!ls.length) throw new Erro("Informe ao menos um sócio.");
      var soma = ls.reduce(function (a, l) { return a + l.valor; }, 0);
      if (Math.abs(soma - 100) > 0.00001)
        throw new Erro("A soma das participações é " + pct(soma) + "; precisa ser 100%" +
                       (soma < 100 ? " (faltam " + pct(100 - soma) + ")." : " (sobram " + pct(soma - 100) + ")."));
      var r = repartir(lucro, ls.map(function (l) { return l.valor; }));
      var mem = ["Lucro a distribuir = " + reais(lucro)];
      ls.forEach(function (l, i) { mem.push(l.nome + ": " + pct(l.valor) + " × " + reais(lucro) + " = " + reais(r.partes[i])); });
      if (r.ajuste) mem.push("Arredondamento: " + reais(r.ajuste) + " lançado para " + ls[r.maior].nome + ".");
      mem.push("Simulação sem tributação (proporcional ao capital).");
      return { kpis: [["Lucro distribuído", reais(lucro)], ["Sócios", String(ls.length)]], memoria: mem };
    },

    liquidez: function (p) {
      var ac = centavos(valor(p, "lq_ac", "o Ativo Circulante"));
      var est = centavos(valor(p, "lq_estoques", "os Estoques", { padrao: 0 }));
      var disp = centavos(valor(p, "lq_disp", "o Disponível"));
      var pc = centavos(valor(p, "lq_pc", "o Passivo Circulante", { positivo: true }));
      if (est > ac) throw new Erro("Os Estoques não podem ser maiores que o Ativo Circulante.");
      if (disp > ac) throw new Erro("O Disponível não pode ser maior que o Ativo Circulante.");
      var lc = ac / pc, ls = (ac - est) / pc, li = disp / pc;
      function leitura(v) { return v >= 1 ? "cobre o PC" : "não cobre o PC"; }
      var mem = [
        "Liquidez corrente = AC ÷ PC = " + reais(ac) + " ÷ " + reais(pc) + " = " + num(lc, 2, 2),
        "Liquidez seca = (AC − Estoques) ÷ PC = " + reais(ac - est) + " ÷ " + reais(pc) + " = " + num(ls, 2, 2),
        "Liquidez imediata = Disponível ÷ PC = " + reais(disp) + " ÷ " + reais(pc) + " = " + num(li, 2, 2),
        "Para cada R$ 1,00 de Passivo Circulante há " + reais(Math.round(lc * 100)) + " de Ativo Circulante."
      ];
      return { kpis: [["Liquidez corrente", num(lc, 2, 2), leitura(lc)], ["Liquidez seca", num(ls, 2, 2), leitura(ls)],
                      ["Liquidez imediata", num(li, 2, 2), leitura(li)]], memoria: mem };
    },

    // ------------------------------------------------------------------------------------------- Dep. Fiscal
    difal: function (p) {
      var orig = campo(p, "df_origem").value, dest = campo(p, "df_destino").value;
      if (orig === dest) throw new Erro("Origem e destino iguais: operação interna, sem DIFAL.");
      var v = centavos(valor(p, "df_valor", "o valor da operação", { positivo: true }));
      var inter = valor(p, "df_inter", "a alíquota interestadual");
      var interna = valor(p, "df_interna", "a alíquota interna do destino");
      var fcp = valor(p, "df_fcp", "o FCP", { padrao: 0 });
      if (interna >= 100) throw new Erro("Alíquota interna inválida.");
      var dupla = campo(p, "df_metodo").value === "dupla";
      var contrib = campo(p, "df_destinatario").value === "contribuinte";
      var icmsOrig = Math.round(v * inter / 100), base, icmsDest, mem = [];
      mem.push("Operação " + orig + " → " + dest + ", " + (contrib ? "destinatário contribuinte" : "consumidor final não contribuinte"));
      mem.push("ICMS da origem = " + reais(v) + " × " + pct(inter) + " = " + reais(icmsOrig));
      if (dupla) {
        var semIcms = v - icmsOrig;
        base = Math.round(semIcms / (1 - interna / 100));
        mem.push("Base sem o ICMS da origem = " + reais(v) + " − " + reais(icmsOrig) + " = " + reais(semIcms));
        mem.push("Base do destino (por dentro) = " + reais(semIcms) + " ÷ (1 − " + pct(interna) + ") = " + reais(base));
      } else {
        base = v;
        mem.push("Base única = " + reais(v));
      }
      icmsDest = Math.round(base * interna / 100);
      var difal = Math.max(0, icmsDest - icmsOrig);
      var vFcp = Math.round(base * fcp / 100);
      mem.push("ICMS do destino = " + reais(base) + " × " + pct(interna) + " = " + reais(icmsDest));
      mem.push("DIFAL = " + reais(icmsDest) + " − " + reais(icmsOrig) + " = " + reais(difal));
      if (fcp) mem.push("FCP = " + reais(base) + " × " + pct(fcp) + " = " + reais(vFcp));
      mem.push("Total a recolher para " + dest + " = " + reais(difal + vFcp));
      mem.push(contrib ? "Recolhimento: pelo destinatário (contribuinte)." :
               "Recolhimento: pelo remetente, para a UF de destino (EC 87/2015).");
      if (interna <= inter) mem.push("Alíquota interna não supera a interestadual: não há diferencial.");
      return { kpis: [["DIFAL", reais(difal)], ["FCP", reais(vFcp)], ["Total para " + dest, reais(difal + vFcp)],
                      ["Base do destino", reais(base)]], memoria: mem };
    },

    st: function (p) {
      var v = centavos(valor(p, "st_valor", "o valor dos produtos", { positivo: true }));
      var ipi = centavos(valor(p, "st_ipi", "o IPI", { padrao: 0 }));
      var desp = centavos(valor(p, "st_despesas", "as despesas", { padrao: 0 }));
      var mva = valor(p, "st_mva", "a MVA");
      var interna = valor(p, "st_interna", "a alíquota interna do destino");
      var inter = valor(p, "st_inter", "a alíquota da operação própria");
      if (interna >= 100) throw new Erro("Alíquota interna inválida.");
      var mem = [], mvaUsada = mva;
      if (marcado(p, "st_ajustada")) {
        if (inter < interna) {
          mvaUsada = ((1 + mva / 100) * (1 - inter / 100) / (1 - interna / 100) - 1) * 100;
          mem.push("MVA ajustada = [(1 + " + pct(mva) + ") × (1 − " + pct(inter) + ") ÷ (1 − " + pct(interna) + ")] − 1 = " + pct(mvaUsada));
        } else {
          mem.push("MVA ajustada não se aplica (alíquota da operação própria não é menor que a interna): usada a original.");
        }
      }
      var baseProp = v + desp, icmsProp = Math.round(baseProp * inter / 100);
      var baseST = Math.round((v + ipi + desp) * (1 + mvaUsada / 100));
      var icmsTotal = Math.round(baseST * interna / 100);
      var st = Math.max(0, icmsTotal - icmsProp);
      mem.push("ICMS próprio = (" + reais(v) + " + " + reais(desp) + ") × " + pct(inter) + " = " + reais(icmsProp));
      mem.push("Base ST = (" + reais(v) + " + " + reais(ipi) + " + " + reais(desp) + ") × (1 + " + pct(mvaUsada) + ") = " + reais(baseST));
      mem.push("ICMS sobre a base ST = " + reais(baseST) + " × " + pct(interna) + " = " + reais(icmsTotal));
      mem.push("ICMS-ST = " + reais(icmsTotal) + " − " + reais(icmsProp) + " = " + reais(st));
      mem.push("Total da nota = produtos + IPI + despesas + ST = " + reais(v + ipi + desp + st));
      return { kpis: [["ICMS-ST", reais(st)], ["Base ST", reais(baseST)], ["ICMS próprio", reais(icmsProp)],
                      ["MVA usada", pct(mvaUsada)]], memoria: mem };
    },

    simples: function (p) {
      var rbt = centavos(valor(p, "sn_rbt12", "o RBT12", { positivo: true }));
      var nom = valor(p, "sn_nominal", "a alíquota nominal");
      var pd = centavos(valor(p, "sn_deduzir", "a parcela a deduzir", { padrao: 0 }));
      var rec = valor(p, "sn_receita", "a receita do mês", { padrao: null });
      var bruto = rbt * nom / 100;
      if (pd > bruto) throw new Erro("A parcela a deduzir é maior que RBT12 × alíquota nominal: confira a faixa.");
      var ef = (bruto - pd) / rbt * 100;
      var mem = [
        "RBT12 × alíquota nominal = " + reais(rbt) + " × " + pct(nom) + " = " + reais(Math.round(bruto)),
        "(− parcela a deduzir) " + reais(Math.round(bruto)) + " − " + reais(pd) + " = " + reais(Math.round(bruto - pd)),
        "Alíquota efetiva = " + reais(Math.round(bruto - pd)) + " ÷ " + reais(rbt) + " = " + pct(ef)
      ];
      if (rbt > 480000000) mem.push("Atenção: RBT12 acima de R$ 4.800.000,00 (limite do Simples Nacional).");
      var kpis = [["Alíquota efetiva", pct(ef)]];
      if (rec !== null) {
        var das = Math.round(centavos(rec) * ef / 100);
        mem.push("DAS estimado = " + reais(centavos(rec)) + " × " + pct(ef) + " = " + reais(das));
        kpis.push(["DAS estimado", reais(das)]);
      }
      kpis.push(["RBT12", reais(rbt)]);
      return { kpis: kpis, memoria: mem };
    },

    retencoes: function (p) {
      var v = centavos(valor(p, "rf_valor", "o valor do serviço", { positivo: true }));
      var itens = [["PIS", "rf_pis"], ["COFINS", "rf_cofins"], ["CSLL", "rf_csll"], ["IRRF", "rf_irrf"], ["ISS", "rf_iss"]];
      var r = {}, mem = ["Valor do serviço = " + reais(v)];
      itens.forEach(function (it) {
        var a = valor(p, it[1], "o " + it[0], { padrao: 0 });
        r[it[0]] = Math.round(v * a / 100);
        if (a) mem.push(it[0] + " = " + reais(v) + " × " + pct(a) + " = " + reais(r[it[0]]));
      });
      var csrf = r.PIS + r.COFINS + r.CSLL, total = csrf + r.IRRF + r.ISS;
      mem.push("CSRF (PIS + COFINS + CSLL) = " + reais(csrf));
      mem.push("Total retido = " + reais(total));
      mem.push("Valor líquido a pagar = " + reais(v) + " − " + reais(total) + " = " + reais(v - total));
      if (csrf > 0 && csrf <= 1000) mem.push("Atenção: CSRF de até R$ 10,00 — verifique a dispensa de retenção.");
      if (r.IRRF > 0 && r.IRRF <= 1000) mem.push("Atenção: IRRF de até R$ 10,00 — verifique a dispensa de retenção.");
      return { kpis: [["CSRF", reais(csrf)], ["IRRF", reais(r.IRRF)], ["ISS", reais(r.ISS)], ["Total retido", reais(total)],
                      ["Líquido a pagar", reais(v - total)]], memoria: mem };
    },

    // ------------------------------------------------------------------------------------------- Dep. Pessoal
    extras: function (p) {
      var sal = centavos(valor(p, "he_salario", "o salário", { positivo: true }));
      var div = valor(p, "he_divisor", "o divisor", { positivo: true });
      var h1 = valor(p, "he_h1", "as horas da 1ª faixa", { padrao: 0 }), p1 = valor(p, "he_p1", "o adicional da 1ª faixa", { padrao: 0 });
      var h2 = valor(p, "he_h2", "as horas da 2ª faixa", { padrao: 0 }), p2 = valor(p, "he_p2", "o adicional da 2ª faixa", { padrao: 0 });
      var hn = valor(p, "he_hn", "as horas noturnas", { padrao: 0 }), pn = valor(p, "he_pn", "o adicional noturno", { padrao: 0 });
      var uteis = valor(p, "he_uteis", "os dias úteis", { padrao: 0 }), dsrDias = valor(p, "he_dsr", "os domingos e feriados", { padrao: 0 });
      if (!h1 && !h2 && !hn) throw new Erro("Informe as horas extras ou as horas noturnas.");
      var vh = sal / div, mem = ["Valor-hora = " + reais(sal) + " ÷ " + num(div, 0, 2) + " = " + reais(Math.round(vh))];
      var he1 = Math.round(vh * (1 + p1 / 100) * h1), he2 = Math.round(vh * (1 + p2 / 100) * h2);
      if (h1) mem.push("Extras " + pct(p1) + " = " + reais(Math.round(vh)) + " × " + num(1 + p1 / 100, 2, 4) + " × " + num(h1, 0, 2) + " h = " + reais(he1));
      if (h2) mem.push("Extras " + pct(p2) + " = " + reais(Math.round(vh)) + " × " + num(1 + p2 / 100, 2, 4) + " × " + num(h2, 0, 2) + " h = " + reais(he2));
      var hnU = marcado(p, "he_reduzida") ? hn * 60 / 52.5 : hn;
      if (hn && hnU !== hn) mem.push("Horas noturnas reduzidas = " + num(hn, 0, 2) + " × 60 ÷ 52,5 = " + num(hnU, 2, 2) + " h");
      var not = Math.round(vh * pn / 100 * hnU);
      if (hn) mem.push("Adicional noturno = " + reais(Math.round(vh)) + " × " + pct(pn) + " × " + num(hnU, 0, 2) + " h = " + reais(not));
      var dsr = 0;
      if (uteis > 0 && dsrDias > 0) {
        dsr = Math.round((he1 + he2 + not) / uteis * dsrDias);
        mem.push("Reflexo no DSR = " + reais(he1 + he2 + not) + " ÷ " + num(uteis, 0, 0) + " dias úteis × " + num(dsrDias, 0, 0) + " = " + reais(dsr));
      } else {
        mem.push("Reflexo no DSR não calculado: informe os dias úteis e os domingos e feriados.");
      }
      var total = he1 + he2 + not + dsr;
      mem.push("Total = " + reais(total));
      return { kpis: [["Horas extras", reais(he1 + he2)], ["Adicional noturno", reais(not)], ["Reflexo DSR", reais(dsr)],
                      ["Total", reais(total)]], memoria: mem };
    },

    ferias: function (p) {
      var rem = centavos(valor(p, "fe_remuneracao", "a remuneração", { positivo: true }));
      var med = centavos(valor(p, "fe_medias", "as médias", { padrao: 0 }));
      var avos = valor(p, "fe_avos", "os avos de direito", { positivo: true });
      var faltas = valor(p, "fe_faltas", "as faltas", { padrao: 0 });
      if (!Number.isInteger(avos) || avos > 12) throw new Erro("Avos de direito: número inteiro de 1 a 12.");
      if (!Number.isInteger(faltas)) throw new Erro("Faltas: use um número inteiro.");
      var direito = faltas <= 5 ? 30 : faltas <= 14 ? 24 : faltas <= 23 ? 18 : faltas <= 32 ? 12 : 0;
      var mem = [faltas + " falta(s) injustificada(s) → " + direito + " dias de direito (CLT art. 130)"];
      if (!direito) throw new Erro("Mais de 32 faltas injustificadas: sem direito a férias (CLT art. 130).");
      var dias = direito * avos / 12, abonoDias = marcado(p, "fe_abono") ? dias / 3 : 0, gozo = dias - abonoDias;
      var base = rem + med;
      mem.push("Dias proporcionais = " + direito + " × " + avos + " ÷ 12 = " + num(dias, 0, 2));
      if (abonoDias) mem.push("Abono pecuniário = " + num(dias, 0, 2) + " ÷ 3 = " + num(abonoDias, 0, 2) + " dias; gozo = " + num(gozo, 0, 2) + " dias");
      mem.push("Base = remuneração " + reais(rem) + " + médias " + reais(med) + " = " + reais(base));
      var fer = Math.round(base / 30 * gozo), terco = Math.round(fer / 3);
      var abono = Math.round(base / 30 * abonoDias), tercoAb = Math.round(abono / 3);
      mem.push("Férias = " + reais(base) + " ÷ 30 × " + num(gozo, 0, 2) + " = " + reais(fer));
      mem.push("1/3 constitucional = " + reais(fer) + " ÷ 3 = " + reais(terco));
      if (abonoDias) {
        mem.push("Abono = " + reais(base) + " ÷ 30 × " + num(abonoDias, 0, 2) + " = " + reais(abono));
        mem.push("1/3 sobre o abono = " + reais(tercoAb));
      }
      var total = fer + terco + abono + tercoAb;
      mem.push("Total bruto = " + reais(total) + " (sem INSS e IRRF)");
      var kpis = [["Dias de férias", num(gozo, 0, 2)], ["Férias + 1/3", reais(fer + terco)]];
      if (abonoDias) kpis.push(["Abono + 1/3", reais(abono + tercoAb)]);
      kpis.push(["Total bruto", reais(total)]);
      return { kpis: kpis, memoria: mem };
    },

    decimo: function (p) {
      var rem = centavos(valor(p, "dc_remuneracao", "a remuneração", { positivo: true }));
      var med = centavos(valor(p, "dc_medias", "as médias", { padrao: 0 }));
      var adiant = centavos(valor(p, "dc_adiantamento", "a 1ª parcela", { padrao: 0 }));
      var manual = valor(p, "dc_avos", "os avos", { padrao: null });
      var mem = [], avos;
      if (manual !== null) {
        if (!Number.isInteger(manual) || manual > 12) throw new Erro("Avos: número inteiro de 0 a 12.");
        avos = manual;
        mem.push("Avos informados = " + avos);
      } else {
        var adm = lerData(campo(p, "dc_admissao").value), sai = lerData(campo(p, "dc_saida").value);
        var anoInf = valor(p, "dc_ano", "o ano", { padrao: null });
        var ano = sai ? sai.getUTCFullYear() : anoInf ? anoInf : adm ? adm.getUTCFullYear() : new Date().getFullYear();
        if (!Number.isInteger(ano) || ano < 1900) throw new Erro("Ano inválido.");
        var ini = Date.UTC(ano, 0, 1), fim = Date.UTC(ano, 11, 31);
        if (adm && adm.getTime() > ini) ini = adm.getTime();
        if (sai) fim = sai.getTime();
        if (adm && adm.getUTCFullYear() > ano) throw new Erro("Admissão depois do ano de cálculo.");
        if (fim < ini) throw new Erro("O desligamento é anterior à admissão.");
        var nomes = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"], linha = [];
        avos = 0;
        for (var m = 0; m < 12; m++) {
          var a = Math.max(ini, Date.UTC(ano, m, 1)), b = Math.min(fim, Date.UTC(ano, m + 1, 0));
          var d = b >= a ? Math.round((b - a) / 86400000) + 1 : 0;
          if (d >= 15) avos++;
          if (d) linha.push(nomes[m] + " " + d + "d" + (d >= 15 ? " ✓" : " ✗"));
        }
        mem.push("Ano " + ano + ": " + (linha.join(" · ") || "nenhum dia trabalhado"));
        mem.push("Meses com 15 dias ou mais = " + avos + " avo(s)");
      }
      var base = rem + med, v = Math.round(base / 12 * avos);
      mem.push("Base = " + reais(rem) + " + médias " + reais(med) + " = " + reais(base));
      mem.push("13º = " + reais(base) + " ÷ 12 × " + avos + " = " + reais(v));
      var kpis = [["Avos", avos + "/12"], ["13º bruto", reais(v)]];
      if (adiant) {
        mem.push("Saldo = " + reais(v) + " − 1ª parcela " + reais(adiant) + " = " + reais(v - adiant));
        kpis.push(["Saldo a pagar", reais(v - adiant)]);
      }
      mem.push("Valores brutos, sem INSS e IRRF.");
      return { kpis: kpis, memoria: mem };
    },

    encargos: function (p) {
      var b = centavos(valor(p, "en_bruto", "a remuneração bruta", { positivo: true }));
      var mem = ["Remuneração bruta = " + reais(b)], empresa = 0, fgts = 0;
      [["FGTS", "en_fgts"], ["INSS patronal", "en_patronal"], ["RAT/GILRAT", "en_rat"], ["Terceiros", "en_terceiros"]].forEach(function (it) {
        var a = valor(p, it[1], "o " + it[0], { padrao: 0 }), x = Math.round(b * a / 100);
        if (a) mem.push(it[0] + " = " + reais(b) + " × " + pct(a) + " = " + reais(x));
        empresa += x;
        if (it[0] === "FGTS") fgts = x;
      });
      var ant = 0, desc = 0;
      for (var i = 1; i <= 4; i++) {
        var lim = centavos(valor(p, "en_t" + i, "o limite da faixa " + i, { positivo: true }));
        var al = valor(p, "en_a" + i, "a alíquota da faixa " + i);
        if (lim <= ant) throw new Erro("Os limites das faixas precisam ser crescentes.");
        if (b > ant) {
          var parte = Math.min(b, lim) - ant;
          desc += parte * al / 100;
          mem.push("Faixa " + i + ": " + reais(parte) + " × " + pct(al) + " = " + reais(Math.round(parte * al / 100)));
        }
        ant = lim;
      }
      desc = Math.round(desc);
      if (b > ant) mem.push("Acima do teto de " + reais(ant) + ": sem desconto adicional.");
      mem.push("INSS do empregado = " + reais(desc) + " (alíquota efetiva " + pct(desc / b * 100) + ")");
      mem.push("Encargos da empresa = " + reais(empresa));
      mem.push("Custo total = " + reais(b) + " + " + reais(empresa) + " = " + reais(b + empresa));
      return { kpis: [["FGTS", reais(fgts)], ["INSS empresa", reais(empresa - fgts)], ["INSS empregado", reais(desc)],
                      ["Custo total", reais(b + empresa)]], memoria: mem };
    }
  };

  function marcado(painel, id) { var c = campo(painel, id); return !!(c && c.checked); }
  function lerData(s) {
    if (!s) return null;
    var x = s.split("-");
    return new Date(Date.UTC(+x[0], x[1] - 1, +x[2]));
  }
  // DIFAL: a alíquota interestadual acompanha a mercadoria (MG e SP: 12% entre si; importada 4%)
  function aliquotaInterestadual(painel) {
    var c = campo(painel, "df_inter");
    if (c) c.value = campo(painel, "df_origem_merc").value === "importada" ? "4,00" : "12,00";
  }

  // ------------------------------------------------------------------ Distribuição de lucros com empresa (ERP)
  // Sócios do cadastro; valor = lucro × participação (ajustável à mão); contas por sócio; exportação no servidor.
  function fmtCent(c) { return num(c / 100, 2, 2); }
  function brData(iso) { var x = iso.split("-"); return x[2] + "/" + x[1] + "/" + x[0]; }
  function fimMes(comp) {
    var a = +comp.slice(0, 4), m = +comp.slice(5, 7);
    var d = new Date(Date.UTC(a, m, 0));
    return String(d.getUTCDate()).padStart(2, "0") + "/" + comp.slice(5, 7) + "/" + comp.slice(0, 4);
  }
  function linhasEmpresa(p) {
    return Array.prototype.map.call(p.querySelectorAll(".calc-linhas tbody tr"), function (tr) {
      var q = function (c) { return tr.querySelector('[data-col="' + c + '"]'); };
      return { tr: tr, id: q("id").value, nome: q("nome").value, doc: tr.dataset.doc || "", tipo: tr.dataset.tipo || "",
               pctIn: q("valor"), reaisIn: q("reais"), irrfIn: q("irrf"), deb: q("deb").value.trim(), cred: q("cred").value.trim() };
    });
  }
  function lucrosEmpresa(p) {
    var lucro = centavos(valor(p, "dl_lucro", "o lucro a distribuir", { positivo: true }));
    var ls = linhasEmpresa(p);
    if (!ls.length) throw new Erro("Esta empresa não tem sócios ativos cadastrados: cadastre-os em Empresas e Carteira.");
    var pcts = ls.map(function (l, i) {
      var v = lerNumero(l.pctIn.value);
      if (v === null || isNaN(v) || v < 0) throw new Erro("Linha " + (i + 1) + ": participação inválida.");
      return v;
    });
    var somaPct = pcts.reduce(function (a, b) { return a + b; }, 0);
    if (!somaPct) throw new Erro("Informe as participações.");
    var r = repartir(lucro, pcts);
    var mem = ["Lucro a distribuir = " + reais(lucro) + " · participações somam " + pct(somaPct)], soma = 0, irrfTot = 0;
    ls.forEach(function (l, i) {
      var v;
      if (l.tr.dataset.manual === "1") {
        var x = lerNumero(l.reaisIn.value);
        if (x === null || isNaN(x) || x < 0) throw new Erro(l.nome + ": valor inválido.");
        v = centavos(x);
      } else {
        v = r.partes[i];
        if (document.activeElement !== l.reaisIn) l.reaisIn.value = fmtCent(v);
      }
      var ir = lerNumero(l.irrfIn.value);
      if (ir !== null && (isNaN(ir) || ir < 0)) throw new Erro(l.nome + ": IRRF inválido.");
      ir = centavos(ir || 0);
      if (ir > v) throw new Erro(l.nome + ": o IRRF não pode ser maior que o valor.");
      l.valorC = v; l.irrfC = ir; soma += v; irrfTot += ir;
      mem.push(l.nome + ": " + pct(pcts[i]) + (l.tr.dataset.manual === "1" ? " · valor ajustado à mão" : "") + " = " + reais(v) +
               (ir ? " (IRRF " + reais(ir) + ", líquido " + reais(v - ir) + ")" : "") +
               " · D " + (l.deb || "?") + " / C " + (l.cred || "?"));
      if (l.tipo === "PF" && v > 5000000 && !ir) mem.push("  Atenção: acima de R$ 50.000,00 a pessoa física sem IRRF; confirme a retenção com o Fiscal.");
    });
    if (soma !== lucro) throw new Erro("A soma dos sócios (" + reais(soma) + ") é diferente do lucro a distribuir (" + reais(lucro) + "): diferença " + reais(lucro - soma) + ".");
    if (r.ajuste && !ls.some(function (l) { return l.tr.dataset.manual === "1"; })) mem.push("Arredondamento: " + reais(r.ajuste) + " para " + ls[r.maior].nome + ".");
    var comp = campo(p, "dl_comp").value, pag = campo(p, "dl_pag").value;
    var la = campo(p, "dl_c_la").value.trim(), cir = campo(p, "dl_c_irrf").value.trim();
    mem.push("");
    mem.push("Lote provisão" + (comp ? " (" + fimMes(comp) + ")" : "") + ": D " + (la || "?") + " " + reais(lucro) +
             " / C Lucros a pagar por sócio");
    mem.push("Lote pagamento" + (pag ? " (" + brData(pag) + ")" : "") + ": D Lucros a pagar por sócio " + reais(lucro) +
             " / C pagamento " + reais(lucro - irrfTot) + (irrfTot ? " + C IRRF " + (cir || "?") + " " + reais(irrfTot) : ""));
    if (!comp || !pag) mem.push("Para exportar: informe a competência e a data do pagamento.");
    return { kpis: [["Lucro distribuído", reais(lucro)], ["Sócios", String(ls.length)], ["IRRF", reais(irrfTot)],
                    ["Líquido pago", reais(lucro - irrfTot)]], memoria: mem, linhas: ls, lucro: lucro };
  }

  function mesAnterior() {
    var d = new Date(); d.setDate(1); d.setMonth(d.getMonth() - 1);
    return d.getFullYear() + "-" + String(d.getMonth() + 1).padStart(2, "0");
  }
  function modoLucros(p, empresa) {
    p.classList.toggle("dl-modo-empresa", !!empresa);
    p.classList.toggle("dl-modo-livre", !empresa);
  }
  function carregarEmpresa(p) {
    var empresa = campo(p, "dl_empresa").value, info = p.querySelector(".dl-empresa-info");
    var tbody = p.querySelector(".calc-linhas tbody");
    info.textContent = "";
    modoLucros(p, empresa);
    tbody.textContent = "";
    if (!empresa) { novaLinha(p); novaLinha(p); calcular(p, false); return; }
    info.textContent = "Carregando sócios…";
    fetch(p.dataset.urlDados + "?empresa=" + encodeURIComponent(empresa), { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) {
        var modelo = document.getElementById("modelo-linha-lucros-cad");
        d.socios.forEach(function (s) {
          tbody.appendChild(modelo.content.cloneNode(true));
          var tr = tbody.lastElementChild, q = function (c) { return tr.querySelector('[data-col="' + c + '"]'); };
          tr.dataset.doc = s.documento; tr.dataset.tipo = s.tipo;
          q("id").value = s.id; q("nome").value = s.nome; q("nome-txt").textContent = s.nome;
          q("doc").textContent = (s.tipo === "PF" ? "CPF " : "CNPJ ") + s.documento;
          q("valor").value = num(s.participacao, 2, 4); q("valor").defaultValue = q("valor").value;
          q("deb").value = s.conta_lucros_pagar || ""; q("cred").value = s.conta_banco || "";
        });
        var c = d.contas;
        campo(p, "dl_c_la").value = c.conta_lucros_acumulados || "";
        campo(p, "dl_c_irrf").value = c.conta_irrf || "";
        campo(p, "dl_hist").value = c.historico || "";
        if (!campo(p, "dl_comp").value) campo(p, "dl_comp").value = mesAnterior();
        var partes = [d.socios.length + " sócio(s) ativo(s), participações somam " + num(d.soma_participacoes, 2, 4) + "%",
                      d.plano ? "plano de contas com " + d.plano.contas + " contas" : "sem plano de contas (contas não validadas)"];
        info.textContent = partes.join(" · ") + ". ";
        var a = document.createElement("a");
        a.href = "/empresas/" + encodeURIComponent(empresa) + "#socios"; a.textContent = "Sócios e contas da empresa";
        info.appendChild(a);
        if (d.historico.length) {
          info.appendChild(document.createTextNode(" · Exportadas: "));
          d.historico.slice(0, 4).forEach(function (h, i) {
            var l = document.createElement("a");
            l.href = "/contabil/lucros/" + h.id; l.textContent = h.competencia.slice(5) + "/" + h.competencia.slice(0, 4) + " (" + h.total_txt + ")";
            if (i) info.appendChild(document.createTextNode(", "));
            info.appendChild(l);
          });
        }
        calcular(p, false);
      })
      .catch(function () { info.textContent = "Não foi possível carregar os sócios desta empresa."; });
  }
  function exportar(p, reexportar) {
    var status = p.querySelector(".calc-status"), memo = p.querySelector(".calc-memoria");
    calcular(p, true);
    var r;
    try { r = lucrosEmpresa(p); } catch (e) { if (e instanceof Erro) { status.textContent = "Corrija o cálculo antes de exportar."; return; } throw e; }
    var dados = {
      empresa: campo(p, "dl_empresa").value, competencia: campo(p, "dl_comp").value, data_pagamento: campo(p, "dl_pag").value,
      total: r.lucro, conta_lucros_acumulados: campo(p, "dl_c_la").value, conta_irrf: campo(p, "dl_c_irrf").value,
      historico: campo(p, "dl_hist").value, reexportar: !!reexportar,
      socios: r.linhas.map(function (l) { return { id: +l.id, valor: l.valorC, irrf: l.irrfC, conta_lucros_pagar: l.deb, conta_banco: l.cred }; })
    };
    var f = new FormData(); f.append("csrf", p.dataset.csrf); f.append("dados", JSON.stringify(dados));
    status.textContent = "Gerando arquivos…";
    fetch(p.dataset.urlExportar, { method: "POST", credentials: "same-origin", body: f })
      .then(function (resp) { return resp.json(); })
      .then(function (j) {
        if (j.url) { window.location.href = j.url; return; }
        if (j.confirmar) { status.textContent = ""; if (window.confirm(j.confirmar)) exportar(p, true); return; }
        status.textContent = "A exportação não foi feita.";
        memo.textContent = (j.erros || ["Erro desconhecido."]).join("\n");
        memo.classList.add("calc-erro");
      })
      .catch(function () { status.textContent = "Falha ao exportar (sessão expirada ou sem conexão). Recarregue a página."; });
  }

  var ultimo = {};   // último resultado válido por calculadora (para copiar)

  function calcular(painel, explicito) {
    var nome = painel.dataset.calc;
    var kpis = painel.querySelector(".calc-kpis"), memo = painel.querySelector(".calc-memoria");
    var status = painel.querySelector(".calc-status");
    status.textContent = "";
    try {
      var r = CALC[nome](painel);
      kpis.textContent = "";
      r.kpis.forEach(function (k) {
        var d = document.createElement("div"); d.className = "kpi";
        var s = document.createElement("small"); s.textContent = k[0];
        var b = document.createElement("strong"); b.textContent = k[1];
        d.appendChild(s); d.appendChild(b);
        if (k[2]) { var c = document.createElement("span"); c.className = "dica"; c.textContent = k[2]; d.appendChild(c); }
        kpis.appendChild(d);
      });
      kpis.hidden = false;
      memo.textContent = r.memoria.join("\n");
      memo.classList.remove("calc-erro");
      ultimo[nome] = painel.querySelector("h2").textContent + "\n" +
        r.kpis.map(function (k) { return k[0] + ": " + k[1]; }).join("\n") + "\n\nMemória de cálculo\n" + memo.textContent;
    } catch (e) {
      if (!(e instanceof Erro)) throw e;
      ultimo[nome] = null;
      kpis.textContent = ""; kpis.hidden = true;
      memo.textContent = e.msg;
      memo.classList.toggle("calc-erro", !!explicito);
    }
  }

  function novaLinha(painel) {
    var tbody = painel.querySelector(".calc-linhas tbody");
    var modelo = document.getElementById("modelo-linha-" + painel.dataset.calc);
    tbody.appendChild(modelo.content.cloneNode(true));
    ajustarCriterio(painel);
    return tbody.lastElementChild;
  }
  function ajustarCriterio(painel) {
    var crit = campo(painel, "rt_criterio");
    if (!crit) return;
    var base = crit.value === "base";
    painel.querySelectorAll(".calc-linhas .unidade").forEach(function (u) { u.hidden = base; });
    painel.querySelectorAll('.calc-linhas [data-col="valor"]').forEach(function (i) {
      i.dataset.tipo = base ? "numero" : "pct"; i.placeholder = base ? "ex.: 120" : "0,00";
    });
    painel.querySelector(".col-base").textContent = base ? "Base" : "Percentual";
  }
  function limpar(painel) {
    // volta aos valores sugeridos da tela (alíquotas e percentuais padrão); o resto fica em branco
    painel.querySelectorAll("input").forEach(function (i) {
      if (i.type === "checkbox") i.checked = i.defaultChecked; else i.value = i.defaultValue;
    });
    painel.querySelectorAll("select").forEach(function (s) {
      s.selectedIndex = 0;
      for (var k = 0; k < s.options.length; k++) if (s.options[k].defaultSelected) s.selectedIndex = k;
    });
    var tbody = painel.querySelector(".calc-linhas tbody");
    if (tbody) { tbody.textContent = ""; novaLinha(painel); novaLinha(painel); }
    ajustarCriterio(painel);
    if (painel.dataset.calc === "lucros") carregarEmpresa(painel);
    calcular(painel, false);
    painel.querySelector(".calc-memoria").textContent = "Preencha os campos: o resultado aparece aqui enquanto você digita.";
    painel.querySelector(".calc-status").textContent = "Campos limpos.";
    var primeiro = painel.querySelector("input");
    if (primeiro) primeiro.focus();
  }
  function copiar(painel) {
    var status = painel.querySelector(".calc-status");
    calcular(painel, true);
    var texto = ultimo[painel.dataset.calc];
    if (!texto) { status.textContent = "Nada para copiar: complete o cálculo."; return; }
    function ok() { status.textContent = "Resultado copiado."; }
    function reserva() {   // http://localhost:8000 não é contexto seguro: a API de área de transferência pode não existir
      var t = document.createElement("textarea");
      t.value = texto; t.setAttribute("readonly", ""); t.className = "sr-only";
      document.body.appendChild(t); t.select();
      var feito = false;
      try { feito = document.execCommand("copy"); } catch (e) { feito = false; }
      document.body.removeChild(t);
      status.textContent = feito ? "Resultado copiado." : "Não foi possível copiar: selecione a memória de cálculo e use Ctrl+C.";
    }
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(texto).then(ok, reserva);
    else reserva();
  }

  // datas de juros -> dias de atraso (até a pessoa digitar os dias à mão)
  function diasPelasDatas(painel) {
    var v = campo(painel, "jm_venc").value, pg = campo(painel, "jm_pag").value, dias = campo(painel, "jm_dias");
    if (!v || !pg) return;
    var a = v.split("-"), b = pg.split("-");
    var d = Math.round((Date.UTC(+b[0], b[1] - 1, +b[2]) - Date.UTC(+a[0], a[1] - 1, +a[2])) / 86400000);
    dias.value = String(Math.max(0, d));
    delete dias.dataset.manual;
  }

  // data e hora do cabeçalho de impressão (calc_impressao.css), no formato do navegador: 01/12/2026, 10:56
  function carimbarImpressao() {
    var alvo = document.querySelector("[data-impressao-data]");
    if (!alvo) return;
    var d = new Date(), z = function (n) { return (n < 10 ? "0" : "") + n; };
    alvo.textContent = z(d.getDate()) + "/" + z(d.getMonth() + 1) + "/" + d.getFullYear() + ", " + z(d.getHours()) + ":" + z(d.getMinutes());
  }
  window.addEventListener("beforeprint", carimbarImpressao);

  document.addEventListener("DOMContentLoaded", function () {
    carimbarImpressao();
    var paineis = document.querySelectorAll("section.calc");
    if (!paineis.length) return;
    var abas = document.querySelectorAll(".abas a[data-aba]");
    abas.forEach(function (a) {
      a.addEventListener("click", function (ev) {
        ev.preventDefault();
        abas.forEach(function (x) {
          var on = x === a;
          x.classList.toggle("ativo", on); x.setAttribute("aria-selected", on ? "true" : "false");
        });
        paineis.forEach(function (p) { p.hidden = p.dataset.calc !== a.dataset.aba; });
        if (window.history && history.replaceState) history.replaceState(null, "", a.href);
      });
    });
    paineis.forEach(function (painel) {
      if (painel.classList.contains("calc-planilha")) return;   // calculadoras "de planilha": calc_planilha.js
      if (painel.querySelector(".calc-linhas")) { novaLinha(painel); novaLinha(painel); }
      painel.querySelector(".calc-kpis").hidden = true;
      if (painel.dataset.calc === "lucros") { modoLucros(painel, ""); if (campo(painel, "dl_empresa").value) carregarEmpresa(painel); }
      painel.addEventListener("input", function (ev) {
        var t = ev.target;
        if (t.dataset.tipo) filtrar(t);
        if (t.dataset.col === "reais") t.closest("tr").dataset.manual = t.value.trim() ? "1" : "";
        if (t.dataset.campo === "jm_venc" || t.dataset.campo === "jm_pag") diasPelasDatas(painel);
        calcular(painel, false);
      });
      painel.addEventListener("change", function (ev) {
        if (ev.target.dataset.campo === "rt_criterio") ajustarCriterio(painel);
        if (ev.target.dataset.campo === "df_origem_merc") aliquotaInterestadual(painel);
        if (ev.target.dataset.campo === "dl_empresa") { carregarEmpresa(painel); return; }
        if (ev.target.dataset.tipo) formatar(ev.target);
        calcular(painel, false);
      });
      painel.addEventListener("click", function (ev) {
        var b = ev.target.closest("[data-acao]");
        if (!b) return;
        var acao = b.dataset.acao;
        if (acao === "calcular") calcular(painel, true);
        else if (acao === "limpar") limpar(painel);
        else if (acao === "copiar") copiar(painel);
        else if (acao === "exportar") exportar(painel, false);
        else if (acao === "adicionar") novaLinha(painel).querySelector("input").focus();
        else if (acao === "remover") {
          var tbody = b.closest("tbody");
          if (tbody.children.length > 1) b.closest("tr").remove();
          else b.closest("tr").querySelectorAll("input").forEach(function (i) { i.value = ""; });
          calcular(painel, false);
        }
      });
      painel.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" && ev.target.tagName === "INPUT") { ev.preventDefault(); calcular(painel, true); }
      });
    });
  });
})();
