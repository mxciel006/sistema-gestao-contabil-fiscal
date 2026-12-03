/* Central de POPs (arquivo próprio: a CSP não permite script embutido). Botão Imprimir / salvar PDF. */
document.addEventListener("DOMContentLoaded", function () {
  document.querySelectorAll("[data-imprimir]").forEach(function (b) {
    b.addEventListener("click", function () { window.print(); });
  });
});
