/* Regras de cálculo da calculadora Antecipação (Fiscal, 03/12/2026), fiéis à Calculadora_Antecipacao_500_itens.xlsm
   (aba ICMS-ST, "Memória de antecipação", colunas W:AD). JavaScript simples (ES3) de propósito: o mesmo arquivo roda na
   tela e no teste automático (cscript do Windows, tests/test_antecipacao_regras.py). Percentuais em % (18 = 18%);
   valor ausente = null.
   Decisões do usuário (03/12/2026): base recomposta SÓ com o valor dos produtos (frete, seguro, despesas, desconto e IPI
   entram só na operação pré-ST/total final, como na planilha); etapas SEM arredondamento (como a aba principal; a tela
   mostra 2 casas e os totais somam os valores cheios); só a operação pré-ST, o IPI e o total final passam por
   ROUND(...; 2), como nas fórmulas Y, AB e AC da planilha. */
var AntecipacaoRegras = (function () {
  function vazio(v) { return v === null || v === undefined || v === "" || (typeof v === "number" && isNaN(v)); }
  // ROUND(x; 2) do Excel (metade para longe do zero)
  function r2(x) {
    var s = x < 0 ? -1 : 1;
    var n = parseFloat((Math.abs(x) * 100).toPrecision(15));
    return s * Math.round(n) / 100;
  }
  function num(v) { return vazio(v) ? 0 : v; }

  // cálculo de um item: it = {valor, frete, seguro, despesas, desconto, qtd, aliqInter, aliqInterna, baseIpi, aliqIpi}
  function item(it) {
    var r = { icmsInter: null, base: null, icmsDestino: null, diferencial: null, ipi: null, preST: null, total: null,
              unitario: null, erro: "", pendencias: [] };
    // X = J × P
    if (!vazio(it.valor) && !vazio(it.aliqInter)) r.icmsInter = it.valor * it.aliqInter / 100;
    // Z = (J − J × P) ÷ (1 − AH); em branco se faltar dado ou se AH >= 100%
    if (!vazio(it.aliqInterna) && it.aliqInterna >= 100) { r.erro = "INTERNA"; r.pendencias.push("Alíquota interna deve ser menor que 100%"); }
    else if (!vazio(it.valor) && !vazio(it.aliqInter) && !vazio(it.aliqInterna))
      r.base = (it.valor - it.valor * it.aliqInter / 100) / (1 - it.aliqInterna / 100);
    // W = Z × AH; AA = W − X
    if (r.base !== null) r.icmsDestino = r.base * it.aliqInterna / 100;
    if (r.icmsDestino !== null && r.icmsInter !== null) r.diferencial = r.icmsDestino - r.icmsInter;
    // Y = ROUND(R × S; 2)
    if (!vazio(it.baseIpi) && !vazio(it.aliqIpi)) r.ipi = r2(it.baseIpi * it.aliqIpi / 100);
    // AB = ROUND(J + K + L + M − N + Y; 2)
    if (!vazio(it.valor)) r.preST = r2(it.valor + num(it.frete) + num(it.seguro) + num(it.despesas) - num(it.desconto) + num(r.ipi));
    // AC = ROUND(AB + AA; 2)
    if (r.preST !== null && r.diferencial !== null) r.total = r2(r.preST + r.diferencial);
    // AD = AA ÷ O (quantidade > 0)
    if (r.diferencial !== null && !vazio(it.qtd) && it.qtd > 0) r.unitario = r.diferencial / it.qtd;
    if (vazio(it.valor)) r.pendencias.push("Informe o valor dos produtos");
    if (vazio(it.aliqInter)) r.pendencias.push("Informe a alíquota interestadual");
    if (vazio(it.aliqInterna)) r.pendencias.push("Informe a alíquota interna");
    if (vazio(it.qtd) || !(it.qtd > 0)) r.pendencias.push("Quantidade deve ser maior que zero");
    return r;
  }

  return { r2: r2, vazio: vazio, item: item };
})();
