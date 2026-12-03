/* Agenda de vencimentos (30/11/2026): "marcar todas" do dia ou da obrigação (arquivo próprio: a CSP não permite
   script embutido). Sem JavaScript, as caixas individuais continuam funcionando. */
(function () {
  "use strict";
  document.addEventListener("change", function (ev) {
    var alvo = ev.target;
    if (!alvo || alvo.type !== "checkbox") return;
    var grupo = alvo.getAttribute("data-marcar-grupo"), sub = alvo.getAttribute("data-marcar-sub");
    if (!grupo && !sub) return;
    var sel = grupo ? 'input[name="etapas"][data-grupo="' + grupo + '"]' : 'input[name="etapas"][data-sub="' + sub + '"]';
    document.querySelectorAll(sel).forEach(function (c) { c.checked = alvo.checked; });
    if (grupo) document.querySelectorAll('input[data-marcar-sub^="' + grupo + '|"]').forEach(function (c) { c.checked = alvo.checked; });
  });
})();
