/* Sino de notificações e menus suspensos (arquivo próprio: a CSP do sistema não permite script embutido). */
document.addEventListener("DOMContentLoaded", function () {
  var sino = document.querySelector("details.sino");
  if (sino) {
    sino.addEventListener("toggle", function () {
      if (!sino.open) return;
      var badge = sino.querySelector(".badge-notif");
      if (!badge) return;
      badge.remove(); // zera o indicador na hora; o servidor grava como lidas
      fetch(sino.dataset.url, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: "csrf=" + encodeURIComponent(sino.dataset.csrf)
      }).catch(function () { /* sem rede: o indicador volta no próximo carregamento */ });
    });
  }
  // olho da senha (Gerenciar Senhas / Visão Geral): 1º clique mostra, 2º oculta. A consulta ao servidor
  // (registrada no log) acontece só na primeira vez; depois alterna com o valor já recebido.
  var MASCARA = "••••••••••";
  document.querySelectorAll("form.form-olho").forEach(function (form) {
    var caixa = form.closest(".senha-toggle");
    var valor = caixa.querySelector(".senha-valor");
    var botao = form.querySelector(".botao-olho");
    var senha = null;
    function mostrar(texto) {
      valor.textContent = texto;
      valor.classList.remove("senha-oculta");
      valor.classList.add("senha-visivel");
      caixa.classList.add("aberta");
      botao.setAttribute("aria-pressed", "true");
      botao.title = "Ocultar senha";
    }
    function ocultar() {
      valor.textContent = MASCARA;
      valor.classList.add("senha-oculta");
      valor.classList.remove("senha-visivel");
      caixa.classList.remove("aberta");
      botao.setAttribute("aria-pressed", "false");
      botao.title = "Mostrar senha";
    }
    form.addEventListener("submit", function (ev) {
      ev.preventDefault();
      if (botao.getAttribute("aria-pressed") === "true") { ocultar(); return; }
      if (senha !== null) { mostrar(senha); return; }
      botao.disabled = true;
      fetch(form.action, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/x-www-form-urlencoded", "X-Requested-With": "fetch" },
        body: new URLSearchParams(new FormData(form)).toString()
      }).then(function (r) {
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      }).then(function (d) {
        senha = d.disponivel ? d.senha : "indisponível (aparece após o próximo login)";
        mostrar(senha);
      }).catch(function () {
        form.submit(); // sem resposta em JSON: usa a tela normal
      }).finally(function () { botao.disabled = false; });
    });
  });

  // clicar fora fecha o sino e o menu da conta
  document.addEventListener("click", function (ev) {
    document.querySelectorAll("details.suspenso[open]").forEach(function (d) {
      if (!d.contains(ev.target)) d.open = false;
    });
  });
  // avisos (toasts): o x fecha; sucesso/aviso também somem sozinhos pelo CSS
  document.querySelectorAll(".toast-fechar").forEach(function (b) {
    b.addEventListener("click", function () { b.closest(".toast").classList.add("fechado"); });
  });
  // fecha os menus suspensos (Mais filtros / origem) ao clicar fora
  document.addEventListener("click", function (ev) {
    document.querySelectorAll("details.popover[open], details.mais-filtros[open]").forEach(function (d) {
      if (!d.contains(ev.target)) d.removeAttribute("open");
    });
  });

  // Presença Online/Offline (sistema_web/presenca.py): cada aba manda um sinal de vida a cada N segundos e recebe
  // quem está online. Ao fechar/navegar, avisa (sendBeacon) e sai na hora; o sinal não renova a sessão.
  var cfg = document.getElementById("presenca-cfg");
  if (cfg && window.fetch && window.FormData) {
    var aba;
    try {   // um código por aba, mantido entre as páginas da mesma aba
      aba = sessionStorage.getItem("sgcf-aba");
      if (!aba) { aba = Math.random().toString(36).slice(2) + Date.now().toString(36); sessionStorage.setItem("sgcf-aba", aba); }
    } catch (e) { aba = Math.random().toString(36).slice(2); }
    var intervalo = (parseInt(cfg.dataset.intervalo, 10) || 60) * 1000, parado = false, relogio = null;
    var dados = function (saindo) {
      var f = new FormData();
      f.append("csrf", cfg.dataset.csrf); f.append("aba", aba); f.append("marca", String(Date.now()));
      if (saindo) f.append("saindo", "1");
      return f;
    };
    // Sistema atualizado no servidor: avisa quem está com a tela aberta. Não recarrega sozinho para não perder o
    // que a pessoa está digitando.
    var avisarVersao = function (codigo) {
      if (!codigo || !cfg.dataset.codigo || codigo === cfg.dataset.codigo || document.querySelector(".aviso-versao")) return;
      var aviso = document.createElement("div");
      aviso.className = "aviso-versao";
      aviso.setAttribute("role", "status");
      var texto = document.createElement("span");
      texto.textContent = "O sistema foi atualizado. Termine o que está fazendo e atualize a tela.";
      var botao = document.createElement("button");
      botao.type = "button"; botao.className = "botao pequeno"; botao.textContent = "Atualizar agora";
      botao.addEventListener("click", function () { window.location.reload(); });
      aviso.appendChild(texto); aviso.appendChild(botao);
      document.body.appendChild(aviso);
    };
    var aplicar = function (d) {
      avisarVersao(d.codigo);
      var on = {};
      (d.online || []).forEach(function (id) { on[id] = true; });
      document.querySelectorAll("[data-presenca]").forEach(function (el) {
        var o = !!on[el.dataset.presenca];
        el.classList.toggle("pres-on", o); el.classList.toggle("pres-off", !o);
        el.title = o ? "Online" : "Offline";
      });
      var total = document.querySelector("[data-presenca-total]");
      if (total) total.textContent = document.querySelectorAll(".quadro-equipe .pres-on").length;
      if (d.visto) document.querySelectorAll("[data-visto]").forEach(function (el) {
        var t = d.visto[el.dataset.visto];
        if (t) el.textContent = t;
      });
    };
    var parar = function () { parado = true; if (relogio) clearInterval(relogio); };
    var sinal = function () {
      if (parado) return;
      fetch(cfg.dataset.url, { method: "POST", credentials: "same-origin", body: dados(false), redirect: "manual" })
        .then(function (r) {
          if (r.type === "opaqueredirect" || r.status === 400 || r.status === 403) { parar(); return null; } // sessão encerrada
          return r.ok ? r.json() : null;
        })
        .then(function (d) { if (d) aplicar(d); })
        .catch(function () { /* sem rede: tenta no próximo ciclo */ });
    };
    sinal();
    relogio = setInterval(sinal, intervalo);
    window.addEventListener("pagehide", function () {
      if (!parado && navigator.sendBeacon) navigator.sendBeacon(cfg.dataset.url, dados(true));
    });
    window.addEventListener("pageshow", function (ev) {   // voltou pelo botão Voltar (página em cache)
      if (ev.persisted && !parado) sinal();
    });
  }
});

