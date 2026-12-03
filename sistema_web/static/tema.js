/* Carregado antes do CSS, sem defer, para aplicar a preferência antes da pintura.
   A chave é por usuário neste navegador. A tela de entrada lembra o último tema usado. */
(function () {
  "use strict";
  var raiz = document.documentElement;
  var chave = "sgcf-tema-" + raiz.dataset.themeUser;
  var entrada = "sgcf-tema-entrada";

  function valido(tema) { return tema === "light" || tema === "dark"; }
  function aplicar(tema) {
    raiz.dataset.theme = valido(tema) ? tema : "dark";
    document.querySelectorAll("[data-tema-alternar]").forEach(function (botao) {
      var claro = raiz.dataset.theme === "light";
      var rotulo = claro ? "Ativar modo escuro" : "Ativar modo claro";
      botao.hidden = false;
      botao.title = rotulo;
      botao.setAttribute("aria-label", rotulo);
      botao.setAttribute("aria-pressed", String(claro));
    });
  }

  var inicial = "dark";
  try {
    inicial = localStorage.getItem(raiz.dataset.themeUser === "visitante" ? entrada : chave);
  } catch (e) { /* Armazenamento bloqueado: alternância continua disponível na página. */ }
  aplicar(inicial);

  document.addEventListener("DOMContentLoaded", function () {
    aplicar(raiz.dataset.theme);
    document.querySelectorAll("[data-tema-alternar]").forEach(function (botao) {
      botao.addEventListener("click", function () {
        var tema = raiz.dataset.theme === "light" ? "dark" : "light";
        aplicar(tema);
        try {
          localStorage.setItem(chave, tema);
          localStorage.setItem(entrada, tema);
        } catch (e) { /* A página mantém a escolha mesmo sem armazenamento. */ }
      });
    });
  });
  window.addEventListener("storage", function (evento) {
    var atual = raiz.dataset.themeUser === "visitante" ? entrada : chave;
    if (evento.key === atual || evento.key === null) aplicar(evento.newValue);
  });
})();
