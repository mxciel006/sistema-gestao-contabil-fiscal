/* Regras de cálculo da calculadora ICMS-ST por NF (Fiscal, 01/12/2026), fiéis à CalculadoraMVA.xlsm (aba ICMS-ST,
   Cálculo MVA Ajustado). JavaScript simples (ES3) de propósito: o mesmo arquivo roda na tela e no teste automático
   (cscript do Windows, tests/test_icmsst_regras.py). Percentuais em % (18 = 18%); valor ausente = null.
   Arredondamento = ROUND(...; 2) do Excel (metade para longe do zero). */
var IcmsstRegras = (function () {
  function vazio(v) { return v === null || v === undefined || v === "" || (typeof v === "number" && isNaN(v)); }
  function r2(x) {
    var s = x < 0 ? -1 : 1;
    var n = parseFloat((Math.abs(x) * 100).toPrecision(15));
    return s * Math.round(n) / 100;
  }
  function num(v) { return vazio(v) ? 0 : v; }

  // MVA ajustado = ((1 + MVA ST) × (1 − interestadual) ÷ (1 − interna) − 1) × 100
  // erro: "" | "ALIQUOTAS" (percentual negativo ou alíquota >= 100%) | "MENOR" (resultado < MVA original: recusado)
  function mvaAjustado(mvaSt, inter, interna) {
    if (vazio(mvaSt) || vazio(inter) || vazio(interna)) return { valor: null, erro: "" };
    if (mvaSt < 0 || inter < 0 || inter >= 100 || interna < 0 || interna >= 100) return { valor: null, erro: "ALIQUOTAS" };
    var v = ((1 + mvaSt / 100) * (1 - inter / 100) / (1 - interna / 100) - 1) * 100;
    return { valor: v, erro: v < mvaSt - 1e-9 ? "MENOR" : "" };
  }

  // cálculo de um item (colunas W:AD da aba ICMS-ST)
  function item(it) {
    var r = { baseProp: null, icmsProp: null, ipi: null, preST: null, baseST: null, icmsST: null, total: null,
              stUnit: null, mva: null, mvaOrigem: "", mvaErro: "", mvaRecusado: null, pendencias: [] };
    var m = mvaAjustado(it.mvaSt, it.aliqInter, it.aliqInterna);
    if (m.erro === "ALIQUOTAS") { r.mvaErro = "ALIQUOTAS"; r.pendencias.push("Verificar alíquotas do MVA"); }
    else if (m.erro === "MENOR") { r.mvaErro = "MENOR"; r.mvaRecusado = m.valor; r.pendencias.push("MVA ajustado menor que a MVA original (recusado)"); }
    else if (m.valor !== null) { r.mva = m.valor; r.mvaOrigem = "calculado"; }
    else if (!vazio(it.mvaAj)) {
      if (it.mvaAj < 0) { r.mvaErro = "ALIQUOTAS"; r.pendencias.push("MVA ajustado negativo"); }
      else { r.mva = it.mvaAj; r.mvaOrigem = "informado"; }
    }
    if (vazio(it.valor)) { r.pendencias.push("Informe o valor dos produtos"); return r; }
    var op = num(it.valor) + num(it.frete) + num(it.seguro) + num(it.despesas) - num(it.desconto);
    r.baseProp = r2(op * (1 - num(it.redProp) / 100));
    if (!vazio(it.aliqProp)) r.icmsProp = r2(r.baseProp * it.aliqProp / 100);
    if (!vazio(it.baseIpi) && !vazio(it.aliqIpi)) r.ipi = r2(it.baseIpi * it.aliqIpi / 100);
    r.preST = r2(op + num(r.ipi));
    if (r.mva !== null && !vazio(it.aliqSt)) r.baseST = r2(r.preST * (1 + r.mva / 100) * (1 - num(it.redSt) / 100));
    if (r.baseST !== null && r.icmsProp !== null) r.icmsST = r2(r2(r.baseST * it.aliqSt / 100) - r.icmsProp);
    if (r.icmsST !== null) r.total = r2(r.preST + r.icmsST);
    if (r.icmsST !== null && !vazio(it.qtd) && it.qtd > 0) r.stUnit = r2(r.icmsST / it.qtd);
    if (r.mva === null && !r.mvaErro) r.pendencias.push("Informe o MVA");
    if (vazio(it.aliqSt)) r.pendencias.push("Informe a alíquota ICMS-ST");
    if (vazio(it.aliqProp)) r.pendencias.push("Informe a alíquota do ICMS próprio (0 se não houver)");
    return r;
  }

  return { r2: r2, vazio: vazio, mvaAjustado: mvaAjustado, item: item };
})();