/* Aviso de processamento (30/11/2026): ao enviar um formulário (POST), o botão mostra "Processando…" e um segundo
   clique é ignorado até a página responder. O botão NÃO é desativado (ele carrega o "acao" do formulário); só fica
   marcado. Downloads não trocam de página: o aviso some sozinho depois de alguns segundos. Formulários com
   data-sem-processando ficam de fora. */
(function () {
  "use strict";
  function limpar(form) {
    form.removeAttribute("aria-busy");
    form.classList.remove("processando");
    form.querySelectorAll("[data-texto-original]").forEach(function (b) {
      b.textContent = b.getAttribute("data-texto-original");
      b.removeAttribute("data-texto-original");
      b.classList.remove("processando-botao");
    });
  }
  document.addEventListener("submit", function (ev) {
    var form = ev.target;
    if (ev.defaultPrevented || !form || (form.method || "").toLowerCase() !== "post" || form.hasAttribute("data-sem-processando")) return;
    if (form.getAttribute("aria-busy") === "true") { ev.preventDefault(); return; }
    form.setAttribute("aria-busy", "true");
    form.classList.add("processando");
    var botao = ev.submitter || form.querySelector('button[type="submit"], button:not([type])');
    if (botao && botao.tagName === "BUTTON" && botao.textContent.trim().length > 2) {
      botao.setAttribute("data-texto-original", botao.textContent);
      botao.textContent = "Processando…";
      botao.classList.add("processando-botao");
    }
    setTimeout(function () { limpar(form); }, 12000);
  });
  window.addEventListener("pageshow", function () { document.querySelectorAll("form.processando").forEach(limpar); });
})();
