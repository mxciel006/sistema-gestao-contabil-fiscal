/* Chat interno do Sistema (arquivo próprio: a CSP não permite script embutido).
   Tempo real por polling curto: conversa aberta a cada 2,5 s; contador/notificação a cada 15 s.
   Componente da tela /chat (3 colunas no estilo do Linear, 01/12/2026); nas demais telas só o contador e o alerta no
   item "Chat" do menu (sem balão).
   Todo texto vindo do servidor entra com textContent (nunca innerHTML). */
(function () {
  "use strict";
  var cfg, EU, ADMIN, CSRF, REACOES, AVISO;
  var cursor = 0, avisadoLocal = 0, totalNaoLidas = 0, tituloOriginal = document.title, piscando = null, instancias = [];

  function el(tag, cls, txt) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (txt !== undefined && txt !== null) e.textContent = txt;
    return e;
  }
  function get(url) {
    return fetch(url, { credentials: "same-origin", redirect: "manual" }).then(function (r) {
      if (r.type === "opaqueredirect") throw new Error("sessao");
      return r.json();
    });
  }
  function post(url, dados) {
    var f = dados instanceof FormData ? dados : new FormData();
    if (!(dados instanceof FormData)) Object.keys(dados || {}).forEach(function (k) {
      [].concat(dados[k]).forEach(function (v) { f.append(k, v); });
    });
    f.append("csrf", CSRF);
    return fetch(url, { method: "POST", credentials: "same-origin", body: f, redirect: "manual" }).then(function (r) {
      if (r.type === "opaqueredirect") throw new Error("sessao");
      return r.json();
    });
  }
  function hora(em) {
    if (!em) return "";
    var d = em.slice(0, 10), h = em.slice(11, 16), hoje = new Date();
    var iso = hoje.getFullYear() + "-" + String(hoje.getMonth() + 1).padStart(2, "0") + "-" + String(hoje.getDate()).padStart(2, "0");
    return d === iso ? h : em.slice(8, 10) + "/" + em.slice(5, 7) + " " + h;
  }
  function tamanho(n) { return n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB"; }
  // Foto de perfil (30/11/2026): mapa id -> URL da imagem escolhida (data-fotos do chat-cfg); sem foto, iniciais
  var FOTOS = {};
  function avatar(classe, nome, uid, texto) {
    var a = el("span", "avatar " + classe);
    var url = uid ? FOTOS[uid] : null;
    if (url) { var img = el("img", "avatar-img"); img.src = url; img.alt = ""; a.appendChild(img); }
    else a.textContent = texto !== undefined ? texto : iniciais(nome);
    return a;
  }
  function iniciais(nome) {
    var p = (nome || "?").trim().split(/\s+/);
    return ((p[0] || "?")[0] + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase();
  }

  // ---------------------------------------------------------------- som e notificação
  // Som: o contexto de áudio nasce com a página; se o navegador o deixar suspenso (regra de autoplay), o primeiro
  // clique/tecla o libera. O atalho Sistema já abre com --autoplay-policy=no-user-gesture-required.
  var audio = null;
  function liberarAudio() {
    if (!audio && window.AudioContext) { try { audio = new AudioContext(); } catch (e) { audio = null; } }
    if (audio && audio.state === "suspended") { try { audio.resume(); } catch (e) { /* sem áudio */ } }
  }
  liberarAudio();
  ["pointerdown", "keydown", "click"].forEach(function (ev) { document.addEventListener(ev, liberarAudio, true); });

  // Cada mensagem avisa UMA vez, mesmo com várias abas/janelas do Sistema abertas: o maior id já avisado fica no
  // localStorage (por usuário); a aba que avisa primeiro grava e as outras ignoram.
  function jaAvisado() {
    try { return parseInt(localStorage.getItem("sgcf-chat-avisado-" + EU), 10) || 0; } catch (e) { return avisadoLocal; }
  }
  function marcarAvisado(id) {
    avisadoLocal = Math.max(avisadoLocal, id);
    try { localStorage.setItem("sgcf-chat-avisado-" + EU, String(Math.max(jaAvisado(), id))); } catch (e) { /* só nesta aba */ }
  }

  // Avisos do Windows (27/11/2026). Só existem em "contexto seguro": o atalho Sistema abre o http://localhost:8000 com a
  // exceção do navegador (instalacao/atalho.ps1); numa aba comum em http ficam o som, o título e o favicon.
  function podeAvisar() { return window.isSecureContext && "Notification" in window; }
  function semFoco() { return document.hidden || !document.hasFocus(); }
  function pedirPermissao(depois) {     // só a partir de um clique no botão (o navegador exige um gesto)
    if (!podeAvisar() || Notification.permission !== "default") return;
    try {
      var p = Notification.requestPermission(function () { if (depois) depois(); });
      if (p && p.then) p.then(function () { if (depois) depois(); });
    } catch (e) { /* sem suporte */ }
  }
  function botaoAvisos() {
    // link discreto, só enquanto a permissão ainda não foi pedida
    if (!podeAvisar() || Notification.permission !== "default") return null;
    var b = el("button", "botao-link chat-ativar-avisos", "🔔 Ativar avisos do Windows");
    b.type = "button";
    b.title = "Mostra um aviso do Windows e um número no ícone quando chegar mensagem com a janela minimizada";
    b.addEventListener("click", function () {
      pedirPermissao(function () {
        document.querySelectorAll(".chat-ativar-avisos").forEach(function (x) {
          if (Notification.permission !== "default") x.remove();
        });
      });
    });
    return b;
  }

  // número de não lidas: no ícone da barra de tarefas (Badging API, quando o navegador mostra), no favicon e no título
  var faviconOriginal = null, imgIcone = null;
  function desenharFavicon(total) {
    var link = document.querySelector("link[rel~='icon']");
    if (!link) return;
    if (faviconOriginal === null) faviconOriginal = link.href;
    if (!total) { link.href = faviconOriginal; return; }
    function pintar() {
      try {
        var c = document.createElement("canvas"); c.width = c.height = 64;
        var x = c.getContext("2d");
        x.drawImage(imgIcone, 0, 0, 64, 64);
        x.fillStyle = "#e11d48"; x.beginPath(); x.arc(44, 20, 20, 0, 2 * Math.PI); x.fill();
        x.fillStyle = "#fff"; x.font = "bold " + (total > 9 ? 22 : 28) + "px Arial"; x.textAlign = "center"; x.textBaseline = "middle";
        x.fillText(total > 99 ? "99" : String(total), 44, 21);
        link.href = c.toDataURL("image/png");
      } catch (e) { /* sem canvas */ }
    }
    if (imgIcone && imgIcone.complete) { pintar(); return; }
    imgIcone = new Image();
    imgIcone.onload = pintar;
    imgIcone.src = faviconOriginal;
  }
  function marcarIcone(total) {
    if ("setAppBadge" in navigator) {
      try { (total ? navigator.setAppBadge(total) : navigator.clearAppBadge()).catch(function () {}); } catch (e) { /* sem suporte */ }
    }
    desenharFavicon(total);
    if (!piscando) document.title = total ? "(" + (total > 99 ? "99+" : total) + ") " + tituloOriginal : tituloOriginal;
  }
  function som() {
    liberarAudio();
    if (!audio || audio.state !== "running") return;
    try {
      [660, 880].forEach(function (f, i) {
        var o = audio.createOscillator(), g = audio.createGain(), t = audio.currentTime + i * 0.13;
        o.frequency.value = f; g.gain.setValueAtTime(0.0001, t);
        g.gain.exponentialRampToValueAtTime(0.18, t + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t + 0.12);
        o.connect(g); g.connect(audio.destination); o.start(t); o.stop(t + 0.13);
      });
    } catch (e) { /* sem áudio */ }
  }
  function notificar(m) {
    var titulo = m.autor + (m.onde ? " em " + m.onde : "");
    // aviso do Windows só com a janela sem foco (minimizada, atrás de outra ou em outra aba)
    if (semFoco() && podeAvisar() && Notification.permission === "granted") {
      try {
        var n = new Notification(titulo, { body: m.trecho, tag: "sgcf-chat-" + m.conversa,
                                           icon: "/static/sgcf_simbolo.png" });
        n.onclick = function () { window.focus(); abrirConversaGlobal(m.conversa); n.close(); };
      } catch (e) { /* cai no título piscando */ }
    }
    if (semFoco() && !piscando) {            // título piscando até a janela voltar ao foco
      var alterna = false;
      piscando = setInterval(function () {
        document.title = (alterna = !alterna) ? "💬 Nova mensagem de " + m.autor : tituloOriginal;
      }, 1200);
    }
  }
  function voltouAoFoco() {
    if (document.hidden || !document.hasFocus()) return;
    if (piscando) { clearInterval(piscando); piscando = null; marcarIcone(totalNaoLidas); }
    // a conversa aberta marca as mensagens como lidas em ~2,5 s; depois disso o número do ícone é recalculado
    if (cfg) setTimeout(novidades, 3000);
  }
  document.addEventListener("visibilitychange", voltouAoFoco);
  window.addEventListener("focus", voltouAoFoco);

  // ---------------------------------------------------------------- contador global
  function atualizarBadges(total) {
    totalNaoLidas = total;
    marcarIcone(total);
    document.querySelectorAll("[data-chat-badge]").forEach(function (b) {
      b.textContent = total > 99 ? "99+" : String(total);
      b.hidden = !total;
    });
    // item "Chat" do menu brilha e pulsa enquanto houver mensagem não lida (sem balão flutuante, 26/11/2026)
    document.querySelectorAll("[data-chat-menu]").forEach(function (m) {
      m.classList.toggle("chat-alerta", total > 0);
      m.title = total ? total + " mensagem(ns) não lida(s)" : "";
    });
  }
  function novidades() {
    get(cfg.dataset.urlNovidades + "?desde=" + cursor).then(function (d) {
      var antes = cursor;
      cursor = d.cursor;
      atualizarBadges(d.total);
      instancias.forEach(function (ui) { ui.naoLidas(d.por_conversa); });
      if (antes) {
        // só mensagem nova de OUTRA pessoa (o servidor já tira as próprias), ainda não avisada, e só se a pessoa não
        // estiver olhando essa conversa com a janela em foco
        var visiveis = instancias.filter(function (ui) { return ui.aberta && ui.visivel(); }).map(function (ui) { return ui.aberta; });
        var limite = jaAvisado();
        var novas = d.novas.filter(function (m) {
          return m.id > limite && m.id > avisadoLocal && (visiveis.indexOf(m.conversa) < 0 || semFoco());
        });
        d.novas.forEach(function (m) { marcarAvisado(m.id); });
        if (novas.length) { som(); notificar(novas[0]); }
      } else {
        marcarAvisado(d.cursor);   // ao abrir a página não avisa o que chegou antes (já está no número do ícone)
      }
    }).catch(function () { /* sem rede ou sessão encerrada */ });
  }
  function abrirConversaGlobal(cid) {
    var alvo = instancias[0];
    if (!alvo) { window.location.href = "/chat?c=" + cid; return; }
    alvo.abrir(cid);
  }

  // ---------------------------------------------------------------- ícones (traço fino, estilo Lucide, como icones.py)
  // Redesenho de 01/12/2026 no estilo do Linear (pedido do usuário): 3 colunas (navegação, lista, conversa). Só a
  // montagem da tela mudou; rotas, polling, contadores, presença, notificações e leitura são os mesmos.
  var SVGNS = "http://www.w3.org/2000/svg";
  var ICO = {
    busca: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    escrever: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    caixa: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.1 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.9A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.1z"/>',
    naoLida: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="3.5"/>',
    olho: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    fixar: '<path d="M12 17v5"/><path d="M9 3h6l-1 6 4 4H6l4-4z"/>',
    grupo: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.5 3-5.5 6.5-5.5s6.5 2 6.5 5.5"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.6c2 .7 3.5 2.4 3.5 5.4"/>',
    seta: '<path d="m6 9 6 6 6-6"/>',
    voltar: '<path d="m15 18-6-6 6-6"/>',
    menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
    clipe: '<path d="m21 11-8.5 8.5a5 5 0 0 1-7-7L14 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L15 7"/>',
    enviar: '<path d="M3 11 21 4l-7 17-3-7z"/><path d="M11 14 21 4"/>',
    responder: '<path d="M9 14 4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 6 6v5"/>',
    reagir: '<circle cx="12" cy="12" r="9"/><path d="M8.5 14a4 4 0 0 0 7 0M9 9.5h.01M15 9.5h.01"/>',
    editar: '<path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    lixo: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    fechar: '<path d="M18 6 6 18M6 6l12 12"/>',
    mais: '<path d="M12 5v14M5 12h14"/>',
    cadeado: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    engrenagem: '<circle cx="12" cy="12" r="3.5"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1"/>',
    arquivo: '<path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8z"/><path d="M14 3v5h5"/>'
  };
  function ic(nome, cls) {
    var s = document.createElementNS(SVGNS, "svg");
    s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); s.setAttribute("focusable", "false");
    s.setAttribute("class", "ic chat-ic" + (cls ? " " + cls : ""));
    s.innerHTML = ICO[nome] || "";   // só caminhos fixos deste arquivo (nunca texto do servidor)
    return s;
  }
  function botaoIc(nome, titulo, cls) {
    var b = el("button", "chat-bt-ic" + (cls ? " " + cls : "")); b.type = "button";
    b.title = titulo; b.setAttribute("aria-label", titulo); b.appendChild(ic(nome));
    return b;
  }
  function relativo(em) {   // 5m, 1h, 1d (o servidor manda AAAA-MM-DD HH:MM:SS, hora local)
    if (!em) return "";
    var t = new Date(em.replace(" ", "T")).getTime();
    if (isNaN(t)) return "";
    var min = Math.floor((Date.now() - t) / 60000);
    if (min < 1) return "agora";
    if (min < 60) return min + "m";
    if (min < 1440) return Math.floor(min / 60) + "h";
    if (min < 43200) return Math.floor(min / 1440) + "d";
    return em.slice(8, 10) + "/" + em.slice(5, 7);
  }
  // preferências só deste navegador (por usuário): conversas fixadas e seções recolhidas
  function lerPref(nome, padrao) { try { return JSON.parse(localStorage.getItem("sgcf-chat-" + nome + "-" + EU) || "null") || padrao; } catch (e) { return padrao; } }
  function gravarPref(nome, v) { try { localStorage.setItem("sgcf-chat-" + nome + "-" + EU, JSON.stringify(v)); } catch (e) { /* só nesta aba */ } }
  function avatarConversa(c, classe) {
    if (c.tipo === "DIRETA") {
      var a = avatar(classe, c.nome, c.outro_id);
      if (c.online !== undefined) a.appendChild(el("span", "pres " + (c.online ? "pres-on" : "pres-off")));
      return a;
    }
    if (c.foto) {   // foto do grupo (04/12/2026)
      var f = el("span", "avatar " + classe), img = el("img", "avatar-img"); img.src = c.foto; img.alt = "";
      f.appendChild(img); return f;
    }
    var g = el("span", "avatar " + classe + " chat-av-tipo");
    g.appendChild(ic("grupo"));
    return g;
  }
  // foto do grupo: só o Admin envia (PNG/JPG/WEBP até 2 MB; o servidor confere de novo)
  var FOTO_ACEITA = ".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp";
  function conferirFoto(arq) {
    if (!/\.(png|jpe?g|webp)$/i.test(arq.name)) return "Use uma imagem PNG, JPG ou WEBP.";
    if (arq.size > 2 * 1024 * 1024) return "A foto passa de 2 MB.";
    return "";
  }
  function enviarFotoGrupo(gid, arq) {
    var f = new FormData();
    if (arq) f.append("foto", arq); else f.append("remover", "1");
    return post(cfg.dataset.urlGrupo + "/" + gid + "/foto", f);
  }
  var VISOES = { todas: "Todas as conversas", naoLidas: "Não lidas", fixadas: "Fixadas", supervisao: "Supervisão (todas)" };
  var SECOES = [["GRUPO", "Grupos"], ["DIRETA", "Mensagens diretas"]];   // canais retirados em 04/12/2026

  // ---------------------------------------------------------------- componente
  function ChatUI(raiz) {
    var self = this;
    this.modo = raiz.dataset.modo;
    this.aberta = null;
    var estado = { conversas: [], pessoas: [], supervisao: false, conv: null, msgs: [], primeiro: 0, ultimo: 0,
                   lidaAte: 0, assinatura: "", resposta: null, anexos: [], editando: null, timer: null, leitura: null,
                   visao: "todas", fixadas: lerPref("fixadas", []), recolhidas: lerPref("recolhidas", []) };
    raiz.textContent = "";
    raiz.classList.add("chat-app-" + this.modo);

    // --- coluna 1: navegação
    var nav = el("nav", "chat-nav"); nav.setAttribute("aria-label", "Navegação do chat");
    var navTopo = el("div", "chat-nav-topo");
    navTopo.appendChild(el("strong", "chat-nav-titulo", "Chat"));
    var btLupa = botaoIc("busca", "Buscar pessoa, mensagem ou arquivo");
    var btNova = botaoIc("escrever", "Nova conversa", "chat-bt-compor");
    navTopo.appendChild(btLupa); navTopo.appendChild(btNova);
    nav.appendChild(navTopo);
    var visoesEl = el("div", "chat-visoes");
    var icVisao = { todas: "caixa", naoLidas: "naoLida", fixadas: "fixar", supervisao: "olho" };
    Object.keys(VISOES).forEach(function (k) {
      if (k === "supervisao" && !ADMIN) return;
      var b = el("button", "chat-visao"); b.type = "button"; b.dataset.visao = k;
      b.appendChild(ic(icVisao[k])); b.appendChild(el("span", "chat-visao-txt", VISOES[k]));
      b.appendChild(el("span", "chat-visao-n"));
      b.addEventListener("click", function () { escolherVisao(k); fecharNav(); });
      visoesEl.appendChild(b);
    });
    nav.appendChild(visoesEl);
    var secoesEl = el("div", "chat-secoes"); nav.appendChild(secoesEl);
    var btGrupo = ADMIN ? botaoIc("mais", "Novo grupo", "chat-bt-secao") : null;

    // --- coluna 2: lista
    var painelLista = el("div", "chat-lista-painel");
    var listaCab = el("div", "chat-lista-cab");
    var btMenu = botaoIc("menu", "Mostrar grupos e conversas", "chat-bt-menu");
    var listaTitulo = el("strong", "chat-lista-titulo", VISOES.todas);
    listaCab.appendChild(btMenu); listaCab.appendChild(listaTitulo);
    var pills = el("div", "chat-pills");
    [["todas", "Todas"], ["naoLidas", "Não lidas"], ["fixadas", "Fixadas"]].forEach(function (p) {
      var b = el("button", "chat-pill", p[1]); b.type = "button"; b.dataset.visao = p[0];
      b.addEventListener("click", function () { escolherVisao(p[0]); });
      pills.appendChild(b);
    });
    var buscaCaixa = el("div", "chat-busca-caixa");
    buscaCaixa.appendChild(ic("busca"));
    var busca = el("input", "chat-busca"); busca.type = "search"; busca.placeholder = "Buscar pessoa, mensagem ou arquivo";
    busca.setAttribute("aria-label", "Buscar no chat");
    buscaCaixa.appendChild(busca);
    var listaEl = el("div", "chat-lista");
    painelLista.appendChild(listaCab); painelLista.appendChild(pills); painelLista.appendChild(buscaCaixa); painelLista.appendChild(listaEl);

    // --- coluna 3: conversa
    var painelConv = el("div", "chat-conv-painel");
    var cab = el("div", "chat-cab");
    var btVoltar = botaoIc("voltar", "Voltar para a lista", "chat-voltar");
    var cabAv = el("span", "chat-cab-av");
    var cabTxt = el("div", "chat-cab-txt"), cabNome = el("strong"), cabSub = el("span", "chat-cab-sub");
    cabTxt.appendChild(cabNome); cabTxt.appendChild(cabSub);
    var cabAcoes = el("div", "chat-cab-acoes");
    var btFixar = botaoIc("fixar", "Fixar conversa");
    var btEditarGrupo = botaoIc("engrenagem", "Editar grupo"); btEditarGrupo.hidden = true;
    var btAvisos = botaoAvisos();
    if (btAvisos) cabAcoes.appendChild(btAvisos);
    cabAcoes.appendChild(btFixar); cabAcoes.appendChild(btEditarGrupo);
    cab.appendChild(btVoltar); cab.appendChild(cabAv); cab.appendChild(cabTxt); cab.appendChild(cabAcoes);
    var avisoEl = el("div", "chat-aviso");
    avisoEl.appendChild(ic("cadeado")); avisoEl.appendChild(el("span", "", AVISO));
    var msgsEl = el("div", "chat-msgs");
    var btAnteriores = el("button", "botao-link chat-anteriores", "Carregar mensagens anteriores"); btAnteriores.type = "button";
    var rodape = el("div", "chat-rodape");
    var respEl = el("div", "chat-resp"); respEl.hidden = true;
    var anexosEl = el("div", "chat-anexos-pend");
    var linhaEnvio = el("div", "chat-envio");
    var btClip = botaoIc("clipe", "Anexar arquivos (ou arraste / cole um print)");
    var inputArq = el("input"); inputArq.type = "file"; inputArq.multiple = true; inputArq.hidden = true;
    var caixa = el("textarea", "chat-caixa"); caixa.rows = 1; caixa.placeholder = "Escreva uma mensagem...";   // Enter envia, Shift+Enter quebra linha (comportamento mantido)
    var btEnviar = botaoIc("enviar", "Enviar", "chat-bt-enviar");
    linhaEnvio.appendChild(btClip); linhaEnvio.appendChild(inputArq); linhaEnvio.appendChild(caixa); linhaEnvio.appendChild(btEnviar);
    var somenteLeitura = el("div", "chat-leitura"); somenteLeitura.hidden = true;
    rodape.appendChild(respEl); rodape.appendChild(anexosEl); rodape.appendChild(linhaEnvio); rodape.appendChild(somenteLeitura);
    var vazio = el("div", "chat-vazio");
    vazio.appendChild(ic("caixa", "chat-vazio-ic")); vazio.appendChild(el("span", "", "Escolha uma conversa ou comece uma nova."));
    painelConv.appendChild(cab); painelConv.appendChild(avisoEl); painelConv.appendChild(msgsEl); painelConv.appendChild(rodape);

    // --- formulários (nova conversa / grupo)
    var formEl = el("div", "chat-form"); formEl.hidden = true;
    var veu = el("div", "chat-nav-veu");

    raiz.appendChild(nav); raiz.appendChild(painelLista); raiz.appendChild(painelConv); raiz.appendChild(vazio);
    raiz.appendChild(formEl); raiz.appendChild(veu);
    painelConv.hidden = true;

    function mostrarPainel(qual) {   // telas largas: as 3 colunas; abaixo de 700 px: lista OU conversa (CSS)
      raiz.dataset.painel = qual;
      painelConv.hidden = qual !== "conv";
      vazio.hidden = qual === "conv" || qual === "form";
      formEl.hidden = qual !== "form";
    }
    function fecharNav() { raiz.classList.remove("chat-nav-aberta"); }
    btMenu.addEventListener("click", function () { raiz.classList.toggle("chat-nav-aberta"); });
    veu.addEventListener("click", fecharNav);
    btLupa.addEventListener("click", function () { fecharNav(); mostrarPainel(self.aberta ? "conv" : "lista"); if (raiz.dataset.painel === "conv" && window.innerWidth < 700) mostrarPainel("lista"); busca.focus(); });

    // ---------------- visões e seções
    function escolherVisao(k) {
      var antesSup = estado.supervisao;
      estado.visao = k; estado.supervisao = k === "supervisao";
      listaTitulo.textContent = VISOES[k];
      raiz.querySelectorAll("[data-visao]").forEach(function (b) { b.classList.toggle("ativo", b.dataset.visao === k); });
      busca.value = "";
      if (antesSup !== estado.supervisao) self.recarregarLista(); else renderLista(estado.conversas);
    }
    function ehFixada(id) { return estado.fixadas.indexOf(id) >= 0; }
    function alternarFixada(id) {
      var i = estado.fixadas.indexOf(id);
      if (i >= 0) estado.fixadas.splice(i, 1); else estado.fixadas.unshift(id);
      gravarPref("fixadas", estado.fixadas);
      renderLista(estado.conversas); renderSecoes(estado.conversas); atualizarFixar();
    }
    function atualizarFixar() {
      var f = self.aberta && ehFixada(self.aberta);
      btFixar.classList.toggle("ativo", !!f);
      btFixar.title = f ? "Desafixar conversa" : "Fixar conversa"; btFixar.setAttribute("aria-label", btFixar.title);
    }
    btFixar.addEventListener("click", function () { if (self.aberta) alternarFixada(self.aberta); });
    function renderSecoes(itens) {
      secoesEl.textContent = "";
      var grupos = [["FIXADAS", "Fixadas", itens.filter(function (c) { return ehFixada(c.id); })]].concat(
        SECOES.map(function (s) { return [s[0], s[1], itens.filter(function (c) { return c.tipo === s[0]; })]; }));
      grupos.forEach(function (g) {
        if (!g[2].length && !(g[0] === "GRUPO" && btGrupo)) return;
        var det = el("details", "chat-secao"); det.open = estado.recolhidas.indexOf(g[0]) < 0;
        var sm = el("summary", "chat-secao-cab");
        sm.appendChild(el("span", "chat-secao-nome", g[1])); sm.appendChild(ic("seta", "chat-secao-seta"));
        if (g[0] === "GRUPO" && btGrupo) sm.appendChild(btGrupo);
        det.appendChild(sm);
        det.addEventListener("toggle", function () {
          var i = estado.recolhidas.indexOf(g[0]);
          if (det.open && i >= 0) estado.recolhidas.splice(i, 1);
          if (!det.open && i < 0) estado.recolhidas.push(g[0]);
          gravarPref("recolhidas", estado.recolhidas);
        });
        g[2].forEach(function (c) {
          var b = el("button", "chat-nav-item" + (self.aberta === c.id ? " ativo" : "")); b.type = "button";
          b.dataset.navConv = c.id;
          b.appendChild(avatarConversa(c, "chat-av-nav"));
          b.appendChild(el("span", "chat-nav-nome", c.nome || "Conversa"));
          var n = el("span", "chat-nav-n", c.nao_lidas ? String(c.nao_lidas) : ""); n.hidden = !c.nao_lidas; n.dataset.conv = c.id;
          b.appendChild(n);
          b.addEventListener("click", function () { fecharNav(); self.abrir(c.id); });
          det.appendChild(b);
        });
        secoesEl.appendChild(det);
      });
    }
    function contarVisoes(itens) {
      var n = { naoLidas: itens.filter(function (c) { return c.nao_lidas; }).length,
                fixadas: itens.filter(function (c) { return ehFixada(c.id); }).length };
      raiz.querySelectorAll(".chat-visao").forEach(function (b) {
        var x = b.querySelector(".chat-visao-n"), v = n[b.dataset.visao];
        x.textContent = v ? String(v) : ""; x.hidden = !v;
      });
    }

    // ---------------- lista
    function itemConversa(c) {
      var it = el("div", "chat-item" + (self.aberta === c.id ? " ativo" : "") + (c.nao_lidas ? " nao-lida" : ""));
      it.setAttribute("role", "button"); it.tabIndex = 0; it.dataset.item = c.id;
      it.appendChild(avatarConversa(c, "chat-av"));
      var txt = el("span", "chat-item-txt");
      var l1 = el("span", "chat-item-l1"), nome = el("strong", "", c.nome || "Conversa");
      l1.appendChild(nome);
      if (c.supervisao) l1.appendChild(el("span", "chat-etq", "supervisão"));
      var prev = c.ultima ? (c.tipo !== "DIRETA" ? c.ultima.autor.split(" ")[0] + ": " : "") + c.ultima.trecho
        : (c.tipo === "DIRETA" ? (c.setor || "") : "Grupo");
      var l2 = el("span", "chat-item-l2", prev);
      txt.appendChild(l1); txt.appendChild(l2);
      var dir = el("span", "chat-item-dir");
      var topo = el("span", "chat-item-st");
      var b = el("span", "chat-item-badge", c.nao_lidas ? String(c.nao_lidas) : ""); b.hidden = !c.nao_lidas; b.dataset.conv = c.id;
      topo.appendChild(b);
      if (ehFixada(c.id)) topo.appendChild(ic("fixar", "chat-item-fixada"));
      dir.appendChild(topo);
      dir.appendChild(el("span", "chat-item-tempo", c.ultima ? relativo(c.ultima.em) : ""));
      if (c.ultima) dir.lastChild.title = hora(c.ultima.em);
      var pin = botaoIc("fixar", ehFixada(c.id) ? "Desafixar" : "Fixar", "chat-item-pin" + (ehFixada(c.id) ? " ativo" : ""));
      pin.addEventListener("click", function (ev) { ev.stopPropagation(); alternarFixada(c.id); });
      it.appendChild(txt); it.appendChild(dir); it.appendChild(pin);
      it.addEventListener("click", function () { self.abrir(c.id); });
      it.addEventListener("keydown", function (ev) { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); self.abrir(c.id); } });
      return it;
    }
    function renderLista(itens) {
      contarVisoes(itens);
      if (busca.value.trim().length >= 2) return;
      listaEl.textContent = "";
      var v = estado.visao, mostrar = itens.filter(function (c) {
        return v === "naoLidas" ? c.nao_lidas > 0 : v === "fixadas" ? ehFixada(c.id) : true;
      });
      if (v === "fixadas") mostrar.sort(function (a, b) { return estado.fixadas.indexOf(a.id) - estado.fixadas.indexOf(b.id); });
      if (!mostrar.length) {
        listaEl.appendChild(el("p", "chat-lista-vazia", v === "naoLidas" ? "Tudo lido por aqui." :
          v === "fixadas" ? "Nenhuma conversa fixada. Use o alfinete de uma conversa para fixá-la." : "Nenhuma conversa ainda."));
        return;
      }
      mostrar.forEach(function (c) { listaEl.appendChild(itemConversa(c)); });
    }
    this.recarregarLista = function () {
      return get(cfg.dataset.urlConversas + (estado.supervisao ? "?supervisao=1" : "")).then(function (d) {
        estado.conversas = d.conversas; estado.pessoas = d.pessoas;
        renderLista(d.conversas); renderSecoes(d.conversas);
      }).catch(function () { /* tenta de novo no próximo ciclo */ });
    };
    this.naoLidas = function (por) {
      raiz.querySelectorAll(".chat-item-badge, .chat-nav-n").forEach(function (b) {
        var n = por[b.dataset.conv] || 0;
        b.textContent = n ? String(n) : ""; b.hidden = !n;
        var item = b.closest(".chat-item"); if (item) item.classList.toggle("nao-lida", !!n);
      });
      estado.conversas.forEach(function (c) { c.nao_lidas = por[c.id] || 0; });
      contarVisoes(estado.conversas);
      var conhecidas = estado.conversas.map(function (c) { return String(c.id); });
      if (Object.keys(por).some(function (k) { return conhecidas.indexOf(k) < 0; })) self.recarregarLista();
    };

    // busca
    var tBusca = null;
    function linhaBusca(av, titulo, sub, fn) {
      var b = el("div", "chat-item chat-item-busca"); b.setAttribute("role", "button"); b.tabIndex = 0;
      if (av) b.appendChild(av);
      var t = el("span", "chat-item-txt"); t.appendChild(el("strong", "", titulo)); t.appendChild(el("span", "chat-item-l2", sub));
      b.appendChild(t); b.addEventListener("click", fn);
      b.addEventListener("keydown", function (ev) { if (ev.key === "Enter") fn(); });
      listaEl.appendChild(b);
    }
    busca.addEventListener("input", function () {
      clearTimeout(tBusca);
      var q = busca.value.trim();
      if (q.length < 2) { renderLista(estado.conversas); return; }
      tBusca = setTimeout(function () {
        get(cfg.dataset.urlBusca + "?q=" + encodeURIComponent(q)).then(function (d) {
          listaEl.textContent = "";
          var secao = function (t) { listaEl.appendChild(el("div", "chat-busca-secao", t)); };
          if (d.pessoas.length) { secao("Pessoas"); d.pessoas.forEach(function (p) {
            linhaBusca(avatar("chat-av", p.nome, p.id), p.nome, p.setor, function () { conversarCom(p.id); });
          }); }
          if (d.mensagens.length) { secao("Mensagens"); d.mensagens.forEach(function (m) {
            linhaBusca(null, m.autor + " · " + hora(m.em), m.trecho, function () { self.abrir(m.conversa); });
          }); }
          if (d.arquivos.length) { secao("Arquivos"); d.arquivos.forEach(function (a) {
            var av = el("span", "avatar chat-av chat-av-tipo"); av.appendChild(ic("arquivo"));
            linhaBusca(av, a.nome, hora(a.em), function () { self.abrir(a.conversa); });
          }); }
          if (!d.pessoas.length && !d.mensagens.length && !d.arquivos.length) listaEl.appendChild(el("p", "chat-lista-vazia", "Nada encontrado."));
        });
      }, 300);
    });

    // nova conversa / grupo
    function conversarCom(uid) {
      post(cfg.dataset.urlDireta, { usuario_id: uid }).then(function (d) {
        if (d.erro) { alert(d.erro); return; }
        busca.value = ""; self.recarregarLista(); self.abrir(d.id);
      });
    }
    function cabForm(titulo) {
      var h = el("div", "chat-form-cab"); h.appendChild(el("h3", "", titulo));
      var x = botaoIc("fechar", "Cancelar"); x.addEventListener("click", function () { mostrarPainel(self.aberta ? "conv" : "lista"); });
      h.appendChild(x); return h;
    }
    btNova.addEventListener("click", function () {
      fecharNav();
      formEl.textContent = "";
      formEl.appendChild(cabForm("Nova conversa"));
      var filtro = el("input", "chat-busca chat-campo"); filtro.type = "search"; filtro.placeholder = "Filtrar por nome ou setor";
      formEl.appendChild(filtro);
      var lst = el("div", "chat-lista");
      function desenhar() {
        lst.textContent = "";
        var t = filtro.value.toLowerCase();
        estado.pessoas.filter(function (p) { return !t || (p.nome + " " + p.setor).toLowerCase().indexOf(t) >= 0; }).forEach(function (p) {
          var b = el("button", "chat-item"); b.type = "button";
          var av = avatar("chat-av", p.nome, p.id); av.appendChild(el("span", "pres " + (p.online ? "pres-on" : "pres-off")));
          var tx = el("span", "chat-item-txt"); tx.appendChild(el("strong", "", p.nome)); tx.appendChild(el("span", "chat-item-l2", p.setor));
          b.appendChild(av); b.appendChild(tx); b.addEventListener("click", function () { conversarCom(p.id); });
          lst.appendChild(b);
        });
      }
      filtro.addEventListener("input", desenhar); desenhar();
      formEl.appendChild(lst);
      mostrarPainel("form"); filtro.focus();
    });
    function formGrupo(dados) {
      fecharNav();
      formEl.textContent = "";
      formEl.appendChild(cabForm(dados ? "Editar grupo" : "Novo grupo"));
      var nome = el("input", "chat-busca chat-campo"); nome.placeholder = "Nome do grupo"; nome.maxLength = 60; nome.value = dados ? dados.nome : "";
      formEl.appendChild(nome);
      // foto do grupo (opcional): prévia lida como data: (a CSP não aceita blob:), enviada depois de salvar
      var fotoLinha = el("div", "chat-foto-linha");
      var fotoAv = avatarConversa({ tipo: "GRUPO", foto: dados ? dados.foto : null }, "chat-av-foto");
      var fotoArq = el("input"); fotoArq.type = "file"; fotoArq.accept = FOTO_ACEITA; fotoArq.hidden = true;
      var btFoto = el("button", "botao secundario pequeno", dados && dados.foto ? "Trocar foto" : "Escolher foto"); btFoto.type = "button";
      var btSemFoto = el("button", "botao-link", "Remover foto"); btSemFoto.type = "button"; btSemFoto.hidden = !(dados && dados.foto);
      var fotoInfo = el("span", "chat-foto-info", "PNG, JPG ou WEBP, até 2 MB");
      var fotoEscolhida = null, fotoRemover = false;
      function mostrarFoto(url) {
        var novo = avatarConversa({ tipo: "GRUPO", foto: url }, "chat-av-foto");
        fotoLinha.replaceChild(novo, fotoAv); fotoAv = novo;
      }
      btFoto.addEventListener("click", function () { fotoArq.click(); });
      fotoArq.addEventListener("change", function () {
        var arq = fotoArq.files[0]; fotoArq.value = "";
        if (!arq) return;
        var erro = conferirFoto(arq);
        if (erro) { alert(erro); return; }
        fotoEscolhida = arq; fotoRemover = false;
        var leitor = new FileReader();
        leitor.onload = function () { mostrarFoto(leitor.result); };
        leitor.readAsDataURL(arq);
        btSemFoto.hidden = false; fotoInfo.textContent = arq.name;
      });
      btSemFoto.addEventListener("click", function () {
        fotoEscolhida = null; fotoRemover = !!(dados && dados.foto); mostrarFoto(null);
        btSemFoto.hidden = true; fotoInfo.textContent = "PNG, JPG ou WEBP, até 2 MB";
      });
      fotoLinha.appendChild(fotoAv); fotoLinha.appendChild(btFoto); fotoLinha.appendChild(btSemFoto);
      fotoLinha.appendChild(fotoInfo); fotoLinha.appendChild(fotoArq);
      formEl.appendChild(fotoLinha);
      var lbl = el("label", "opcao"); var so = el("input"); so.type = "checkbox"; so.checked = dados ? dados.so_admin_escreve : false;
      lbl.appendChild(so); lbl.appendChild(document.createTextNode(" Só o Admin escreve (avisos)")); formEl.appendChild(lbl);
      formEl.appendChild(el("p", "chat-form-rotulo", "Participantes"));
      var lst = el("div", "chat-lista chat-membros");
      estado.pessoas.forEach(function (p) {
        var l = el("label", "chat-membro"); var c = el("input"); c.type = "checkbox"; c.value = p.id;
        c.checked = dados ? dados.membros.indexOf(p.id) >= 0 : false;
        l.appendChild(c); l.appendChild(document.createTextNode(" " + p.nome + " · " + p.setor)); lst.appendChild(l);
      });
      formEl.appendChild(lst);
      var acoes = el("div", "acoes");
      var salvar = el("button", "botao pequeno", "Salvar grupo"); salvar.type = "button";
      var cancelar = el("button", "botao secundario pequeno", "Cancelar"); cancelar.type = "button";
      salvar.addEventListener("click", function () {
        var membros = Array.prototype.filter.call(lst.querySelectorAll("input"), function (c) { return c.checked; }).map(function (c) { return c.value; });
        var d = { nome: nome.value, membros: membros, so_admin: so.checked ? "1" : "" };
        if (dados) d.id = dados.id;
        post(cfg.dataset.urlGrupo, d).then(function (r) {
          if (r.erro) { alert(r.erro); return; }
          var depois = function () { self.recarregarLista(); self.abrir(r.id); };
          if (!fotoEscolhida && !fotoRemover) { depois(); return; }
          enviarFotoGrupo(r.id, fotoEscolhida).then(function (x) {
            if (x.erro) alert("O grupo foi salvo, mas a foto não: " + x.erro);
            depois();
          }).catch(depois);
        });
      });
      cancelar.addEventListener("click", function () { mostrarPainel(self.aberta ? "conv" : "lista"); });
      acoes.appendChild(salvar); acoes.appendChild(cancelar); formEl.appendChild(acoes);
      mostrarPainel("form"); nome.focus();
    }
    if (btGrupo) btGrupo.addEventListener("click", function (ev) { ev.preventDefault(); ev.stopPropagation(); formGrupo(null); });
    function editarGrupo() {
      var foto = estado.conv ? estado.conv.foto : null;
      get(cfg.dataset.urlGrupo + "/" + self.aberta).then(function (d) { d.foto = foto; formGrupo(d); });
    }
    btEditarGrupo.addEventListener("click", editarGrupo);

    // participantes do grupo (04/12/2026): clique no avatar ou no título do grupo; todos os membros veem
    function painelGrupo() {
      var c = estado.conv;
      if (!c || c.tipo !== "GRUPO") return;
      fecharNav();
      formEl.textContent = "";
      formEl.appendChild(cabForm("Participantes"));
      var topo = el("div", "chat-grupo-topo");
      topo.appendChild(avatarConversa({ tipo: "GRUPO", foto: c.foto }, "chat-av-foto"));
      var tt = el("div", "chat-grupo-tt");
      tt.appendChild(el("strong", "", c.nome || "Grupo"));
      var on = c.membros.filter(function (m) { return m.online; }).length;
      tt.appendChild(el("span", "chat-item-l2", c.membros.length + " participante(s) · " + on + " online"));
      topo.appendChild(tt);
      formEl.appendChild(topo);
      if (ADMIN) {
        var acoes = el("div", "acoes chat-grupo-acoes");
        var arq = el("input"); arq.type = "file"; arq.accept = FOTO_ACEITA; arq.hidden = true;
        var bt = el("button", "botao secundario pequeno", c.foto ? "Trocar foto" : "Enviar foto"); bt.type = "button";
        bt.addEventListener("click", function () { arq.click(); });
        arq.addEventListener("change", function () {
          var f = arq.files[0]; arq.value = "";
          if (!f) return;
          var erro = conferirFoto(f);
          if (erro) { alert(erro); return; }
          enviarFotoGrupo(c.id, f).then(function (r) {
            if (r.erro) { alert(r.erro); return; }
            c.foto = r.foto; self.recarregarLista(); cabAv.textContent = ""; carregar(false); painelGrupo();
          });
        });
        acoes.appendChild(bt); acoes.appendChild(arq);
        if (c.foto) {
          var rm = el("button", "botao-link", "Remover foto"); rm.type = "button";
          rm.addEventListener("click", function () {
            if (!confirm("Remover a foto do grupo? Volta o ícone padrão.")) return;
            enviarFotoGrupo(c.id, null).then(function (r) {
              if (r.erro) { alert(r.erro); return; }
              c.foto = null; self.recarregarLista(); cabAv.textContent = ""; carregar(false); painelGrupo();
            });
          });
          acoes.appendChild(rm);
        }
        var ed = el("button", "botao-link", "Editar grupo"); ed.type = "button";
        ed.addEventListener("click", editarGrupo);
        acoes.appendChild(ed);
        formEl.appendChild(acoes);
      }
      var lst = el("div", "chat-lista chat-participantes");
      c.membros.forEach(function (m) {
        var it = el("div", "chat-item chat-participante");
        var av = avatar("chat-av", m.nome, m.id); av.appendChild(el("span", "pres " + (m.online ? "pres-on" : "pres-off")));
        var tx = el("span", "chat-item-txt");
        var l1 = el("span", "chat-item-l1"); l1.appendChild(el("strong", "", m.nome));
        if (m.id === EU) l1.appendChild(el("span", "chat-etq", "você"));
        tx.appendChild(l1);
        tx.appendChild(el("span", "chat-item-l2", (m.setor || "") + (m.setor ? " · " : "") + (m.online ? "Online" : "Offline")));
        it.appendChild(av); it.appendChild(tx);
        if (m.id !== EU && c.acesso === "MEMBRO") {
          var msg = botaoIc("escrever", "Mensagem direta para " + m.nome, "chat-participante-msg");
          msg.addEventListener("click", function () { conversarCom(m.id); });
          it.appendChild(msg);
        }
        lst.appendChild(it);
      });
      formEl.appendChild(lst);
      mostrarPainel("form");
    }
    [cabAv, cabTxt].forEach(function (alvo) {
      alvo.addEventListener("click", function () { painelGrupo(); });
      alvo.addEventListener("keydown", function (ev) {
        if ((ev.key === "Enter" || ev.key === " ") && estado.conv && estado.conv.tipo === "GRUPO") { ev.preventDefault(); painelGrupo(); }
      });
    });

    // ---------------- conversa
    this.visivel = function () { return !document.hidden && !painelConv.hidden && raiz.offsetParent !== null && painelConv.offsetParent !== null; };
    this.fecharConversa = function () {
      clearInterval(estado.timer); estado.timer = null; self.aberta = null;
      mostrarPainel("lista");
    };
    btVoltar.addEventListener("click", function () { self.fecharConversa(); self.recarregarLista(); });
    this.abrir = function (cid) {
      clearInterval(estado.timer);
      self.aberta = cid;
      estado.msgs = []; estado.primeiro = 0; estado.ultimo = 0; estado.lidaAte = 0; estado.assinatura = "";
      estado.resposta = null; estado.anexos = []; estado.editando = null;
      respEl.hidden = true; anexosEl.textContent = ""; caixa.value = "";
      msgsEl.textContent = ""; cabNome.textContent = ""; cabSub.textContent = ""; cabAv.textContent = "";
      mostrarPainel("conv");
      carregar(true);
      estado.timer = setInterval(function () { if (!document.hidden) carregar(false); }, 2500);
      raiz.querySelectorAll(".chat-item, .chat-nav-item").forEach(function (b) {
        b.classList.toggle("ativo", String(b.dataset.item || b.dataset.navConv) === String(cid));
      });
      atualizarFixar();
    };
    function carregar(inicial, antes) {
      var cid = self.aberta;
      var url = cfg.dataset.urlConversa + cid + (antes ? "?antes=" + antes : (estado.primeiro ? "?depois=" + (estado.primeiro - 1) : ""));
      return get(url).then(function (d) {
        if (cid !== self.aberta) return;
        if (d.erro) { msgsEl.textContent = ""; msgsEl.appendChild(el("p", "chat-lista-vazia", d.erro)); return; }
        var c = d.conversa;
        estado.conv = c; estado.leitura = d.leitura;
        cabNome.textContent = c.nome || "Conversa";
        cabSub.textContent = "";
        var dadosLista = estado.conversas.filter(function (x) { return x.id === cid; })[0] || { tipo: c.tipo, nome: c.nome };
        if (c.tipo === "DIRETA") {
          var outro = c.membros.filter(function (m) { return m.id !== EU; })[0];
          if (c.acesso === "SUPERVISAO") cabSub.textContent = "supervisão (somente leitura)";
          else {
            cabSub.appendChild(el("span", "pres " + (outro && outro.online ? "pres-on" : "pres-off")));
            cabSub.appendChild(document.createTextNode(outro && outro.online ? " Online" : " Offline"));
            if (dadosLista.setor) cabSub.appendChild(document.createTextNode(" · " + dadosLista.setor));
          }
          dadosLista = { tipo: "DIRETA", nome: c.nome, outro_id: outro ? outro.id : 0 };
        } else {
          cabSub.textContent = "Grupo · " + c.membros.length + " participante(s)" +
            (c.acesso === "SUPERVISAO" ? " · supervisão" : "");
          dadosLista = { tipo: "GRUPO", nome: c.nome, foto: c.foto };
        }
        var ehGrupo = c.tipo === "GRUPO";   // cabeçalho do grupo clicável: abre os participantes
        [cabAv, cabTxt].forEach(function (alvo) {
          alvo.classList.toggle("chat-cab-clicavel", ehGrupo);
          if (ehGrupo) { alvo.setAttribute("role", "button"); alvo.tabIndex = alvo === cabTxt ? 0 : -1; alvo.title = "Ver participantes"; }
          else { alvo.removeAttribute("role"); alvo.removeAttribute("tabindex"); alvo.removeAttribute("title"); }
        });
        var chaveAv = c.tipo + "|" + (c.foto || "");
        if (!cabAv.firstChild || cabAv.dataset.chave !== chaveAv) {
          cabAv.textContent = ""; cabAv.dataset.chave = chaveAv;
          cabAv.appendChild(avatarConversa(dadosLista, "chat-av"));
        }
        btEditarGrupo.hidden = !(ADMIN && c.tipo === "GRUPO");
        linhaEnvio.hidden = !c.pode_escrever; respEl.hidden = respEl.hidden || !c.pode_escrever;
        somenteLeitura.hidden = c.pode_escrever;
        somenteLeitura.textContent = c.acesso === "SUPERVISAO" ? "Supervisão do Admin: somente leitura (não marca como lida e fica registrada no log)."
          : "Só o Admin escreve neste grupo.";
        var lista = d.mensagens;
        if (antes) { estado.msgs = lista.concat(estado.msgs); }
        else { estado.msgs = lista; }
        if (estado.msgs.length) { estado.primeiro = estado.msgs[0].id; estado.ultimo = estado.msgs[estado.msgs.length - 1].id; }
        var assinatura = JSON.stringify([estado.msgs, estado.leitura]);
        if (assinatura !== estado.assinatura) {
          estado.assinatura = assinatura;
          renderMsgs(inicial, !!antes, lista.length);
        }
        if (c.acesso === "MEMBRO" && self.visivel() && estado.ultimo > estado.lidaAte) {
          estado.lidaAte = estado.ultimo;
          post(cfg.dataset.urlConversa + cid + "/lida", { ate: estado.ultimo }).then(function () { novidades(); });
        }
      }).catch(function () { /* tenta no próximo ciclo */ });
    }
    btAnteriores.addEventListener("click", function () { carregar(false, estado.primeiro); });

    function dataLonga(dia) {
      var hoje = new Date(), d = new Date(dia + "T12:00:00");
      var iso = function (x) { return x.getFullYear() + "-" + String(x.getMonth() + 1).padStart(2, "0") + "-" + String(x.getDate()).padStart(2, "0"); };
      var ontem = new Date(hoje.getTime() - 86400000);
      if (dia === iso(hoje)) return "Hoje";
      if (dia === iso(ontem)) return "Ontem";
      return d.toLocaleDateString("pt-BR", { weekday: "long", day: "2-digit", month: "long", year: "numeric" });
    }
    function renderMsgs(inicial, prepend) {
      var noFim = msgsEl.scrollHeight - msgsEl.scrollTop - msgsEl.clientHeight < 80;
      var alturaAntes = msgsEl.scrollHeight, topoAntes = msgsEl.scrollTop;
      msgsEl.textContent = "";
      if (estado.msgs.length >= 60 || prepend) msgsEl.appendChild(btAnteriores);
      var diaAnt = "", ant = null;
      estado.msgs.forEach(function (m) {
        var dia = m.em.slice(0, 10);
        if (dia !== diaAnt) {
          var div = el("div", "chat-dia"); div.appendChild(el("span", "", dataLonga(dia)));
          msgsEl.appendChild(div); diaAnt = dia; ant = null;
        }
        // agrupa mensagens seguidas da mesma pessoa em até 5 minutos (sem repetir avatar e nome)
        var cont = !!(ant && ant.autor_id === m.autor_id && !ant.apagada &&
          (new Date(m.em.replace(" ", "T")) - new Date(ant.em.replace(" ", "T"))) <= 300000);
        msgsEl.appendChild(renderMsg(m, cont));
        ant = m;
      });
      if (!estado.msgs.length) msgsEl.appendChild(el("p", "chat-lista-vazia", "Nenhuma mensagem ainda. Diga olá!"));
      if (prepend) msgsEl.scrollTop = msgsEl.scrollHeight - alturaAntes + topoAntes;
      else if (inicial || noFim) msgsEl.scrollTop = msgsEl.scrollHeight;
      else msgsEl.scrollTop = topoAntes;
    }
    function renderMsg(m, cont) {
      var b = el("div", "chat-msg" + (m.minha ? " minha" : "") + (m.apagada ? " apagada" : "") + (cont ? " cont" : ""));
      b.dataset.id = m.id;
      var lado = el("div", "chat-msg-lado");
      if (cont) lado.appendChild(el("span", "chat-msg-hora-lado", m.em.slice(11, 16)));
      else lado.appendChild(avatar("chat-av-msg", m.autor, m.autor_id));
      b.appendChild(lado);
      var corpo = el("div", "chat-msg-corpo");
      if (!cont) {
        var quem = el("div", "chat-msg-quem");
        quem.appendChild(el("strong", "", m.autor));
        if (m.setor) quem.appendChild(el("span", "chat-msg-setor", m.setor));
        var hr = el("span", "chat-msg-hora", m.em.slice(11, 16)); hr.title = hora(m.em); quem.appendChild(hr);
        corpo.appendChild(quem);
      }
      if (m.resposta) {
        var q = el("div", "chat-citacao");
        q.appendChild(el("strong", "", m.resposta.autor)); q.appendChild(el("span", "", m.resposta.trecho));
        corpo.appendChild(q);
      }
      if (m.apagada) corpo.appendChild(el("em", "chat-apagada", "mensagem apagada"));
      else if (estado.editando === m.id) {
        var ed = el("textarea", "chat-caixa chat-caixa-edicao"); ed.value = m.texto; ed.rows = 3;
        var ac = el("div", "acoes");
        var sv = el("button", "botao pequeno", "Salvar"); sv.type = "button";
        var cc = el("button", "botao secundario pequeno", "Cancelar"); cc.type = "button";
        sv.addEventListener("click", function () {
          post(cfg.dataset.urlMensagem + m.id + "/editar", { texto: ed.value }).then(function (r) {
            if (r.erro) { alert(r.erro); return; }
            estado.editando = null; estado.assinatura = ""; carregar(false);
          });
        });
        cc.addEventListener("click", function () { estado.editando = null; estado.assinatura = ""; carregar(false); });
        ac.appendChild(sv); ac.appendChild(cc); corpo.appendChild(ed); corpo.appendChild(ac);
        setTimeout(function () { ed.focus(); }, 0);
      } else if (m.texto) corpo.appendChild(el("div", "chat-texto", m.texto));
      (m.anexos || []).forEach(function (a) {
        var url = cfg.dataset.urlAnexo + a.id;
        if (a.tipo === "imagem") {
          var link = el("a", "chat-img"); link.href = url; link.target = "_blank"; link.rel = "noopener";
          var img = el("img"); img.src = url; img.alt = a.nome; img.loading = "lazy"; link.appendChild(img); corpo.appendChild(link);
        } else {
          var f = el("a", "chat-arquivo"); f.href = url + (a.tipo === "pdf" ? "" : "?baixar=1"); f.target = "_blank"; f.rel = "noopener";
          f.appendChild(ic("arquivo", "chat-arq-ico"));
          var t = el("span", "chat-arq-txt"); t.appendChild(el("strong", "", a.nome)); t.appendChild(el("span", "chat-arq-tam", (a.tipo || "arquivo").toUpperCase() + " · " + tamanho(a.tamanho)));
          f.appendChild(t); corpo.appendChild(f);
        }
      });
      if (m.original && m.original.length) {   // só o Admin recebe
        var det = el("details", "chat-original"), sm = el("summary", "", "ver original (Admin)");
        det.appendChild(sm);
        m.original.forEach(function (v) {
          det.appendChild(el("div", "chat-original-quando", (v.acao === "APAGOU" ? "Apagada em " : "Antes da edição de ") + hora(v.em) + ":"));
          det.appendChild(el("div", "chat-texto", v.texto || "(sem texto)"));
        });
        corpo.appendChild(det);
      }
      var temLeitura = m.minha && estado.leitura && !m.apagada;
      if ((m.editada && !m.apagada) || temLeitura) {
        var meta = el("div", "chat-meta");
        if (m.editada && !m.apagada) meta.appendChild(el("span", "", "editada"));
        if (temLeitura) {
          var st = estado.leitura.lida >= m.id ? "✓✓" : (estado.leitura.entregue >= m.id ? "✓✓" : "✓");
          var cls = estado.leitura.lida >= m.id ? "chat-lido" : "chat-entregue";
          var tt = estado.leitura.lida >= m.id ? "Lida" : (estado.leitura.entregue >= m.id ? "Entregue" : "Enviada");
          var s = el("span", cls, st); s.title = tt; meta.appendChild(s);
        }
        corpo.appendChild(meta);
      }
      var rx = Object.keys(m.reacoes || {});
      if (rx.length) {
        var linha = el("div", "chat-reacoes");
        rx.forEach(function (e) {
          var pessoas = m.reacoes[e], eu = pessoas.some(function (p) { return p.eu; });
          var r = el("button", "chat-reacao" + (eu ? " eu" : ""), e + " " + pessoas.length); r.type = "button";
          r.title = pessoas.map(function (p) { return p.nome; }).join(", ");
          r.addEventListener("click", function () { reagir(m.id, e); });
          linha.appendChild(r);
        });
        corpo.appendChild(linha);
      }
      b.appendChild(corpo);
      if (!m.apagada && estado.conv && estado.conv.acesso === "MEMBRO") {
        var acoes = el("div", "chat-msg-acoes");
        var bt = function (nomeIc, titulo, fn) { var x = botaoIc(nomeIc, titulo); x.addEventListener("click", fn); acoes.appendChild(x); };
        if (estado.conv.pode_escrever) bt("responder", "Responder / citar", function () { responder(m); });
        var picker = el("details", "chat-picker"), sp = el("summary", "chat-bt-ic");
        sp.title = "Reagir"; sp.setAttribute("aria-label", "Reagir"); sp.appendChild(ic("reagir")); picker.appendChild(sp);
        var caixaR = el("div", "chat-picker-caixa");
        REACOES.forEach(function (e) { var x = el("button", "chat-reacao", e); x.type = "button"; x.addEventListener("click", function () { picker.open = false; reagir(m.id, e); }); caixaR.appendChild(x); });
        picker.appendChild(caixaR); acoes.appendChild(picker);
        if (m.minha) {
          bt("editar", "Editar", function () { estado.editando = m.id; estado.assinatura = ""; renderMsgs(false); });
          bt("lixo", "Apagar", function () {
            if (!window.confirm("Apagar esta mensagem? Ela some para todos (o Admin continua vendo o original).")) return;
            post(cfg.dataset.urlMensagem + m.id + "/apagar", {}).then(function () { estado.assinatura = ""; carregar(false); });
          });
        }
        b.appendChild(acoes);
      }
      return b;
    }
    function reagir(mid, emoji) {
      post(cfg.dataset.urlMensagem + mid + "/reagir", { emoji: emoji }).then(function () { carregar(false); });
    }
    function responder(m) {
      estado.resposta = m.id;
      respEl.textContent = "";
      var t = el("span", "chat-resp-txt"); t.appendChild(ic("responder"));
      t.appendChild(document.createTextNode(" Respondendo a " + m.autor + ": " + (m.texto || "📎 arquivo").slice(0, 80)));
      respEl.appendChild(t);
      var x = botaoIc("fechar", "Cancelar resposta");
      x.addEventListener("click", function () { estado.resposta = null; respEl.hidden = true; });
      respEl.appendChild(x); respEl.hidden = false; caixa.focus();
    }

    // ---------------- anexos (botão, arrastar, colar print)
    function adicionarArquivos(lista) {
      Array.prototype.forEach.call(lista, function (f) {
        if (f.size > 25 * 1024 * 1024) { alert("\"" + f.name + "\" passa de 25 MB."); return; }
        estado.anexos.push(f);
      });
      desenharAnexos();
    }
    function desenharAnexos() {
      anexosEl.textContent = "";
      estado.anexos.forEach(function (f, i) {
        var chip = el("span", "chat-chip");
        if (f.type && f.type.indexOf("image/") === 0 && window.URL) {
          var img = el("img"); img.src = URL.createObjectURL(f); img.alt = ""; chip.appendChild(img);
        } else chip.appendChild(ic("arquivo"));
        chip.appendChild(el("span", "", (f.name || "print.png") + " · " + tamanho(f.size)));
        var x = botaoIc("fechar", "Remover");
        x.addEventListener("click", function () { estado.anexos.splice(i, 1); desenharAnexos(); });
        chip.appendChild(x); anexosEl.appendChild(chip);
      });
    }
    btClip.addEventListener("click", function () { inputArq.click(); });
    inputArq.addEventListener("change", function () { adicionarArquivos(inputArq.files); inputArq.value = ""; });
    caixa.addEventListener("paste", function (ev) {
      var arqs = ev.clipboardData && ev.clipboardData.files;
      if (arqs && arqs.length) {
        ev.preventDefault();
        adicionarArquivos(Array.prototype.map.call(arqs, function (f, i) {
          return f.name && f.name !== "image.png" ? f : new File([f], "print_" + new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-") + (i ? "_" + i : "") + ".png", { type: f.type });
        }));
      }
    });
    // caixa de texto cresce com o texto (até 8 linhas)
    function ajustarCaixa() { caixa.style.height = "auto"; caixa.style.height = Math.min(caixa.scrollHeight, 180) + "px"; }
    caixa.addEventListener("input", ajustarCaixa);
    painelConv.addEventListener("dragover", function (ev) { if (!linhaEnvio.hidden) { ev.preventDefault(); painelConv.classList.add("arrastando"); } });
    painelConv.addEventListener("dragleave", function () { painelConv.classList.remove("arrastando"); });
    painelConv.addEventListener("drop", function (ev) {
      painelConv.classList.remove("arrastando");
      if (linhaEnvio.hidden || !ev.dataTransfer || !ev.dataTransfer.files.length) return;
      ev.preventDefault(); adicionarArquivos(ev.dataTransfer.files);
    });

    // ---------------- enviar
    var enviando = false;
    function enviar() {
      if (enviando || !self.aberta) return;
      var texto = caixa.value.trim();
      if (!texto && !estado.anexos.length) return;
      var f = new FormData();
      f.append("texto", texto);
      if (estado.resposta) f.append("responde_a", estado.resposta);
      estado.anexos.forEach(function (a) { f.append("arquivos", a, a.name || "print.png"); });
      enviando = true; btEnviar.disabled = true;
      post(cfg.dataset.urlConversa + self.aberta + "/enviar", f).then(function (r) {
        if (r.erro) { alert(r.erro); return; }
        caixa.value = ""; ajustarCaixa(); estado.anexos = []; desenharAnexos();
        estado.resposta = null; respEl.hidden = true;
        carregar(false).then(function () { msgsEl.scrollTop = msgsEl.scrollHeight; });
        self.recarregarLista();
      }).catch(function () { alert("Não foi possível enviar (sessão expirada ou sem conexão). Recarregue a página."); })
        .finally(function () { enviando = false; btEnviar.disabled = false; caixa.focus(); });
    }
    btEnviar.addEventListener("click", enviar);
    caixa.addEventListener("keydown", function (ev) {
      if (ev.key === "Enter" && !ev.shiftKey) { ev.preventDefault(); enviar(); }
    });

    mostrarPainel("lista");
    escolherVisao("todas");
    this.recarregarLista().then(function () {
      var abrir = parseInt(raiz.dataset.abrir || "0", 10);
      if (abrir) self.abrir(abrir);
    });
    setInterval(function () { if (!document.hidden && raiz.offsetParent !== null && !busca.value.trim()) self.recarregarLista(); }, 15000);
    // tempo relativo da lista se atualiza sozinho
    setInterval(function () {
      raiz.querySelectorAll(".chat-item[data-item]").forEach(function (it) {
        var c = estado.conversas.filter(function (x) { return String(x.id) === it.dataset.item; })[0];
        var t = it.querySelector(".chat-item-tempo");
        if (c && c.ultima && t) t.textContent = relativo(c.ultima.em);
      });
    }, 60000);
  }

  // ---------------------------------------------------------------- início
  document.addEventListener("DOMContentLoaded", function () {
    cfg = document.getElementById("chat-cfg");
    if (!cfg || !window.fetch) return;
    EU = parseInt(cfg.dataset.eu, 10); ADMIN = cfg.dataset.admin === "1"; CSRF = cfg.dataset.csrf;
    try { FOTOS = JSON.parse(cfg.dataset.fotos || "{}"); } catch (e) { FOTOS = {}; }
    REACOES = (cfg.dataset.reacoes || "").split(" ").filter(Boolean); AVISO = cfg.dataset.aviso || "";
    document.querySelectorAll(".chat-app").forEach(function (r) { instancias.push(new ChatUI(r)); });
    novidades();
    // consulta a cada 5 s, inclusive minimizada (o waitress não tem WebSocket; o atalho desliga a lentidão que o
    // navegador impõe a janelas em segundo plano): é o que dispara o som, o aviso do Windows e o número do ícone
    setInterval(novidades, 5000);
  });
})();
