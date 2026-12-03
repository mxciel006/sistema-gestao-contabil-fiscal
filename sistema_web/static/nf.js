/* NF de Serviços (arquivo próprio: a CSP não permite script embutido).
   Enquanto houver documentos na fila de leitura, recarrega a página a cada 4 s — mas só se nada foi editado. */
document.addEventListener("DOMContentLoaded", function () {
  var grade = document.getElementById("grade"), form = document.getElementById("form-grade");
  var editado = false;
  if (form) {
    form.addEventListener("input", function () { editado = true; });
    form.addEventListener("submit", function () { editado = false; });
  }
  if (grade && grade.hasAttribute("data-processando")) {
    setInterval(function () { if (!editado) window.location.reload(); }, 4000);
  }
  window.addEventListener("beforeunload", function (ev) {
    if (editado) { ev.preventDefault(); ev.returnValue = ""; }
  });
});
