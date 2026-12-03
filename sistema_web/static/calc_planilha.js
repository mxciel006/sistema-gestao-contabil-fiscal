/* Base comum das calculadoras "de planilha" da tela Cálculos (padrão multi-setor, 01/12/2026).
   Cada calculadora (static/calc_<nome>.js) registra-se com CalcPlanilha.registrar(nome, {ler, calcular, exibir,
   vazio, exemplo, aplicar, temDados, resumo, excel, [novaLinha], [ligar]}) e ganha: listas dinâmicas, etiquetas de situação, rascunho no navegador
   (por usuário), Limpar, Carregar exemplo, Copiar resumo, Imprimir/PDF e Exportar Excel (rota <setor>/calculos/excel).
   Nada vai para o servidor além do Excel pedido pela pessoa. */
(function () {
  "use strict";
  var registradas = {};

  function el(tag, classe, texto) {
    var e = document.createElement(tag);
    if (classe) e.className = classe;
    if (texto !== undefined && texto !== null) e.textContent = texto;
    return e;
  }
  // etiqueta de situação: tipo = ok | erro | aviso | info | neutro
  function etiqueta(texto, tipo) { return el("span", "situacao cp-st cp-st-" + (tipo || "neutro"), texto); }
  function preencher(alvo, filho) { alvo.textContent = ""; if (filho) alvo.appendChild(filho); }

  // ---------------------------------------------------------------- listas dinâmicas
  function corpo(painel, nome) { return painel.querySelector('table[data-lista="' + nome + '"] tbody'); }
  function adicionar(painel, nome) {
    var modelo = document.getElementById("cp-modelo-" + nome);
    var tb = corpo(painel, nome);
    tb.appendChild(modelo.content.cloneNode(true));
    atualizarVazio(painel, nome);
    return tb.lastElementChild;
  }
  function esvaziar(painel, nome) { corpo(painel, nome).textContent = ""; atualizarVazio(painel, nome); }
  function linhas(painel, nome) { return Array.prototype.slice.call(corpo(painel, nome).children); }
  function atualizarVazio(painel, nome) {
    var vazio = painel.querySelector('[data-vazio="' + nome + '"]');
    var tabela = painel.querySelector('table[data-lista="' + nome + '"]');
    var tem = corpo(painel, nome).children.length > 0;
    if (vazio) vazio.hidden = tem;
    if (tabela) tabela.closest(".cp-lista-rolagem").hidden = !tem;
  }

  // ---------------------------------------------------------------- rascunho (só neste navegador, por usuário)
  function chave(nome) { return "sgcf-calc-" + nome + "-" + (document.documentElement.dataset.themeUser || "anon"); }
  function salvarRascunho(nome, estado) { try { window.localStorage.setItem(chave(nome), JSON.stringify(estado)); } catch (e) { /* sem armazenamento */ } }
  function lerRascunho(nome) { try { return JSON.parse(window.localStorage.getItem(chave(nome)) || "null"); } catch (e) { return null; } }
  function apagarRascunho(nome) { try { window.localStorage.removeItem(chave(nome)); } catch (e) { /* idem */ } }

  // ---------------------------------------------------------------- saídas
  function status(painel, msg) { var s = painel.querySelector(".cp-status"); if (s) s.textContent = msg || ""; }
  function copiarTexto(painel, texto) {
    function ok() { status(painel, "Resumo copiado."); }
    function reserva() {   // http://localhost:8000 não é contexto seguro: a API de área de transferência pode não existir
      var t = el("textarea", "sr-only"); t.value = texto; t.setAttribute("readonly", "");
      document.body.appendChild(t); t.select();
      var feito = false;
      try { feito = document.execCommand("copy"); } catch (e) { feito = false; }
      document.body.removeChild(t);
      status(painel, feito ? "Resumo copiado." : "Não foi possível copiar automaticamente.");
    }
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(texto).then(ok, reserva);
    else reserva();
  }
  function imprimir(painel) {
    var fechados = Array.prototype.filter.call(painel.querySelectorAll("details"), function (d) { return !d.open; });
    fechados.forEach(function (d) { d.open = true; });
    document.body.classList.add("imprimindo-calc");
    function depois() {
      fechados.forEach(function (d) { d.open = false; });
      document.body.classList.remove("imprimindo-calc");
      window.removeEventListener("afterprint", depois);
    }
    window.addEventListener("afterprint", depois);
    window.print();
  }
  function exportarExcel(painel, dados) {
    var f = new FormData();
    f.append("csrf", painel.dataset.csrf);
    f.append("dados", JSON.stringify(dados));
    status(painel, "Gerando Excel…");
    fetch(painel.dataset.urlExcel, { method: "POST", credentials: "same-origin", body: f })
      .then(function (r) {
        var tipo = r.headers.get("Content-Type") || "";
        if (r.ok && tipo.indexOf("spreadsheetml") >= 0) return r.blob().then(function (b) {
          var a = el("a"); a.href = URL.createObjectURL(b); a.download = (dados.arquivo || "Calculo") + ".xlsx";
          document.body.appendChild(a); a.click(); a.remove();
          setTimeout(function () { URL.revokeObjectURL(a.href); }, 5000);
          status(painel, "Excel gerado.");
        });
        return r.json().then(function (j) { status(painel, (j.erros || ["Não foi possível gerar o Excel."]).join(" ")); });
      })
      .catch(function () { status(painel, "Falha ao gerar o Excel (sessão expirada ou sem conexão). Recarregue a página."); });
  }

  // ---------------------------------------------------------------- ciclo de vida
  function atualizar(painel, calc) {
    var estado = calc.ler(painel);
    var r = calc.calcular(estado, painel);
    calc.exibir(painel, r, estado);
    painel._ultimo = { estado: estado, r: r };
    salvarRascunho(painel.dataset.calc, estado);
  }
  function iniciar(painel, calc) {
    var rascunho = lerRascunho(painel.dataset.calc);
    if (rascunho) { calc.aplicar(painel, rascunho); status(painel, "Rascunho recuperado deste navegador."); }
    else calc.aplicar(painel, calc.vazio());
    if (calc.ligar) calc.ligar(painel);   // ações próprias da calculadora (ex.: importar XML, histórico)
    atualizar(painel, calc);
    painel.addEventListener("input", function () { atualizar(painel, calc); });
    painel.addEventListener("change", function () { atualizar(painel, calc); });
    painel.addEventListener("click", function (ev) {
      var b = ev.target.closest("[data-acao]");
      if (!b || !painel.contains(b)) return;
      var acao = b.dataset.acao;
      if (acao === "adicionar") {
        var tr = adicionar(painel, b.dataset.lista);
        if (calc.novaLinha) calc.novaLinha(painel, b.dataset.lista, tr);
        atualizar(painel, calc);
        var campo = tr.querySelector("input, select"); if (campo) campo.focus();
      } else if (acao === "remover") {
        var linha = b.closest("tr"), lista = b.closest("table").dataset.lista;
        linha.remove(); atualizarVazio(painel, lista); atualizar(painel, calc);
      } else if (acao === "limpar") {
        if (!window.confirm("Apagar todos os dados desta calculadora (inclusive o rascunho deste navegador)?")) return;
        apagarRascunho(painel.dataset.calc); calc.aplicar(painel, calc.vazio()); atualizar(painel, calc);
        status(painel, "Dados apagados.");
      } else if (acao === "exemplo") {
        if (calc.temDados(painel) && !window.confirm("Substituir os dados atuais pelo exemplo?")) return;
        calc.aplicar(painel, calc.exemplo()); atualizar(painel, calc); status(painel, "Exemplo carregado.");
      } else if (acao === "copiar") {
        copiarTexto(painel, calc.resumo(painel._ultimo.r, painel._ultimo.estado));
      } else if (acao === "imprimir") {
        imprimir(painel);
      } else if (acao === "excel") {
        exportarExcel(painel, calc.excel(painel._ultimo.r, painel._ultimo.estado));
      }
    });
  }

  window.CalcPlanilha = {
    el: el, etiqueta: etiqueta, preencher: preencher, adicionar: adicionar, esvaziar: esvaziar, linhas: linhas,
    atualizarVazio: atualizarVazio,
    registrar: function (nome, calc) { registradas[nome] = calc; }
  };

  document.addEventListener("DOMContentLoaded", function () {
    document.querySelectorAll("section.calc-planilha").forEach(function (painel) {
      var calc = registradas[painel.dataset.calc];
      if (calc) iniciar(painel, calc);
    });
  });
})();
