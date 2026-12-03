/* Dados fiscais efêmeros por aba: sem localStorage e sem cache de resultados no servidor. */
(function () {
  'use strict';
  const root = document.querySelector('#calc-confronto');
  if (!root) return;
  const q = n => root.querySelector('[data-nfe="' + n + '"]');
  let arquivos = [], resultado = null, pagina = 0, ocupado = false, revisao = 0, grupoAtivo = '';
  const campos = {chave:'Chave NF-e (texto, obrigatória)', operacao:'Operação (0/1 ou Entrada/Saída)', situacao:'Situação / COD_SIT',
    valor:'Valor total', emissao:'Data de emissão', movimento:'Data de entrada/saída', numero:'Número da nota', cnpj:'CNPJ da empresa (não do fornecedor)'};
  function el(tag, text, parent) { const n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (parent) parent.append(n); return n; }
  function msg(s, erro) { q('mensagem').textContent = s; q('mensagem').className = erro ? 'msg msg-erro' : 'dica'; }
  function atualizarAcoes() {
    q('executar').disabled = q('conferir').disabled = ocupado;
    q('excel').disabled = q('word').disabled = ocupado || !resultado;
  }
  function invalidar() { revisao++; resultado = null; q('resultado').hidden = true; atualizarAcoes(); }
  function select(parent, label, opcoes, value, alterar) {
    const l = el('label', label, parent), s = el('select', undefined, l); s.setAttribute('aria-label',label);
    opcoes.forEach(([v,t]) => { const o = el('option', t, s); o.value = v; }); s.value = value;
    s.addEventListener('change', () => alterar(s.value)); return s;
  }
  function configInput(parent, label, value, tipo, alterar) {
    const l = el('label', label, parent), i = el('input', undefined, l); i.type = tipo; i.value = value;
    if (tipo === 'number') { i.min = '1'; i.max = '100'; }
    i.addEventListener('input', () => alterar(i.value)); return i;
  }
  function desconfirmar(a) { a.confirmado = false; if (a.check) a.check.checked = false; invalidar(); }
  function montar(a) {
    const box = el('article', undefined, q('lista')); box.className = 'nfe-arquivo'; a.box = box;
    el('h4', a.file.name, box);
    const remover = el('button', 'Remover arquivo', box); remover.type = 'button'; remover.className = 'botao secundario';
    remover.addEventListener('click', () => { arquivos = arquivos.filter(x => x !== a); box.remove(); invalidar(); });
    const grid = el('div', undefined, box); grid.className = 'nfe-config';
    select(grid, 'Origem', [['busca','Busca NF-e (CSV)'],['escrita','Escrita Fiscal / SPED']], a.config.base, v => { a.config.base=v; a.previa=false; a.mapa.replaceChildren(); a.amostra.replaceChildren(); atualizarControles(); desconfirmar(a); });
    const op = select(grid, 'Operação do arquivo', [['','Usar coluna / SPED'],['Entrada','Entradas'],['Saída','Saídas']], '', v => { a.config.operacao=v; desconfirmar(a); });
    const cat = select(grid, 'Categoria Busca NF-e', [['baixadas','NF-es Baixadas'],['canceladas','NF-es Canceladas'],['denegadas','NF-es Denegadas'],['inutilizadas','NF-es Inutilizadas'],['aguardando','Aguardando download'],['boxe','Não enviadas ao BOX-e'],['nao_baixadas','Não serão baixadas'],['enviadas','Enviadas ao BOX-e']], 'baixadas', v => { a.config.status=v; desconfirmar(a); });
    const sit = select(grid, 'Escrita sem coluna de situação', [['desconhecida','Situação desconhecida'],['ativa','Confirmo: somente ativas'],['cancelada','Confirmo: somente canceladas']], 'desconhecida', v => { a.config.situacao=v; desconfirmar(a); });
    const cab = configInput(grid, 'Linha do cabeçalho (relatórios)', 1, 'number', v => { a.config.cabecalho=v; a.previa=false; desconfirmar(a); });
    const sep = select(grid, 'Separador CSV', [[';','Ponto e vírgula'],[',','Vírgula'],['\t','Tabulação']], ';', v => { a.config.separador=v; a.previa=false; desconfirmar(a); });
    const dec = select(grid, 'Separador decimal (texto)', [[',','Vírgula: 1.234,56'],['.','Ponto: 1234.56']], ',', v => { a.config.decimal=v; desconfirmar(a); });
    function atualizarControles() {
      const txt=a.file.name.toLowerCase().endsWith('.txt');
      op.parentElement.hidden=txt; cat.parentElement.hidden=a.config.base!=='busca' || txt;
      sit.parentElement.hidden=a.config.base!=='escrita' || txt; cab.parentElement.hidden=txt;
      sep.parentElement.hidden=!a.file.name.toLowerCase().endsWith('.csv'); dec.parentElement.hidden=txt;
    }
    atualizarControles();
    a.folhas = el('div', undefined, box);
    const preview = el('button', 'Ler prévia / atualizar mapeamento', box); preview.type='button'; preview.className='botao secundario';
    a.mapa = el('div', undefined, box); a.amostra = el('div', undefined, box); a.amostra.className='nfe-amostra';
    const l = el('label', undefined, box); l.className='nfe-confirmar'; a.check = el('input', undefined, l); a.check.type='checkbox';
    el('span', 'Conferi origem, operação, categoria e mapeamento deste arquivo.', l);
    a.check.addEventListener('change', () => { a.confirmado=a.check.checked; invalidar(); });
    preview.addEventListener('click', async () => {
      if (ocupado) return;
      const rev = revisao; preview.disabled=true;
      try {
        const fd = new FormData(); fd.append('csrf',root.dataset.csrf); fd.append('arquivo',a.file); fd.append('config',JSON.stringify(a.config));
        const r = await fetch(root.dataset.previa,{method:'POST',body:fd}); const j = await resposta(r);
        if (!arquivos.includes(a) || revisao !== rev) return;
        desconfirmar(a); a.previa=true; a.config.mapa={}; a.mapa.replaceChildren(); a.amostra.replaceChildren(); a.folhas.replaceChildren();
        if (j.folhas.length) select(a.folhas,'Aba da planilha',j.folhas.map(s => [s,s]),a.config.folha || j.folhas[0],v => { a.config.folha=v; a.previa=false; desconfirmar(a); });
        if (j.sped) el('p','SPED Fiscal: operação e situação vêm do C100; CNPJ e período serão validados na execução.',a.mapa);
        else {
          a.mapa.className='nfe-mapa';
          Object.entries(campos).filter(([k]) => k!=='situacao' || a.config.base==='escrita').forEach(([k,t]) => select(a.mapa,t,[['','Não disponível / não mapear'],...j.colunas.map((c,i) => [String(i),(i+1)+'. '+c])],'',v => { if (v==='') delete a.config.mapa[k]; else a.config.mapa[k]=Number(v); desconfirmar(a); }));
          const table = el('table',undefined,a.amostra), tr = el('tr',undefined,el('thead',undefined,table));
          j.colunas.forEach(c => el('th',c,tr)); const body=el('tbody',undefined,table);
          j.amostra.forEach(row => { const tr=el('tr',undefined,body); row.forEach(c => el('td',c,tr)); });
        }
        msg('Prévia lida. Confira as opções e confirme o arquivo.');
      } catch(e) { a.previa=false; desconfirmar(a); msg(e.message,true); }
      finally { preview.disabled=false; }
    });
  }
  async function resposta(r) {
    if (r.redirected) throw Error('Sessão encerrada. Recarregue e entre novamente.');
    if (!(r.headers.get('content-type') || '').includes('application/json')) throw Error('Envio recusado ou sessão expirada. Confira os limites e recarregue se necessário.');
    const j=await r.json(); if (!r.ok) throw Error((j.erros || ['Não foi possível processar.']).join(' ')); return j;
  }
  function dados(automatico) {
    const fd=new FormData();
    fd.append('csrf',root.dataset.csrf);
    for (const file of q('xmls').files) fd.append('xmls', file);
    if (automatico) {
      const busca = q('busca-rapida').files[0], sped = q('sped-rapido').files[0];
      if (!busca || !sped) throw Error('Selecione os dois arquivos antes de conferir.');
      if (busca.size > 10*1024*1024 || sped.size > 10*1024*1024) throw Error('Cada arquivo pode ter até 10 MB.');
      fd.append('modo', 'automatico');
      const extras = [...q('complementares').files];
      if (extras.length > 4) throw Error('Envie no máximo 4 CSVs complementares.');
      if (extras.some(f => f.size > 10*1024*1024)) throw Error('Cada arquivo pode ter até 10 MB.');
      fd.append('arquivos', busca);
      fd.append('arquivos', sped);
      extras.forEach(f => fd.append('arquivos', f));
      return fd;
    }
    if (arquivos.length < 2 || arquivos.some(a => !a.previa || !a.confirmado)) throw Error('Leia a prévia e confirme cada arquivo. Envie as duas bases.');
    if (!q('cnpj').value || !q('competencia').value) throw Error('Informe CNPJ e competência.');
    fd.append('cnpj',q('cnpj').value); fd.append('competencia',q('competencia').value);
    arquivos.forEach(a => fd.append('arquivos',a.file)); fd.append('configs',JSON.stringify(arquivos.map(a => a.config))); return fd;
  }
  function dataBR(datas) {
    return datas.replace(/\b(\d{4})-(\d{2})-(\d{2})\b/g, '$3/$2/$1');
  }
  function normalizarBusca(texto) {
    return texto.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
  }
  function tabela() {
    if (!resultado) return;
    const busca=normalizarBusca(q('pesquisa').value), op=q('operacao').value;
    const natureza=q('natureza').value, motivo=q('motivo').value;
    const buscaDoc = /^\d[\d./\s-]*$/.test(busca) ? busca.replace(/\D/g, '') : '';
    const rows=resultado.resultados.filter(r => {
      if ((op && r.operacao !== op) || (grupoAtivo && r.grupo !== grupoAtivo)) return false;
      if ((natureza && r.natureza !== natureza) || (motivo && r.motivo_rotulo !== motivo)) return false;
      if (!busca || (buscaDoc && r.documento_participante.includes(buscaDoc))) return true;
      return normalizarBusca([r.chave,r.numero,r.emissao,r.emissao_sped,r.movimento,dataBR(r.emissao),dataBR(r.emissao_sped),dataBR(r.movimento),
        r.competencia,r.status,r.participante,r.documento_formatado,r.motivo,r.motivo_rotulo].join(' ')).includes(busca);
    });
    root.querySelectorAll('[data-grupo-nfe]').forEach(botao => {
      botao.setAttribute('aria-pressed', String(botao.dataset.grupoNfe === grupoAtivo && (!op || botao.dataset.operacaoNfe === op)));
    });
    const pages=Math.max(1,Math.ceil(rows.length/100)); pagina=Math.min(pagina,pages-1); q('linhas').replaceChildren();
    rows.slice(pagina*100,pagina*100+100).forEach(r => {
      const tr=el('tr',undefined,q('linhas'));
      el('td', r.operacao+' / '+r.numero, tr);
      el('td', r.chave, tr);
      const participante = el('td', undefined, tr);
      participante.className = 'nfe-participante';
      el('strong', r.participante, participante);
      const tipo = r.documento_participante.length === 11 ? 'CPF ' : r.documento_participante ? 'CNPJ ' : '';
      el('small', tipo+r.documento_formatado, participante);
      el('small', r.referencia_participante, participante);
      const selo = el('span', r.status, el('td', undefined, tr));
      selo.className = 'nfe-selo';
      selo.dataset.resultadoNfe = r.grupo;
      const motivoTd = el('td', undefined, tr);
      motivoTd.className = 'nfe-motivo';
      if (r.motivo_codigo) {
        const badge = el('span', r.motivo_rotulo, motivoTd);
        badge.className = 'nfe-motivo-selo';
        badge.dataset.natureza = r.natureza;
        badge.title = r.natureza_rotulo;
        el('strong', r.motivo, motivoTd);
        el('small', r.explicacao, motivoTd);
      } else {
        el('small', '—', motivoTd);
      }
      [(r.valor_busca || '—')+' / '+(r.valor_escrita || '—'),
        'Busca '+(dataBR(r.emissao) || '—')+' · DT_DOC '+(dataBR(r.emissao_sped) || '—')+' · DT_E_S '+(dataBR(r.movimento) || '—')].forEach(c => el('td',c,tr));
    });
    q('contagem').textContent=rows.length+' documentos · página '+(pagina+1)+' de '+pages+' · 100 por página. Excel inclui todos os resultados.';
    q('anterior').disabled=pagina===0; q('proxima').disabled=pagina>=pages-1;
  }
  function exibir() {
    q('resultado').hidden=false; q('kpis').replaceChildren();
    const rotulos = {
      '': ['Todas', 'Notas analisadas'],
      busca: ['Só no Busca NF-e', 'Faltando no SPED'],
      sped: ['Só no SPED', 'Faltando no Busca NF-e'],
    };
    for (const [op, grupos] of Object.entries(resultado.resumo.por_operacao)) {
      el('h3', op === 'Entrada' ? 'Entradas' : 'Saídas', q('kpis'));
      if (resultado.automatico && op !== resultado.operacao) {
        el('p', 'Operação fora do CSV enviado.', q('kpis'));
        continue;
      }
      const grid = el('div', undefined, q('kpis'));
      grid.className = 'nfe-cards';
      for (const [grupo, [titulo, detalhe]] of Object.entries(rotulos)) {
        const total = grupo ? grupos[grupo] : Object.values(grupos).reduce((a, b) => a+b, 0);
        const card = el('button', undefined, grid);
        card.type = 'button';
        card.className = 'nfe-filtro';
        card.dataset.grupoNfe = grupo;
        card.dataset.operacaoNfe = op;
        el('span', titulo, card).className = 'nfe-card-titulo';
        el('strong', String(total), card);
        el('span', detalhe, card).className = 'nfe-card-detalhe';
        card.addEventListener('click', () => {
          q('operacao').value = op;
          grupoAtivo = grupo;
          pagina = 0;
          tabela();
        });
      }
    }
    quadroDiagnostico();
    abordagem();
    q('avisos').textContent=resultado.avisos.join(' '); q('avisos').hidden=!resultado.avisos.length;
    q('invalidadas-titulo').textContent=resultado.erros.length+' linhas inválidas (excluídas do cruzamento)'; q('invalidadas').replaceChildren();
    resultado.erros.slice(0,200).forEach(e => el('p',e.arquivo+':'+e.linha+' — '+e.motivo,q('invalidadas')));
    if(resultado.erros.length>200) el('p','Veja todas as linhas inválidas no Resumo do Excel.',q('invalidadas'));
    pagina=0; tabela();
  }
  function quadroDiagnostico() {
    const quadro = resultado.resumo.quadro || [], box = q('quadro');
    box.replaceChildren(); box.hidden = !quadro.length;
    const motivos = [...new Set(resultado.resultados.map(r => r.motivo_rotulo).filter(Boolean))].sort();
    q('motivo').replaceChildren(); el('option', 'Todos', q('motivo')).value = '';
    motivos.forEach(m => { el('option', m, q('motivo')).value = m; });
    q('natureza').value = ''; q('motivo').value = '';
    if (!quadro.length) return;
    el('h3', 'Quadro diagnóstico por causa', box);
    el('p', 'Motivo provável de cada divergência, pela chave de 44 dígitos, pelo C100 e pelas listagens do Busca NF-e. Clique para filtrar.', box).className = 'dica';
    const grupos = {busca: 'Só no Busca NF-e', sped: 'Só no SPED', bateu: 'Bateu (com ressalva)'};
    const lista = el('div', undefined, box); lista.className = 'nfe-quadro';
    quadro.forEach(c => {
      const b = el('button', undefined, lista); b.type = 'button'; b.className = 'nfe-causa'; b.dataset.natureza = c.natureza;
      el('strong', String(c.quantidade), b);
      const texto = el('span', undefined, b);
      el('span', c.natureza_rotulo + ' · ' + c.operacao + ' · ' + grupos[c.grupo], texto).className = 'nfe-causa-grupo';
      el('span', c.motivo, texto).className = 'nfe-causa-titulo';
      el('span', c.orientacao, texto).className = 'nfe-causa-orientacao';
      b.addEventListener('click', () => {
        q('operacao').value = c.operacao; grupoAtivo = c.grupo; q('natureza').value = ''; q('motivo').value = c.motivo_rotulo;
        pagina = 0; tabela();
      });
    });
  }
  let canal = 'whatsapp';
  function abordagem() {
    const a = resultado.abordagem, box = q('abordagem');
    box.hidden = !a;
    if (!a) return;
    box.open = false;  // começa recolhida a cada confronto: abre só quando o colaborador clica
    const plural = (n, s, p) => n + ' ' + (n === 1 ? s : p);
    q('abordagem-resumo').textContent = a.acionar
      ? plural(a.topicos.length, 'ponto', 'pontos') + ' · ' + plural(a.itens, 'nota', 'notas') + ' para confirmar com o cliente'
      : 'Não há necessidade de acionar o cliente';
    q('abordagem-resumo').dataset.acionar = String(a.acionar);
    q('abordagem-aviso').hidden = a.acionar; q('abordagem-aviso').textContent = a.aviso || '';
    q('abordagem-conteudo').hidden = !a.acionar;
    box.querySelector('.nfe-abordagem-canais').hidden = !a.acionar;
    q('abordagem-copiado').textContent = '';
    mostrarCanal();
  }
  function mostrarCanal() {
    const a = resultado && resultado.abordagem;
    if (!a || !a.acionar) return;
    root.querySelectorAll('.nfe-canal').forEach(b => b.setAttribute('aria-selected', String(b.dataset.canal === canal)));
    q('abordagem-assunto-campo').hidden = canal !== 'email';
    q('abordagem-assunto').value = a.email_assunto;
    q('abordagem-texto').value = canal === 'email' ? a.email_corpo : a.whatsapp;
    q('abordagem-copiado').textContent = '';
  }
  async function copiar(campo, botao) {
    const texto = q(campo).value;
    let ok = false;
    try { await navigator.clipboard.writeText(texto); ok = true; }
    catch (e) {  // http sem contexto seguro: seleciona e usa o comando de cópia do navegador
      q(campo).select();
      try { ok = document.execCommand('copy'); } catch (e2) { ok = false; }
    }
    const rotulo = botao.dataset.rotulo || (botao.dataset.rotulo = botao.textContent);
    botao.textContent = ok ? 'Copiado!' : 'Selecione e copie (Ctrl+C)';
    botao.classList.toggle('nfe-ok', ok);
    q('abordagem-copiado').textContent = ok ? 'Texto copiado para a área de transferência.' : '';
    clearTimeout(botao._t); botao._t = setTimeout(() => { botao.textContent = rotulo; botao.classList.remove('nfe-ok'); }, 2000);
  }
  root.querySelectorAll('.nfe-canal').forEach(b => b.addEventListener('click', () => { canal = b.dataset.canal; mostrarCanal(); }));
  root.querySelectorAll('[data-copiar]').forEach(b => b.addEventListener('click', () => copiar(b.dataset.copiar, b)));
  const exportacoes = {
    excel: {tipo: 'spreadsheetml.sheet', nome: 'Excel', reserva: 'Confronto_NFe.xlsx'},
    word: {tipo: 'wordprocessingml.document', nome: 'Word', reserva: 'Correcao_NFe.docx'},
  };
  async function executar(automatico = false, formato = '') {
    if (ocupado) return;
    let fd; try { fd=dados(automatico); } catch(e) { msg(e.message,true); return; }
    const exportacao = exportacoes[formato], rev = revisao;
    ocupado = true;
    atualizarAcoes();
    msg(exportacao ? `Gerando ${exportacao.nome}…` : 'Confrontando as bases…');
    try {
      const r = await fetch(root.dataset[formato || 'executar'], {method:'POST', body:fd});
      if (exportacao && r.ok && !r.redirected && (r.headers.get('content-type') || '').includes(exportacao.tipo)) {
        const blob = await r.blob();
        if (rev !== revisao) throw Error('Configuração alterada durante a exportação. Execute novamente.');
        const url = URL.createObjectURL(blob), a = el('a');
        const nome = (r.headers.get('content-disposition') || '').match(/\bfilename="?([^";]+)"?/i);
        a.href = url;
        a.download = nome ? nome[1].trim() : exportacao.reserva;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        msg(`${exportacao.nome} gerado.`);
      } else {
        const j=await resposta(r); if(rev!==revisao) throw Error('Configuração alterada durante a execução. Execute novamente.');
        resultado=j; resultado.automatico=automatico;
        grupoAtivo = '';
        q('operacao').value = automatico ? j.operacao : '';
        exibir();
        msg(!automatico ? 'Confronto concluído.' : `Conferência de ${j.operacao.toLowerCase()} · ${j.competencia} concluída.`);
      }
    } catch(e) { msg(e.message,true); }
    finally { ocupado = false; atualizarAcoes(); }
  }
  q('arquivos').addEventListener('change', () => {
    const files=[...q('arquivos').files]; q('arquivos').value='';
    if(arquivos.length+files.length>16 || files.some(f => f.size>10*1024*1024) || [...arquivos.map(a => a.file),...files].reduce((s,f) => s+f.size,0)>30*1024*1024) { msg('Limite: 16 arquivos, 10 MB cada e 30 MB no total.',true); return; }
    files.forEach(file => { const a={file,config:{base:file.name.toLowerCase().endsWith('.txt')?'escrita':'busca',status:'baixadas',cabecalho:1,decimal:',',separador:';',situacao:'desconhecida'},confirmado:false,previa:false}; arquivos.push(a); montar(a); }); invalidar();
  });
  q('conferir').addEventListener('click', () => executar(true));
  q('executar').addEventListener('click', () => executar(false));
  for (const formato of Object.keys(exportacoes)) {
    q(formato).addEventListener('click', () => executar(resultado.automatico, formato));
  }
  ['busca-rapida','sped-rapido','complementares','xmls'].forEach(n => q(n).addEventListener('change', invalidar));
  ['cnpj','competencia'].forEach(n => q(n).addEventListener('input',invalidar));
  ['operacao','natureza','motivo','pesquisa'].forEach(n => q(n).addEventListener('input',() => { pagina=0; tabela(); }));
  q('anterior').addEventListener('click',() => { pagina--; tabela(); }); q('proxima').addEventListener('click',() => { pagina++; tabela(); });
  function limpar() {
    arquivos=[]; q('busca-rapida').value=''; q('sped-rapido').value=''; q('complementares').value=''; q('xmls').value='';
    q('lista').replaceChildren(); invalidar(); msg('Sessão limpa.');
  }
  q('limpar').addEventListener('click',limpar);
  window.addEventListener('pagehide',limpar);
})();
