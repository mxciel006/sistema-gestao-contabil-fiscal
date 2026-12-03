/* DANFE em lote (Fiscal > Cálculos): os XMLs ficam só nesta aba; o servidor confere/gera e não guarda nada. */
(function () {
  'use strict';
  const root = document.querySelector('#calc-danfe');
  if (!root) return;
  const q = n => root.querySelector('[data-danfe="' + n + '"]');
  let arquivos = [], analise = null, ocupado = false;
  function el(tag, text, parent) { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (parent) parent.append(n); return n; }
  function msg(s, tipo) { q('mensagem').textContent = s; q('mensagem').className = tipo ? 'msg msg-' + tipo : 'dica'; }
  function acoes() {
    q('conferir').disabled = ocupado || !arquivos.length;
    q('zip').disabled = q('pdf').disabled = ocupado || !analise || !analise.notas.length;
  }
  function dados() {
    const fd = new FormData(); fd.append('csrf', root.dataset.csrf);
    arquivos.forEach(f => fd.append('arquivos', f, f.name));
    return fd;
  }
  async function erroDe(r) {
    try { const j = await r.json(); return (j.erros || []).join(' ') || 'Não foi possível concluir.'; }
    catch (e) { return r.status === 413 ? 'Envio acima de 30 MB.' : 'Sessão expirada ou erro no servidor. Recarregue a página.'; }
  }
  function data(iso) { return /^\d{4}-\d{2}-\d{2}$/.test(iso || '') ? iso.split('-').reverse().join('/') : (iso || ''); }
  function valor(v) { const n = Number(v); return v && isFinite(n) ? n.toLocaleString('pt-BR', {minimumFractionDigits: 2, maximumFractionDigits: 2}) : ''; }
  function kpi(rotulo, numero) { const d = el('div', undefined, q('kpis')); d.className = 'kpi'; el('small', rotulo, d); el('strong', String(numero), d); }
  function exibir() {
    const r = analise.resumo;
    q('kpis').textContent = '';
    kpi('Notas a gerar', r.notas); kpi('Com aviso', r.avisos); kpi('Canceladas', r.canceladas); kpi('Não geradas', r.recusados);
    const corpo = q('linhas'); corpo.textContent = '';
    analise.notas.forEach(n => {
      const tr = el('tr', undefined, corpo);
      el('td', n.modelo_nome + ' ' + n.numero + ' / ' + n.serie, tr);
      const ch = el('td', undefined, tr); el('code', n.chave, ch);
      el('td', data(n.emissao), tr);
      el('td', n.emitente, tr);
      el('td', n.destinatario, tr);
      const v = el('td', valor(n.valor), tr); v.className = 'num';
      const s = el('td', n.situacao, tr);
      if (n.avisos.length) { const ul = el('ul', undefined, s); n.avisos.forEach(a => el('li', a, ul)); }
    });
    const rec = q('recusados'); rec.textContent = '';
    analise.recusados.forEach(x => { const tr = el('tr', undefined, rec); el('td', x.arquivo, tr); el('td', x.chave || '', tr); el('td', x.motivo, tr); });
    q('recusados-box').hidden = !analise.recusados.length;
    q('recusados-titulo').textContent = 'Não geradas (' + analise.recusados.length + ')';
    const ign = q('ignorados'); ign.textContent = '';
    analise.ignorados.forEach(x => el('li', x, ign));
    q('ignorados-box').hidden = !analise.ignorados.length;
    q('ignorados-titulo').textContent = 'Ignorados (' + analise.ignorados.length + ')';
    q('resultado').hidden = false;
  }
  async function conferir() {
    if (ocupado || !arquivos.length) return;
    ocupado = true; analise = null; q('resultado').hidden = true; acoes(); msg('Conferindo os XMLs…');
    try {
      const r = await fetch(root.dataset.analisar, {method: 'POST', body: dados()});
      if (!r.ok || r.redirected) throw Error(await erroDe(r));
      analise = await r.json(); exibir();
      msg(analise.notas.length ? 'Conferência concluída. Escolha como baixar.' : 'Nenhuma nota válida para gerar.', analise.notas.length ? '' : 'aviso');
    } catch (e) { msg(e.message, 'erro'); }
    finally { ocupado = false; acoes(); }
  }
  async function baixar(formato) {
    if (ocupado || !analise) return;
    ocupado = true; acoes();
    msg('Gerando ' + analise.notas.length + ' DANFE(s)… pode levar alguns minutos em lotes grandes.');
    try {
      const r = await fetch(root.dataset[formato], {method: 'POST', body: dados()});
      const tipo = r.headers.get('content-type') || '';
      if (!r.ok || r.redirected || !(tipo.includes('application/zip') || tipo.includes('application/pdf'))) throw Error(await erroDe(r));
      const blob = await r.blob(), url = URL.createObjectURL(blob), a = el('a');
      const nome = (r.headers.get('content-disposition') || '').match(/\bfilename="?([^";]+)"?/i);
      a.href = url; a.download = nome ? nome[1].trim() : 'DANFEs.' + formato; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      const falhas = Number(r.headers.get('X-Danfe-Falhas') || 0);
      if (falhas) msg(falhas + ' nota(s) não puderam ser montadas pela biblioteca' + (formato === 'zip' ? ': veja o Relatorio_DANFE.txt no ZIP.' : ': baixe o ZIP para ver o relatório.'), 'aviso');
      else msg('Arquivo gerado.', 'sucesso');
    } catch (e) { msg(e.message, 'erro'); }
    finally { ocupado = false; acoes(); }
  }
  q('arquivos').addEventListener('change', () => {
    const novos = [...q('arquivos').files];
    const total = novos.reduce((s, f) => s + f.size, 0);
    if (novos.length > 300 || total > 30 * 1024 * 1024) { msg('Limite: 300 arquivos e 30 MB por envio (use um .zip).', 'erro'); q('arquivos').value = ''; arquivos = []; }
    else { arquivos = novos; msg(novos.length ? novos.length + ' arquivo(s) selecionado(s). Clique em Conferir XMLs.' : ''); }
    analise = null; q('resultado').hidden = true; acoes();
  });
  q('conferir').addEventListener('click', conferir);
  q('zip').addEventListener('click', () => baixar('zip'));
  q('pdf').addEventListener('click', () => baixar('pdf'));
  q('limpar').addEventListener('click', () => { if (ocupado) return; arquivos = []; analise = null; q('arquivos').value = ''; q('resultado').hidden = true; msg(''); acoes(); });
  acoes();
})();
