/* Feed Positivo — app del celular */
(() => {
  "use strict";

  // ------------------------------------------------------------ estado local
  const LS = {
    get(k, d) { try { return JSON.parse(localStorage.getItem("fp_" + k)) ?? d; } catch { return d; } },
    set(k, v) { localStorage.setItem("fp_" + k, JSON.stringify(v)); },
  };
  const estado = {
    vistos: LS.get("vistos", {}),          // id -> timestamp
    reac: LS.get("reac", {}),              // id -> "like" | "dislike"
    guardados: LS.get("guardados", []),    // [{fid, ts, nota, ...item}]
    salida: LS.get("salida", []),          // feedback pendiente / enviado [{msg, enviado}]
    sonido: LS.get("sonido", false),
  };
  const guardar = () => {
    LS.set("vistos", estado.vistos); LS.set("reac", estado.reac); LS.set("guardados", estado.guardados);
    LS.set("salida", estado.salida); LS.set("sonido", estado.sonido);
  };

  let pedidos = [];
  let config = {}, feed = { items: [] }, cola = [], repaso = false, finMostrado = false;
  const $feed = document.getElementById("feed");

  // ------------------------------------------------------------ íconos
  const ICO = {
    like: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 21s-7.5-4.6-9.6-9.2C1 8.6 3 5 6.6 5c2 0 3.4 1.1 4.4 2.5C12 6.1 13.4 5 15.4 5 19 5 21 8.6 19.6 11.8 17.5 16.4 12 21 12 21z"/></svg>',
    no: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/></svg>',
    guardar: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M6 3h12a1 1 0 0 1 1 1v17l-7-4.5L5 21V4a1 1 0 0 1 1-1z"/></svg>',
    comentar: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M4 5h16v11H9l-5 4z"/></svg>',
    abrir: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/></svg>',
    play: '<svg viewBox="0 0 24 24" fill="#fff"><path d="M7 4l14 8-14 8z"/></svg>',
    sonOn: '<svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round"><path d="M4 9h4l5-4v14l-5-4H4z" fill="#fff"/><path d="M16.5 8.5a5 5 0 0 1 0 7M19 6a8.5 8.5 0 0 1 0 12"/></svg>',
    sonOff: '<svg viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round"><path d="M4 9h4l5-4v14l-5-4H4z" fill="#fff"/><path d="M17 9l5 6M22 9l-5 6"/></svg>',
  };

  const TEMAS = { ia: "IA", historia: "Historia", negocios: "Negocios", ciencia: "Ciencia y mente",
    entretenimiento: "Para disfrutar", meditacion: "Meditación" };

  // ------------------------------------------------------------ utilidades
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const dur = (s) => !s ? "" : s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min` : s >= 60 ? `${Math.round(s / 60)} min` : `${s} s`;
  let toastT;
  function toast(t) {
    const el = document.getElementById("toast");
    el.textContent = t; el.classList.add("ver");
    clearTimeout(toastT); toastT = setTimeout(() => el.classList.remove("ver"), 2200);
  }

  // ------------------------------------------------------------ feedback al curador
  function enviar(tipo, item, texto = "") {
    const msg = {
      fid: Date.now().toString(36) + Math.random().toString(36).slice(2, 8), tipo, texto, ts: new Date().toISOString(),
      item: item && { id: item.id, titulo: item.titulo_es || item.titulo, canal: item.canal, canal_id: item.canal_id,
        tema: item.tema, url: item.url, imagen: item.imagen, tipo: item.tipo },
    };
    estado.salida.push({ msg, enviado: 0 });
    guardar();
    vaciarSalida();
    return msg;
  }

  let enviando = false;
  async function vaciarSalida() {
    if (enviando || !config.ntfy_topic) return;
    enviando = true;
    const recibidos = new Set([...(feed.feedback_recibido || []), ...pedidos.map((p) => p.fid)]);
    const ahora = Date.now();
    for (const s of estado.salida) {
      if (recibidos.has(s.msg.fid)) { s.ok = true; continue; }
      // reenviar si nunca salió o si pasaron 11 h sin que el curador lo confirme (ntfy guarda 12 h)
      if (s.enviado && ahora - s.enviado < 11 * 3600e3) continue;
      try {
        const r = await fetch(`https://ntfy.sh/${config.ntfy_topic}`, { method: "POST", body: JSON.stringify(s.msg) });
        if (r.ok) s.enviado = ahora;
      } catch { break; }
    }
    estado.salida = estado.salida.filter((s) => !s.ok).slice(-400);
    guardar();
    enviando = false;
  }
  window.addEventListener("online", vaciarSalida);

  // ------------------------------------------------------------ ranking
  function pesosLocales() {
    const canal = {}, tema = {};
    const porId = Object.fromEntries(feed.items.map((i) => [i.id, i]));
    for (const [id, r] of Object.entries(estado.reac)) {
      const it = porId[id]; if (!it) continue;
      const v = r === "like" ? 1 : -1.5;
      canal[it.canal_id] = (canal[it.canal_id] || 0) + v;
      tema[it.tema] = (tema[it.tema] || 0) + v * 0.3;
    }
    return { canal, tema };
  }

  function armarCola() {
    const { canal, tema } = pesosLocales();
    const ahora = Date.now();
    const candidatos = feed.items.filter((it) =>
      !estado.vistos[it.id] && estado.reac[it.id] !== "dislike" && (canal[it.canal_id] || 0) > -3);
    const puntaje = (it) => {
      let p = (it.score || 6) + (canal[it.canal_id] || 0) + (tema[it.tema] || 0);
      if (it.tipo === "nota") { // las noticias pierden valor rápido
        const h = (ahora - new Date(it.agregado || 0)) / 3600e3; p -= h / 24;
      }
      return p + Math.random() * 2.5;
    };
    const baldes = {};
    for (const it of candidatos) {
      const b = it.tema === "meditacion" ? "meditacion" : it.tipo;
      (baldes[b] ||= []).push([puntaje(it), it]);
    }
    for (const b in baldes) baldes[b].sort((a, z) => z[0] - a[0]);
    const patron = ["short", "short", "video", "nota", "short", "historia", "short", "video", "short", "nota",
      "short", "largo", "video", "short", "meditacion", "short", "nota", "video"];
    const salida = [];
    let i = 0;
    while (Object.values(baldes).some((b) => b.length)) {
      let b = baldes[patron[i++ % patron.length]];
      if (!b || !b.length) {
        const llenos = Object.values(baldes).filter((x) => x.length).sort((a, z) => z.length - a.length);
        b = llenos[0];
      }
      salida.push(b.shift()[1]);
    }
    return salida;
  }

  function armarRepaso() {
    const items = feed.items.filter((it) => estado.reac[it.id] !== "dislike" && (it.score || 0) >= 7 && it.tipo !== "nota");
    return items.sort(() => Math.random() - 0.5);
  }

  // ------------------------------------------------------------ render
  function acciones(it) {
    const r = estado.reac[it.id];
    const g = estado.guardados.some((x) => x.id === it.id);
    return `<div class="acciones">
      <button class="si ${r === "like" ? "on" : ""}" data-acc="like"><span class="ico">${ICO.like}</span>Me gusta</button>
      <button class="no ${r === "dislike" ? "on" : ""}" data-acc="dislike"><span class="ico">${ICO.no}</span>No</button>
      <button class="${g ? "on" : ""}" data-acc="guardar"><span class="ico">${ICO.guardar}</span>Guardar</button>
      <button data-acc="comentar"><span class="ico">${ICO.comentar}</span>Curador</button>
      ${it.url ? `<a href="${esc(it.url)}" target="_blank" rel="noopener" data-acc="abrir"><span class="ico">${ICO.abrir}</span>Abrir</a>` : ""}
    </div>`;
  }

  function info(it) {
    const tema = TEMAS[it.tema] || "";
    const meta = [it.canal, dur(it.duracion), it.idioma === "en" ? "en inglés · subtítulos" : ""].filter(Boolean).join(" · ");
    return `<div class="info">
      ${tema ? `<span class="chip">${esc(tema)}</span>` : ""}
      <h2>${esc(it.titulo_es || it.titulo)}</h2>
      ${it.resumen_es ? `<p>${esc(it.resumen_es)}</p>` : ""}
      <div class="meta">${esc(meta)}</div>
      ${(it.tipo === "nota" || it.tipo === "historia") && it.url ? `<a class="leer" href="${esc(it.url)}" target="_blank" rel="noopener">${it.tipo === "nota" ? "Leer la nota" : "Ver más"}</a>` : ""}
    </div>`;
  }

  function crearCard(it) {
    const el = document.createElement("article");
    el.className = `card ${it.tipo}`;
    el.dataset.id = it.id;
    if (it.tipo === "short") {
      el.innerHTML = `<div class="medio"><div class="poster" style="background-image:url('${esc(it.imagen)}')"></div></div>${info(it)}${acciones(it)}`;
    } else if (it.tipo === "video" || it.tipo === "largo") {
      el.innerHTML = `<div class="medio" style="background-image:url('${esc(it.imagen)}')"><button class="play" aria-label="Reproducir"><span>${ICO.play}</span></button></div>${info(it)}${acciones(it)}`;
    } else if (it.tipo === "historia") {
      if (it.imagen) el.style.backgroundImage = `url('${it.imagen}')`;
      el.innerHTML = info(it) + acciones(it);
    } else {
      el.innerHTML = info(it) + acciones(it);
    }
    el._item = it;
    return el;
  }

  function cardFin() {
    const el = document.createElement("article");
    el.className = "card fin";
    const gen = feed.generado ? new Date(feed.generado).toLocaleString("es-AR", { hour: "2-digit", minute: "2-digit", day: "numeric", month: "short" }) : "—";
    el.innerHTML = `<div class="info"><span class="chip">Al día</span><h2>Viste todo lo nuevo</h2>
      <p>El curador busca contenido nuevo cada 4 horas (última vez: ${esc(gen)}). Mientras tanto, seguí con lo mejor que ya pasó por tu feed.</p></div>`;
    return el;
  }

  function agregarLote(n = 6) {
    for (let k = 0; k < n; k++) {
      if (!cola.length) {
        if (!finMostrado) { $feed.appendChild(cardFin()); finMostrado = true; }
        cola = armarRepaso(); repaso = true;
        if (!cola.length) return;
      }
      const it = cola.shift();
      const card = crearCard(it);
      $feed.appendChild(card);
      observador.observe(card);
    }
    // no acumular cientos de tarjetas en memoria
    const cards = $feed.querySelectorAll(".card");
    if (cards.length > 60) {
      const sobra = cards.length - 60, alto = cards[0].offsetHeight * sobra;
      for (let i = 0; i < sobra; i++) { detenerPlayer(cards[i]); cards[i].remove(); }
      $feed.scrollTop -= alto;
    }
  }

  // ------------------------------------------------------------ YouTube
  let ytListo = false;
  window.onYouTubeIframeAPIReady = () => { ytListo = true; const a = document.querySelector(".card.activa"); if (a) activar(a); };

  function crearPlayer(card, autoplay, conSonido) {
    const it = card._item;
    if (!ytListo || card._player) return;
    const medio = card.querySelector(".medio");
    const div = document.createElement("div");
    div.className = "player";
    medio.innerHTML = ""; medio.appendChild(div);
    card._player = new YT.Player(div, {
      videoId: it.yt, width: "100%", height: "100%",
      playerVars: { autoplay: autoplay ? 1 : 0, playsinline: 1, rel: 0, modestbranding: 1, cc_load_policy: 1,
        cc_lang_pref: "es", hl: "es", loop: it.tipo === "short" ? 1 : 0, playlist: it.tipo === "short" ? it.yt : undefined,
        mute: conSonido ? 0 : 1, controls: it.tipo === "short" ? 0 : 1 },
      events: {
        onReady: (e) => {
          try { e.target.setOption("captions", "track", { languageCode: "es" }); } catch {}
          if (autoplay) { conSonido ? e.target.unMute() : e.target.mute(); e.target.playVideo(); }
        },
      },
    });
  }

  function detenerPlayer(card) {
    if (card && card._player) { try { card._player.destroy(); } catch {} card._player = null;
      const it = card._item, medio = card.querySelector(".medio");
      if (medio && it.tipo === "short") medio.innerHTML = `<div class="poster" style="background-image:url('${esc(it.imagen)}')"></div>`;
      else if (medio) medio.innerHTML = `<button class="play" aria-label="Reproducir"><span>${ICO.play}</span></button>`;
    }
  }

  function activar(card) {
    if (card._item && card._item.tipo === "short") crearPlayer(card, true, estado.sonido);
  }

  // ------------------------------------------------------------ visibilidad
  const timers = new WeakMap();
  const observador = new IntersectionObserver((entradas) => {
    for (const e of entradas) {
      const card = e.target;
      if (e.isIntersecting && e.intersectionRatio > 0.6) {
        document.querySelectorAll(".card.activa").forEach((c) => { if (c !== card) { c.classList.remove("activa"); detenerPlayer(c); } });
        card.classList.add("activa");
        activar(card);
        timers.set(card, setTimeout(() => { if (card._item) { estado.vistos[card._item.id] = Date.now(); guardar(); } }, 1500));
        const cards = [...$feed.querySelectorAll(".card")];
        if (cards.indexOf(card) > cards.length - 4) agregarLote();
      } else {
        clearTimeout(timers.get(card));
      }
    }
  }, { threshold: [0, 0.6, 1] });

  // ------------------------------------------------------------ interacciones
  $feed.addEventListener("click", (ev) => {
    const card = ev.target.closest(".card"); if (!card || !card._item) return;
    const it = card._item;
    if (ev.target.closest(".play")) { crearPlayer(card, true, true); estado.sonido = true; pintarSonido(); return; }
    const b = ev.target.closest("[data-acc]");
    if (!b) {
      if (it.tipo === "short" && card._player) { // tocar el short = pausa / sigue
        const p = card._player; if (p.getPlayerState && p.getPlayerState() === 1) p.pauseVideo(); else { p.unMute(); p.playVideo(); }
        if (!estado.sonido) { estado.sonido = true; pintarSonido(); p.unMute(); }
      }
      return;
    }
    const acc = b.dataset.acc;
    if (acc === "like" || acc === "dislike") {
      const ya = estado.reac[it.id] === acc;
      if (ya) delete estado.reac[it.id]; else estado.reac[it.id] = acc;
      guardar();
      card.querySelector('[data-acc="like"]').classList.toggle("on", estado.reac[it.id] === "like");
      card.querySelector('[data-acc="dislike"]').classList.toggle("on", estado.reac[it.id] === "dislike");
      if (!ya) enviar(acc, it);
      if (acc === "dislike" && !ya) {
        toast("Anotado. Vas a ver menos de esto.");
        const sig = card.nextElementSibling; if (sig) setTimeout(() => sig.scrollIntoView({ behavior: "smooth" }), 350);
      }
    } else if (acc === "guardar") {
      abrirHoja("guardar", it, b);
    } else if (acc === "comentar") {
      abrirHoja("comentario", it);
    }
  });

  let hojaCtx = null;
  function abrirHoja(tipo, it, boton) {
    if (tipo === "guardar" && estado.guardados.some((x) => x.id === it.id)) {
      estado.guardados = estado.guardados.filter((x) => x.id !== it.id); guardar();
      boton && boton.classList.remove("on"); toast("Quitado de guardados"); return;
    }
    hojaCtx = { tipo, it, boton };
    document.getElementById("hoja-titulo").textContent = tipo === "guardar" ? "Guardar idea" : "Decile al curador";
    document.getElementById("hoja-sub").textContent = tipo === "guardar"
      ? "Opcional: anotá por qué te sirve (para IGB, para un reel, etc.)" : `Sobre: ${it.titulo_es || it.titulo}`;
    const ta = document.getElementById("hoja-texto");
    ta.value = ""; ta.placeholder = tipo === "guardar" ? "Ej: idea para un reel sobre..." : "Ej: más de Roma antigua, menos noticias de celulares, este canal me encanta...";
    document.getElementById("hoja").classList.remove("oculto");
    setTimeout(() => ta.focus(), 50);
  }
  document.getElementById("hoja-cancelar").onclick = () => document.getElementById("hoja").classList.add("oculto");
  document.getElementById("hoja-enviar").onclick = () => {
    const texto = document.getElementById("hoja-texto").value.trim();
    const { tipo, it, boton } = hojaCtx;
    if (tipo === "comentario" && !texto) return;
    const msg = enviar(tipo, it, texto);
    if (tipo === "guardar") {
      estado.guardados.unshift({ fid: msg.fid, ts: msg.ts, nota: texto, ...msg.item }); guardar();
      boton && boton.classList.add("on"); toast("Guardado");
    } else toast("El curador lo va a tener en cuenta en la próxima búsqueda");
    document.getElementById("hoja").classList.add("oculto");
  };

  // sonido
  const $son = document.getElementById("btn-sonido");
  function pintarSonido() { $son.innerHTML = estado.sonido ? ICO.sonOn : ICO.sonOff; guardar(); }
  $son.onclick = () => {
    estado.sonido = !estado.sonido; pintarSonido();
    const a = document.querySelector(".card.activa");
    if (a && a._player) { estado.sonido ? a._player.unMute() : a._player.mute(); }
    else if (a) activar(a);
  };

  // pestañas
  document.querySelectorAll(".tabs button").forEach((b) => b.onclick = () => {
    document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("activo", x === b));
    const tab = b.dataset.tab, g = tab !== "feed";
    document.getElementById("guardados").classList.toggle("oculto", tab !== "guardados");
    document.getElementById("cambios").classList.toggle("oculto", tab !== "cambios");
    $feed.classList.toggle("oculto", g);
    $son.classList.toggle("oculto", g);
    if (g) { detenerPlayer(document.querySelector(".card.activa")); tab === "guardados" ? pintarGuardados() : pintarCambios(); }
    else { const a = document.querySelector(".card.activa"); if (a) activar(a); }
  });

  function pintarGuardados() {
    const todos = [...estado.guardados];
    for (const g of feed.guardados || []) if (!todos.some((x) => x.fid === g.fid || x.id === g.id)) todos.push(g);
    document.getElementById("lista-guardados").innerHTML = todos.length ? todos.map((g) => `
      <a class="g-item" href="${esc(g.url)}" target="_blank" rel="noopener">
        ${g.imagen ? `<img src="${esc(g.imagen)}" alt="" loading="lazy">` : ""}
        <div><h4>${esc(g.titulo)}</h4><p>${esc(g.canal || "")}</p>${g.nota ? `<p class="nota">${esc(g.nota)}</p>` : ""}</div>
      </a>`).join("") : `<p class="sub">Todavía no guardaste nada. Tocá "Guardar" en cualquier publicación.</p>`;
    const pend = estado.salida.length;
    document.getElementById("estado").textContent =
      `Feed actualizado: ${feed.generado ? new Date(feed.generado).toLocaleString("es-AR") : "—"} · ${feed.items.length} publicaciones en la reserva` +
      (pend ? ` · ${pend} reacciones esperando al curador` : "") +
      ((feed.reglas || []).length ? ` · Reglas del curador: ${feed.reglas.join(" | ")}` : "");
  }

  // ------------------------------------------------------------ pedidos de cambio
  const $clave = document.getElementById("clave");
  async function cargarPedidos() {
    try { pedidos = (await (await fetch("pedidos.json", { cache: "no-store" })).json()).pedidos || []; } catch { pedidos = []; }
  }
  function pintarCambios() {
    document.getElementById("clave-caja").classList.toggle("oculto", !!LS.get("clave", ""));
    const mios = LS.get("mis_pedidos", []);
    const lista = mios.map((m) => ({ ...m, ...(pedidos.find((p) => p.fid === m.fid) || { estado: "enviado" }) }));
    for (const p of pedidos) if (!lista.some((x) => x.fid === p.fid)) lista.push(p);
    lista.sort((a, z) => (z.ts || "").localeCompare(a.ts || ""));
    const nombre = { enviado: "Enviado", pendiente: "En cola", procesando: "Trabajando", hecho: "Hecho", error: "No se pudo" };
    document.getElementById("lista-pedidos").innerHTML = lista.length ? lista.map((p) => `
      <div class="pedido"><div class="est ${esc(p.estado)}">${esc(nombre[p.estado] || p.estado)}</div>
      <div>${esc(p.texto)}</div>${p.respuesta ? `<div class="resp">${esc(p.respuesta)}</div>` : ""}</div>`).join("")
      : `<p class="sub">Todavía no pediste cambios.</p>`;
  }
  document.getElementById("btn-cambio").onclick = async () => {
    const ta = document.getElementById("cambio-texto"), texto = ta.value.trim();
    if (!texto) return;
    let clave = LS.get("clave", "");
    if (!clave) {
      clave = $clave.value.trim().toLowerCase();
      if (!clave) { toast("Falta la clave de cambios"); $clave.focus(); return; }
      const h = [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(clave)))]
        .map((b) => b.toString(16).padStart(2, "0")).join("");
      if (h !== config.clave_cambios_sha256) { toast("Esa clave no es correcta"); return; }
      LS.set("clave", clave);
    }
    const msg = { fid: "c" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6), tipo: "cambio", texto, clave, ts: new Date().toISOString() };
    estado.salida.push({ msg, enviado: 0 }); guardar(); vaciarSalida();
    const mios = LS.get("mis_pedidos", []); mios.push({ fid: msg.fid, texto, ts: msg.ts }); LS.set("mis_pedidos", mios.slice(-100));
    ta.value = ""; toast("Pedido enviado. Mirá acá cómo avanza."); pintarCambios();
  };
  // dictado por voz (si el navegador lo permite; si no, usá el micrófono del teclado)
  const Reco = window.SpeechRecognition || window.webkitSpeechRecognition;
  const $dictar = document.getElementById("btn-dictar");
  if (!Reco) $dictar.onclick = () => { document.getElementById("cambio-texto").focus(); toast("Tocá el micrófono del teclado para dictar"); };
  else {
    let reco = null;
    $dictar.onclick = () => {
      if (reco) { reco.stop(); return; }
      reco = new Reco(); reco.lang = "es-AR"; reco.continuous = true; reco.interimResults = true;
      const ta = document.getElementById("cambio-texto"), base = ta.value ? ta.value + " " : "";
      reco.onresult = (e) => { ta.value = base + [...e.results].map((r) => r[0].transcript).join(" "); };
      reco.onend = () => { reco = null; $dictar.classList.remove("grabando"); $dictar.textContent = "Dictar"; };
      reco.onerror = () => { toast("No pude usar el micrófono. Probá con el del teclado."); };
      reco.start(); $dictar.classList.add("grabando"); $dictar.textContent = "Listo";
    };
  }
  setInterval(async () => {
    if (!document.getElementById("cambios").classList.contains("oculto")) { await cargarPedidos(); pintarCambios(); }
  }, 30000);

  // ------------------------------------------------------------ arranque
  async function cargar() {
    pintarSonido();
    try { config = await (await fetch("config.json", { cache: "no-store" })).json(); } catch {}
    try { feed = await (await fetch("feed.json", { cache: "no-store" })).json(); } catch { feed = { items: [] }; }
    feed.items ||= [];
    await cargarPedidos();
    // limpiar vistos viejos (más de 120 días)
    const lim = Date.now() - 120 * 864e5;
    for (const k in estado.vistos) if (estado.vistos[k] < lim) delete estado.vistos[k];
    cola = armarCola();
    if (!feed.items.length) {
      $feed.innerHTML = `<article class="card fin"><div class="info"><span class="chip">Arrancando</span><h2>El curador está buscando contenido</h2><p>La primera tanda tarda unos minutos. Volvé a abrir la app en un rato.</p></div></article>`;
    } else agregarLote(8);
    vaciarSalida();
  }

  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
  cargar();
})();
