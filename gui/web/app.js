"use strict";
/* Burdamix window. The program side is gui/backend.py (window.pywebview.api). Opened in a normal browser with
   ?demo it uses a fake program side, to look at and adjust the design without downloading anything. */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = sec => `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
/* A folder as people say it. On the phone the whole path (/storage/emulated/0/Android/data/...) means nothing and never fits, so only its
   last two folders are shown; the whole path stays in the tooltip. On the desktop it is shown as it is. */
const folderShort = path => String(path || "").split(/[\\/]+/).filter(Boolean).slice(-2).join(" / ") || String(path || "");
const folderLabel = path => matchMedia("(max-width: 760px)").matches ? String(path || "").split(/[\\/]+/).filter(Boolean).slice(-2).join(" / ") : path;

function firstGrapheme(str, fallback = "♪") {
  const s = String(str || "").trim();
  if (!s) return fallback;
  let ch = "";
  if (typeof Intl !== "undefined" && Intl.Segmenter) {
    const it = new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(s)[Symbol.iterator]().next();
    ch = it && it.value ? it.value.segment : "";
  } else {
    ch = Array.from(s)[0] || "";
  }
  // Strip any lone UTF-16 surrogates so encodeURIComponent never throws URIError
  ch = ch.replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?:[^\uD800-\uDBFF]|^)[\uDC00-\uDFFF]/g, "");
  if (!ch) return fallback;
  return /^[a-z\u00e0-\u024f]/i.test(ch) ? ch.toLocaleUpperCase() : ch;
}

function fallbackCoverSvg(label = "♪", hue = 128) {
  const ch = firstGrapheme(label, "♪");
  const h1 = Number(hue) || 128, h2 = (h1 + 48) % 360;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120" viewBox="0 0 120 120"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="hsl(${h1},52%,44%)"/><stop offset="1" stop-color="hsl(${h2},58%,22%)"/></linearGradient></defs><rect width="120" height="120" fill="url(#g)"/><text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle" fill="#ffffff" font-family="system-ui,sans-serif" font-weight="700" font-size="48">${ch.replace(/[<>&"]/g, "")}</text></svg>`;
  return "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
}

let api = null;
const S = { view: "home", state: {}, cur: null, running: false, poll: null, rows: {}, favCount: 200, stack: [], wifiWait: false, queuePaused: false };
const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
let previewAudio = null, previewBtnActive = null;

function stopPreview() {
  if (previewAudio) {
    try { previewAudio.pause(); previewAudio.removeAttribute("src"); previewAudio.load(); } catch (e) { /* safe */ }
  }
  if (previewBtnActive) { previewBtnActive.classList.remove("playing"); previewBtnActive = null; }
}

function togglePreview(url, btn) {
  if (!url) return;
  if (previewBtnActive === btn && previewAudio && !previewAudio.paused) return stopPreview();
  stopPreview();
  if (!previewAudio) {
    previewAudio = new Audio();
    previewAudio.addEventListener("ended", stopPreview);
    previewAudio.addEventListener("error", () => { stopPreview(); toast("No pude reproducir la muestra de 30 s.", true); });
  }
  previewBtnActive = btn;
  btn.classList.add("playing");
  previewAudio.src = url;
  previewAudio.play().catch(() => stopPreview());
}

async function call(name, ...args) {
  if (needsNet(name) && navigator.onLine === false) return { error: OFFLINE_TEXT };      // net.js: only these need internet
  try { return await api[name](...args); }
  catch (e) { return { error: "Algo salió mal dentro del programa." + (e && e.name ? ` (${e.name}: ${String(e.message || "").slice(0, 160)})` : "") }; }
}

function toast(text, bad = false, action = null) {
  const el = document.createElement("div");
  el.className = "toast" + (bad ? " bad" : "") + (action ? " has-action" : "");
  const label = document.createElement("span");
  label.textContent = text;
  el.append(label);
  const close = () => {
    if (!el.isConnected || el.classList.contains("out")) return;
    el.classList.remove("in"); el.classList.add("out");
    setTimeout(() => el.remove(), 200);
  };
  if (action) {
    const button = document.createElement("button");
    button.type = "button"; button.className = "toast-action"; button.textContent = action.label;
    button.onclick = () => { action.run(); close(); };
    el.append(button);
  }
  $("#toasts").append(el);
  requestAnimationFrame(() => requestAnimationFrame(() => el.classList.add("in")));
  setTimeout(close, action ? 7000 : 4200);
}

const ICONS = {
  alert: '<svg viewBox="0 0 24 24"><path d="M12 8v5M12 16.5h.01"/><path d="M10.3 3.9 2.6 17.2A2 2 0 0 0 4.3 20h15.4a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>',
  search: '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>',
  retry: '<svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>',
};
const SEARCH_EXAMPLES = ["badtrip mora", "Blinding Lights The Weeknd", "Starboy"];

/* A sliding highlight under the active item: moves with a transform, first placement without animation. */
function placeInd(ind, target, vertical) {
  if (!ind || !target || !target.offsetWidth) return;
  ind.style.opacity = "";
  const first = !ind.classList.contains("ready");
  if (first) ind.style.transition = "none";
  if (vertical) ind.style.transform = `translateY(${target.offsetTop}px)`;
  else { ind.style.width = target.offsetWidth + "px"; ind.style.transform = `translateX(${target.offsetLeft}px)`; }
  if (first) { void ind.offsetWidth; ind.style.transition = ""; ind.classList.add("ready"); }
}
const moveNavInd = () => placeInd($("#nav-ind"), $(".nav.active"), true);
const moveSegInd = () => placeInd($("#fav-counts .seg-ind"), $("#fav-counts button.on"), false);

/* ---------- navigation ---------- */
function show(view) {
  stopPreview();
  S.view = view;
  closeLyrics();
  $("#app").dataset.view = view;
  $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + view));
  $$(".nav").forEach(n => n.classList.toggle("active", n.dataset.view === view));
  if (view === "tutorial") refreshState();
  if (view === "settings") loadSettings();
  if (view === "tags") { refreshRenameExample(); openPicker(); }
  if (view === "library") Player.open();
  if (view === "stats") loadStats();
  if (innerWidth <= 760) $("#app").classList.remove("sidebar-open");
  moveNavInd();
  if (view === "favorites") requestAnimationFrame(moveSegInd);
}

function setSidebar(open) {
  $("#app").classList.toggle("sidebar-open", open);
  try { localStorage.setItem("sidebar", open ? "1" : "0"); } catch (e) { /* private mode: not remembered */ }
}

/* ---------- connection state ---------- */
async function refreshState() {
  S.state = await call("get_state");
  const st = S.state, conn = $("#conn");
  conn.className = "conn " + (!st.configured ? "bad" : "ok");
  $("span", conn).textContent = !st.configured ? "Spotify sin conectar" : st.logged_in ? "Spotify conectado" : "App conectada · sin sesión";
  $("#version").textContent = `v${st.version || ""}${st.ytdlp ? " · yt-dlp " + st.ytdlp : ""}`;
  $("#redirect").textContent = st.redirect_uri || "";
  $("#step1-ok").classList.toggle("hidden", !st.configured);
  $("#step2-ok").classList.toggle("hidden", !st.logged_in);
  $("#about").textContent = `Burdamix ${st.version || ""} · yt-dlp ${st.ytdlp || "?"} · Carpeta de datos del programa aparte de tus canciones.`;
  return st;
}

/* ---------- home: paste a link ---------- */
function setHero(view, compact) {
  $(view === "home" ? "#home-hero" : "#fav-hero").classList.toggle("compact", compact);
  if (view === "home") { $("#home-dock").classList.toggle("has-results", compact); syncClear(); }
}

/* The clear button shows while there is something to clear: text typed, or results on screen. */
function syncClear() {
  $("#clear").classList.toggle("hidden", !($("#link").value || $("#home-dock").classList.contains("has-results")));
}

/* Back to the clean start (big logo, the record turning, nothing searched). A download in progress is not interrupted. */
function clearSearch() {
  if (S.running) return toast("Hay una descarga en curso. Espera a que termine o cancélala.", true);
  newSearch("home");
}

function showLoading(view, text) {
  const row = `<div class="sk-row"><div class="sk img"></div><div><div class="sk l1"></div><div class="sk l2"></div></div><div class="sk l3"></div></div>`;
  $(view === "home" ? "#home-results" : "#fav-results").innerHTML =
    `<div class="skeleton" role="status"><div class="sk-status"><i class="spin"></i><span>${esc(text)}</span></div><div class="sk-list">${row.repeat(4)}</div></div>`;
}

async function submitLink() {
  const url = $("#link").value.trim();
  if (!url) return;
  if (S.running) return toast("Hay una descarga en curso. Espera a que termine o cancélala.", true);
  $("#send").disabled = true;
  setHero("home", true);
  clearOther("home");
  S.stack = [];
  S.retry = () => { $("#link").value = url; submitLink(); };
  const isLink = /https?:\/\/|spotify[:.]|\/(track|album|playlist)\//i.test(url);
  showLoading("home", isLink ? "Leyendo el enlace en Spotify…" : "Buscando la canción…");
  const r = await call("preview", url);
  $("#send").disabled = false;
  handlePreview("home", r);
}

async function submitFavorites() {
  if (S.running) return toast("Hay una descarga en curso. Espera a que termine o cancélala.", true);
  const custom = parseInt($("#fav-custom").value, 10);
  const n = custom > 0 ? custom : S.favCount;
  S.retry = submitFavorites;
  $("#fav-go").disabled = true;
  setHero("favorites", true);
  clearOther("favorites");
  showLoading("favorites", "Leyendo tus favoritas en Spotify (con muchas puede tardar unos segundos)…");
  const r = await call("preview_liked", n || null);
  $("#fav-go").disabled = false;
  handlePreview("favorites", r);
}

function clearOther(view) {
  if (S.cur && S.cur.view !== view && S.cur.phase !== "running") S.cur = null;
  $(view === "home" ? "#fav-results" : "#home-results").innerHTML = "";
}

function handlePreview(view, r) {
  const box = $(view === "home" ? "#home-results" : "#fav-results");
  if (r.error) {
    S.cur = null;
    const needsSetup = r.error === "login_required" || r.error === "setup_required";
    const notFound = view === "home" && typeof r.error === "string" && r.error.startsWith("No encontré esa canción");
    if (notFound) {
      const asked = $("#link").value.trim();
      box.innerHTML = `<div class="panel with-ic empty"><div class="panel-ic">${ICONS.search}</div><div class="panel-body">
        <h3>No encontré «${esc(asked)}»</h3>
        <p class="muted">Escribe el título y el artista juntos. Por ejemplo:</p>
        <div class="suggest">${SEARCH_EXAMPLES.map(e => `<button type="button" class="chip-btn" data-fill="${esc(e)}">${esc(e)}</button>`).join("")}</div>
        <p class="muted small">También puedes pegar el enlace de la canción, el álbum o la playlist en Spotify.</p></div></div>`;
      $$("[data-fill]", box).forEach(b => b.onclick = () => { $("#link").value = b.dataset.fill; submitLink(); });
      return;
    }
    const offline = r.error === OFFLINE_TEXT;
    box.innerHTML = `<div class="panel with-ic ${needsSetup || offline ? "warn" : "bad"}"><div class="panel-ic">${ICONS.alert}</div><div class="panel-body">
      <h3>${needsSetup ? "Falta un paso" : offline ? "Sin conexión" : "No se pudo leer"}</h3>
      <p>${esc(r.message || r.error)}</p>
      ${needsSetup ? '<div class="btn-row"><button class="btn primary" id="go-tutorial">Ir al tutorial</button></div>'
        : S.retry ? `<div class="btn-row"><button class="btn" id="retry">${ICONS.retry} Reintentar</button></div>` : ""}</div></div>`;
    const go = $("#go-tutorial", box);
    if (go) go.onclick = () => show("tutorial");
    const again = $("#retry", box);
    if (again) again.onclick = () => S.retry();
    return;
  }
  S.cur = { view, data: r, selected: new Set(r.preselect || r.items.filter(i => !i.already).map(i => i.key)), status: {}, phase: "idle", summary: null };
  renderResults();
  const scroller = $(view === "home" ? "#home-scroll" : "#fav-scroll");
  scroller.scrollTop = 0;
}

/* ---------- the list ---------- */
const KIND = { song: "Canción", album: "Álbum", playlist: "Playlist", liked: "Mis favoritos", search: "Resultados", artist: "Artista", batch: "Lista de texto" };
const KIND_LABEL = { album: "Álbum", ep: "EP", single: "Sencillo", other: "Disco", compilation: "Recopilatorio", live: "En vivo" };
const STAGE_AT = { queued: 0, searching: 1, downloading: 2, converting: 3 };
const STATE_TEXT = { queued: "En cola", searching: "Buscando…", downloading: "Descargando…", converting: "Convirtiendo…" };

const avatar = (text, extra = "") => `<div class="cover-lg avatar ${extra}">${esc(firstGrapheme(text, "?"))}</div>`;

function cardHTML(card) {
  if (card.type === "artist") {
    return `<button class="card" data-key="${esc(card.key)}" title="${esc(card.title)}"><span class="card-cover round"><span class="initial">${esc(firstGrapheme(card.title, "?"))}</span>${card.picture ? `<img src="${BLANK}" alt="" data-cover="${esc(card.key)}">` : ""}</span>
      <span class="card-t"><span class="kind">Artista</span><b>${esc(card.title)}</b><span class="muted small">Sus canciones populares y toda su discografía</span></span></button>`;
  }
  const bits = [card.artist, card.year, card.tracks ? plural(card.tracks, "canción", "canciones") : ""].filter(Boolean).join(" · ");
  return `<button class="card" data-key="${esc(card.key)}" title="${esc(card.title)}"><span class="card-cover sleeve">${DISC}<img src="${BLANK}" alt="" data-cover="${esc(card.key)}"></span>
    <span class="card-t"><span class="kind">${KIND_LABEL[card.kind] || "Álbum"} completo</span><b>${esc(card.title)}</b><span class="muted small">${esc(bits)}</span></span></button>`;
}

/* A record is an album, an EP, a compilation or a live disc: it comes in a sleeve with the vinyl tucked inside (it slides out a
   little on hover). A single does not: it stays a plain cover. */
const DISC = '<i class="disc" aria-hidden="true"></i>';

function albumTile(album) {
  const cover = `<img src="${BLANK}" alt="" data-cover="${esc(album.key)}">`;
  return `<button class="album${album.kind === "single" ? " single" : ""}" data-key="${esc(album.key)}" title="${esc(album.title)}">${album.kind === "single" ? cover : `<span class="sleeve">${DISC}${cover}</span>`}
    <b>${esc(album.title)}</b><span class="muted small">${[album.year, KIND_LABEL[album.kind] || "Álbum"].filter(Boolean).join(" · ")}</span></button>`;
}

function discographyHTML(albums) {
  const main = albums.filter(a => a.kind !== "single"), singles = albums.filter(a => a.kind === "single");
  let html = `<h3 class="section">Discografía <span class="muted small">${plural(albums.length, "lanzamiento", "lanzamientos")} · pulsa uno para descargarlo entero</span></h3>`;
  if (main.length) html += `<div class="albums">${main.map(albumTile).join("")}</div>`;
  if (singles.length) html += `<details class="singles"><summary>Sencillos (${singles.length})</summary><div class="albums">${singles.map(albumTile).join("")}</div></details>`;
  return html;
}

function renderResults() {
  const c = S.cur;
  if (!c) return;
  const d = c.data, box = $(c.view === "home" ? "#home-results" : "#fav-results");
  const cover = c.view === "favorites" || d.kind === "liked"
    ? '<div class="cover-lg fav"><svg viewBox="0 0 24 24"><path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/></svg></div>'
    : d.cover ? `<img class="cover-lg" src="${esc(d.cover)}" alt="">` : avatar(d.title);
  const title = d.kind === "liked" ? "Tus canciones favoritas" : d.title;
  const meta = d.limited ? `Las ${d.items.length} más recientes de ${d.total}` : plural(d.items.length, "canción", "canciones");

  let notes = "";
  if (d.interludes.length) notes += `<p class="note">Se omiten ${plural(d.interludes.length, "pista corta", "pistas cortas")} (intros, interludios): ${esc(d.interludes.join(", "))}.</p>`;
  if (d.repeated) notes += `<p class="note">${plural(d.repeated, "canción repetida", "canciones repetidas")} en la lista: se baja una sola vez.</p>`;

  const listTitle = d.kind === "artist" ? `<h3 class="section">Canciones populares</h3>` : "";
  box.innerHTML = `
    ${d.back ? '<button class="linkish back" id="back">← Volver</button>' : ""}
    <div class="list-head">${cover}<div>
      <div class="kind">${KIND[d.kind]}</div><h2 title="${esc(title)}">${esc(title)}</h2>${d.subtitle ? `<div class="muted">${esc(d.subtitle)}</div>` : ""}
      <div class="muted">${esc(meta)} · <span title="${esc(d.folder)}">se guarda en ${esc(folderLabel(d.folder))}</span></div></div></div>
    <div id="summary-slot"></div>${notes}
    ${(d.cards || []).length ? `<div class="cards">${d.cards.map(cardHTML).join("")}</div>` : ""}
    ${(d.albums || []).length ? discographyHTML(d.albums) : ""}
    ${listTitle}
    <div class="list-tools"><span class="muted small" id="sel-count"></span>
      <span><button class="linkish" id="sel-all">Marcar todas</button><button class="linkish" id="sel-none">Ninguna</button></span></div>
    <div class="tracks" id="tracks"></div>
    <div class="bar-wrap"><div class="action-bar" id="bar"></div></div>`;

  const jobs = [];
  const list = $("#tracks", box);
  S.rows = {};
  d.items.forEach((item, index) => {
    const row = document.createElement("div");
    row.className = "row";
    row.style.setProperty("--i", index);
    row.innerHTML = `<input type="checkbox" aria-label="Marcar">
      <img src="${esc(item.cover || BLANK)}" alt="" loading="lazy">
      <div class="t"><b title="${esc(item.title)}">${item.number ? `<span class="tno">${item.number}</span>` : ""}${esc(item.title)}</b><span>${esc(item.artists)}${item.saved ? " · guardada " + esc(item.saved) : ""}</span><span class="why hidden"></span>
        <div class="stages hidden" aria-hidden="true"><i></i><i></i><i></i></div></div>
      <div class="row-acts">${item.preview_url ? '<button type="button" class="preview-btn" aria-label="Escuchar muestra 30 s" title="Pre-escucha de 30 s"><svg viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z"/></svg></button>' : ""}<span class="row-order-btns"><button type="button" data-ord="up" aria-label="Subir" title="Subir en la cola">↑</button><button type="button" data-ord="dn" aria-label="Bajar" title="Bajar en la cola">↓</button></span></div>
      <div class="dur">${fmt(item.seconds)}</div><div class="state"></div>`;
    $("input", row).onchange = ev => { ev.target.checked ? c.selected.add(item.key) : c.selected.delete(item.key); paintBar(); paintRow(item.key); };
    const prevBtn = $(".preview-btn", row);
    if (prevBtn) prevBtn.onclick = ev => { ev.stopPropagation(); togglePreview(item.preview_url, prevBtn); };
    $$("[data-ord]", row).forEach(ob => ob.onclick = ev => { ev.stopPropagation(); movePendingItem(item.key, ob.dataset.ord === "up" ? -1 : 1); });
    S.rows[item.key] = row;
    list.append(row);
    paintRow(item.key);
    if (!item.cover) jobs.push({ key: item.key, img: $("img", row) });
  });
  $$("[data-cover]", box).forEach(img => jobs.push({ key: img.dataset.cover, img }));
  $$(".card, .album", box).forEach(el => el.onclick = () => openCard(el.dataset.key));
  const back = $("#back", box);
  if (back) back.onclick = goBack;
  $("#sel-all", box).onclick = () => setAll(true);
  $("#sel-none", box).onclick = () => setAll(false);
  if (c.summary) paintSummary();
  paintBar();
  if (jobs.length) lazyCovers(d.view, jobs);
}

/* Pictures of a long list or of many albums come a few at a time, and only the ones on screen (or about to be): the list shows
   at once and the pictures fill in from the top. Each picture can take a second or two when the first service refuses us, so
   an artist's 148 albums must not wait behind the 50 songs above them, nor all be asked for before the first one shows. */
function lazyCovers(view, jobs) {
  const byImg = new Map(jobs.map(job => [job.img, job]));
  const ready = new Set();           // on screen, not asked for yet
  let running = 0;
  const alive = () => S.cur && S.cur.data.view === view;
  const next = () => {
    const first = [...ready].sort((a, b) => (a.img.compareDocumentPosition(b.img) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1))[0];
    if (first) ready.delete(first);
    return first;
  };
  const worker = async () => {
    running++;
    try {
      for (let job = next(); job; job = next()) {
        if (!alive()) return;
        if (!job.img.isConnected) { byImg.delete(job.img); io.unobserve(job.img); continue; }
        byImg.delete(job.img); io.unobserve(job.img);
        const url = await call("item_cover", view, job.key);
        if (typeof url === "string" && url.startsWith("data:") && job.img.isConnected) {
          job.img.src = url;
          const sleeve = job.img.closest(".sleeve");
          if (sleeve) sleeve.style.setProperty("--cover", `url("${url}")`);   // the vinyl's label is the album's cover
        }
      }
    } finally { running--; }
  };
  const kick = () => { while (running < 4 && ready.size > running) worker(); };
  const io = new IntersectionObserver(entries => {
    if (!alive()) return io.disconnect();
    entries.forEach(e => { const job = byImg.get(e.target); if (job) e.isIntersecting ? ready.add(job) : ready.delete(job); });
    kick();
  }, { rootMargin: "300px 0px" });
  jobs.forEach(job => io.observe(job.img));
}

async function openCard(key) {
  if (S.running) return toast("Hay una descarga en curso. Espera a que termine o cancélala.", true);
  const previous = S.cur && S.cur.data;
  showLoading("home", "Abriendo…");
  const r = await call("open_card", key);
  if (r.error) { toast(r.error, true); renderResults(); return; }
  if (previous) S.stack.push(previous);
  handlePreview("home", r);
}

function goBack() {
  if (S.running) return toast("Hay una descarga en curso. Espera a que termine o cancélala.", true);
  const previous = S.stack.pop();
  if (!previous) return;
  S.cur = { view: "home", data: previous, selected: new Set(previous.preselect || previous.items.filter(i => !i.already).map(i => i.key)), status: {}, phase: "idle", summary: null };
  renderResults();
  $("#home-scroll").scrollTop = 0;
}

function setAll(on) {
  const c = S.cur;
  if (!c || c.phase === "running") return;
  const before = c.selected;
  c.selected = new Set(on ? c.data.items.map(i => i.key) : []);
  c.data.items.forEach(i => paintRow(i.key));
  paintBar();
  if (before.size === c.selected.size) return;   // nothing changed: nothing to undo
  toast(on ? "Todas marcadas" : "Ninguna marcada", false, { label: "Deshacer", run: () => {
    if (S.cur !== c || c.phase !== "idle") return;
    c.selected = before;
    c.data.items.forEach(i => paintRow(i.key));
    paintBar();
  } });
}

function paintRow(key) {
  const c = S.cur, row = S.rows[key];
  if (!c || !row) return;
  const item = c.data.items.find(i => i.key === key);
  const st = c.status[key], box = $("input", row), state = $(".state", row), why = $(".why", row), stages = $(".stages", row);
  stages.classList.add("hidden");
  const running = c.phase === "running";
  box.checked = c.selected.has(key);
  box.disabled = running || c.phase === "finished";
  row.classList.toggle("off", !c.selected.has(key) && !st);
  state.className = "state";
  why.classList.add("hidden");
  if (!st) { state.textContent = item.already ? "Ya descargada" : ""; return; }
  if (st.state === "done") {
    state.className = "state ok"; state.textContent = st.existed ? "Ya estaba" : "Listo";
    if (!st.flashed) { st.flashed = true; row.classList.remove("flash"); void row.offsetWidth; row.classList.add("flash"); }
  }
  else if (st.state === "failed") {
    state.className = "state bad"; state.textContent = "No se pudo";
    why.textContent = st.reason || ""; why.classList.remove("hidden");
  } else {
    state.className = "state busy"; state.innerHTML = `<i class="spin"></i>${STATE_TEXT[st.state] || ""}`;
    stages.dataset.at = STAGE_AT[st.state] ?? 0; stages.classList.remove("hidden");
  }
}

function counts() {
  const c = S.cur, vals = Object.values(c.status);
  return { total: Object.keys(c.status).length, ok: vals.filter(v => v.state === "done").length, bad: vals.filter(v => v.state === "failed").length };
}

function queueSummary(c) {
  const all = Object.values(c.status), count = state => all.filter(v => v.state === state).length;
  const active = count("searching") + count("downloading") + count("converting"), queued = count("queued"), ok = count("done");
  return [ok ? plural(ok, "lista", "listas") : "", active ? `${active} en curso` : "", queued ? `${queued} en cola` : ""].filter(Boolean).join(" · ");
}

function paintBar() {
  const c = S.cur;
  if (!c) return;
  const bar = $("#bar"), n = c.selected.size, all = c.data.items.length;
  if (!bar) return;
  const already = c.data.items.filter(i => i.already).length;
  const selCount = $("#sel-count");
  if (selCount) selCount.textContent = `${n} de ${all} marcadas${already ? ` · ${already} ya descargadas` : ""}`;

  const changed = bar.dataset.phase !== c.phase;
  if (c.phase === "running" && !changed && $(".progress i", bar)) {
    const k = counts(), done = k.ok + k.bad, total = Object.keys(c.status).length;
    $("#bar-text", bar).innerHTML = `<b>Descargando</b> · ${done} de ${total}${k.bad ? ` · ${k.bad} con problemas` : ""}`;
    $("#bar-sub", bar).textContent = queueSummary(c);
    $(".progress i", bar).style.width = (total ? Math.round(done / total * 100) : 0) + "%";
    return;
  }
  bar.dataset.phase = c.phase;
  if (changed) { bar.classList.remove("swap"); void bar.offsetWidth; bar.classList.add("swap"); }
  if (c.phase === "idle") {
    bar.innerHTML = `<div class="grow"><b>${plural(n, "canción", "canciones")}</b> para descargar<div class="muted small">MP3 con la mejor calidad que da YouTube</div></div>
      <button class="btn primary big" style="margin:0" id="go" ${n ? "" : "disabled"}>Descargar ${n || ""}</button>`;
    $("#go").onclick = startDownload;
  } else if (c.phase === "running") {
    const k = counts(), done = k.ok + k.bad, total = Object.keys(c.status).length;
    bar.innerHTML = `<div class="grow"><span id="bar-text"><b>Descargando</b> · ${done} de ${total}${k.bad ? ` · ${k.bad} con problemas` : ""}</span>
      <div class="muted small" id="bar-sub">${esc(S.wifiWait ? "Pausado: esperando conexión Wi‑Fi…" : S.queuePaused ? "Cola en pausa por el usuario." : queueSummary(c))}</div>
      <div class="progress" role="progressbar" aria-label="Progreso de la descarga"><i style="width:${total ? Math.round(done / total * 100) : 0}%"></i></div></div>
      ${S.wifiWait ? '<button class="btn" id="go-mobile-once" type="button">Continuar con datos esta vez</button>' : ""}
      <button class="btn" id="dl-pause" type="button">${S.queuePaused ? "Reanudar" : "Pausar"}</button>
      <button class="btn danger" id="cancel">Cancelar</button>`;
    $("#cancel").onclick = async () => { await call("cancel_download"); toast("Cancelando: terminan las que ya empezaron."); };
    $("#dl-pause").onclick = async () => {
      const nextPause = !S.queuePaused;
      await call(nextPause ? "download_pause" : "download_resume");
      S.queuePaused = nextPause;
      bar.dataset.phase = "";
      paintBar();
    };
    const mob = $("#go-mobile-once");
    if (mob) mob.onclick = async () => { S.wifiWait = false; await call("download_allow_mobile_once"); bar.dataset.phase = ""; paintBar(); toast("Continuando con datos móviles en esta descarga."); };
  } else {
    const k = counts();
    bar.innerHTML = `<div class="grow"><b>${plural(k.ok, "canción descargada", "canciones descargadas")}</b>${k.bad ? ` · ${k.bad} con problemas` : ""}</div>
      <button class="btn" id="again">Otra búsqueda</button><button class="btn" id="open">Abrir carpeta</button>
      ${k.ok ? '<button class="btn primary" id="to-library">Ver en la biblioteca</button>' : ""}`;
    $("#open").onclick = () => call("open_folder", c.data.folder);
    $("#again").onclick = () => newSearch();
    const toLibrary = $("#to-library");
    if (toLibrary) toLibrary.onclick = () => show("library");
  }
}

function newSearch(view = S.cur ? S.cur.view : "home") {
  stopPreview();
  if (S.cur && S.cur.view === view) S.cur = null;
  S.stack = [];
  S.retry = null;
  $(view === "home" ? "#home-results" : "#fav-results").innerHTML = "";
  setHero(view, false);
  if (view === "home") { $("#link").value = ""; $("#link").focus(); syncClear(); }
}

function paintSummary() {
  const c = S.cur, s = c.summary, slot = $("#summary-slot");
  if (!s || !slot) return;
  const k = counts();
  let html = "";
  if (s.error) html = `<div class="panel with-ic bad"><div class="panel-ic">${ICONS.alert}</div><div class="panel-body"><h3>La descarga se detuvo</h3><p>${esc(s.error)}</p></div></div>`;
  else {
    const kind = s.failed.length || s.blocked || s.cancelled ? "warn" : "good";
    html = `<div class="panel with-ic ${kind}"><div class="panel-ic">${kind === "good" ? ICONS.check : ICONS.alert}</div><div class="panel-body"><h3>${s.cancelled ? "Descarga cancelada" : s.blocked ? "YouTube te está bloqueando" : s.failed.length ? "Listo, con algunos problemas" : "¡Listo!"}</h3>
      <p>${plural(k.ok, "canción descargada", "canciones descargadas")} en <b title="${esc(s.folder)}">${esc(folderLabel(s.folder))}</b>.</p>`;
    if (s.blocked) html += `<p class="muted">Paré para no empeorarlo. Espera un rato (a veces una hora) o cambia de red, y pega el mismo enlace: lo que ya se bajó se salta.</p>`;
    if (s.failed.length) {
      html += `<p>No se pudieron descargar ${s.failed.length}:</p><ul>${s.failed.map(f => `<li><b>${esc(f.artists)} – ${esc(f.title)}</b>: ${esc(f.reason)}</li>`).join("")}</ul>`;
      if (s.advice.length) html += `<p style="margin-top:12px"><b>Qué hacer</b></p><ul>${s.advice.map(a => `<li>${esc(a)}</li>`).join("")}</ul>`;
    }
    const buttons = [];
    if (s.outdated_ytdlp) buttons.push(`<button class="btn primary" id="sum-update">Actualizar yt-dlp</button>`);
    if (s.failed.length) buttons.push(`<button class="btn${s.outdated_ytdlp ? "" : " primary"}" id="sum-retry">${ICONS.retry} Reintentar las fallidas (${s.failed.length})</button>`);
    if (buttons.length) html += `<div class="btn-row">${buttons.join("")}</div>`;
    html += "</div></div>";
  }
  slot.innerHTML = html;
  const up = $("#sum-update", slot);
  if (up) up.onclick = updateYtdlp;
  const again = $("#sum-retry", slot);
  if (again) again.onclick = retryFailed;
}

async function movePendingItem(key, delta) {
  const c = S.cur;
  if (!c || c.phase !== "idle") return;
  const idx = c.data.items.findIndex(i => i.key === key);
  const dst = idx + delta;
  if (idx < 0 || dst < 0 || dst >= c.data.items.length) return;
  const [it] = c.data.items.splice(idx, 1);
  c.data.items.splice(dst, 0, it);
  await call("download_reorder", c.data.items.map(i => i.key), c.data.view);
  renderResults();
}

function openBatchDialog() {
  const dlg = $("#batch-dialog");
  if (!dlg) return;
  dlg.innerHTML = `<div class="dialog-card tools-modal-card">
    <h3>Descargar lista de texto</h3>
    <p class="muted small">Pega varias canciones, una por línea (ej. <code>Feid - Normal</code>). Hasta 100 líneas.</p>
    <textarea id="batch-input" rows="8" style="width:100%" spellcheck="false" placeholder="Feid - Normal&#10;Mora - Tuyo&#10;The Weeknd - Blinding Lights"></textarea>
    <div class="btn-row"><button class="btn" id="batch-cancel" type="button">Cancelar</button><button class="btn primary" id="batch-go" type="button">Buscar todas</button></div>
  </div>`;
  dlg.classList.remove("hidden");
  $("#batch-cancel").onclick = () => dlg.classList.add("hidden");
  dlg.onclick = ev => { if (ev.target === dlg) dlg.classList.add("hidden"); };
  $("#batch-go").onclick = async () => {
    const raw = $("#batch-input").value;
    if (!raw.trim()) return;
    dlg.classList.add("hidden");
    setHero("home", true);
    clearOther("home");
    showLoading("home", "Buscando todas las canciones de la lista…");
    const r = await call("preview_text_batch", raw);
    handlePreview("home", r);
  };
  $("#batch-input").focus();
}

/* ---------- downloading ---------- */
async function startDownload(retry = false) {
  stopPreview();
  S.wifiWait = false;
  S.queuePaused = false;
  const c = S.cur;
  if (!c || !c.selected.size) return false;
  const keys = [...c.selected];
  const r = await call("start_download", keys, c.data.view);
  if (!r.ok) { toast(r.error || "No se pudo empezar.", true); return false; }
  c.phase = "running";
  // a retry keeps what already came out right: the bar counts everything, not only the second round
  const kept = retry ? Object.entries(c.status).filter(([, v]) => v.state === "done") : [];
  c.status = Object.fromEntries(kept);
  kept.forEach(([k]) => c.selected.add(k));
  keys.forEach(k => { c.status[k] = { state: "queued" }; });
  S.running = true;
  c.data.items.forEach(i => paintRow(i.key));
  paintBar();
  S.poll = setInterval(pollEvents, 500);
  return true;
}

async function retryFailed() {
  const c = S.cur;
  if (!c || c.phase !== "finished" || !c.summary || S.running) return;
  const known = new Set(c.data.items.map(i => i.key));
  const keys = c.summary.failed.map(f => f.key).filter(k => known.has(k));
  if (!keys.length) return;
  const before = { summary: c.summary, phase: c.phase, selected: c.selected };
  c.selected = new Set(keys); c.summary = null; c.phase = "idle";
  const slot = $("#summary-slot");
  if (slot) slot.innerHTML = "";
  if (!await startDownload(true)) {   // could not start: everything stays as it was
    Object.assign(c, before);
    paintSummary(); paintBar();
    c.data.items.forEach(i => paintRow(i.key));
  }
}

let polling = false;
async function pollEvents() {
  if (polling) return;
  polling = true;
  try {
    const events = await call("get_events");
    (Array.isArray(events) ? events : []).forEach(onEvent);
  } finally { polling = false; }
}

function onEvent(e) {
  const c = S.cur;
  if (!c) return;
  if (e.kind === "wifi_wait") {
    S.wifiWait = !!e.waiting;
    $("#bar").dataset.phase = "";
    paintBar();
    return;
  }
  if (e.kind === "queue_pause") {
    S.queuePaused = !!e.paused;
    $("#bar").dataset.phase = "";
    paintBar();
    return;
  }
  if (e.kind === "finished") {
    clearInterval(S.poll); S.poll = null;
    S.running = false;
    S.wifiWait = false;
    S.queuePaused = false;
    c.phase = "finished";
    c.summary = e;
    c.data.items.forEach(i => paintRow(i.key));
    paintSummary();
    paintBar();
    $(c.view === "home" ? "#home-scroll" : "#fav-scroll").scrollTop = 0;   // the summary is at the top
    return;
  }
  if (!e.key) return;
  if (e.kind === "stage") c.status[e.key] = { state: e.stage };
  else if (e.kind === "done") c.status[e.key] = { state: "done", existed: e.existed, flashed: (c.status[e.key] || {}).flashed };
  else if (e.kind === "failed") c.status[e.key] = { state: "failed", reason: e.reason };
  paintRow(e.key);
  paintBar();
}

async function updateYtdlp() {
  toast("Buscando una versión nueva de yt-dlp…");
  const r = await call("update_ytdlp");
  toast(r.message || r.error || "Listo.", !r.ok);
  refreshState();
  return r;
}

/* ---------- tutorial ---------- */
// True inside the Android app (gui/web/android.js sets it): the texts and the buttons that only make sense on a computer change
const onAndroid = () => !!(window.pywebview && window.pywebview.platform === "android");

// The phone's WebView will not let a page read the clipboard (the browser's permission question does not exist there): the app
// reads it itself and hands the text over (Platform.clipboardText).
async function readClipboard() {
  const native = window.BurdamixAndroid;
  if (native && typeof native.clipboardText === "function") return String(native.clipboardText() || "");
  return navigator.clipboard.readText();
}

function copyText(text) {
  if (window.BurdamixAndroid && typeof window.BurdamixAndroid.copyText === "function" && window.BurdamixAndroid.copyText(text)) { toast("Copiado."); return; }
  const fallback = () => { const t = document.createElement("textarea"); t.value = text; document.body.append(t); t.select(); document.execCommand("copy"); t.remove(); };
  (navigator.clipboard ? navigator.clipboard.writeText(text).catch(fallback) : Promise.resolve(fallback())).then(() => toast("Copiado."));
}

function formMsg(el, text, kind) { el.textContent = text; el.className = "form-msg " + (kind || ""); }

async function saveCreds(ev) {
  ev.preventDefault();
  const msg = $("#creds-msg"), btn = $("#save-creds");
  btn.disabled = true; formMsg(msg, "Comprobando con Spotify…");
  const r = await call("save_spotify_app", $("#client-id").value, $("#client-secret").value);
  btn.disabled = false;
  if (r.ok) {
    formMsg(msg, "Guardado. No tendrás que repetir esto.", "ok");
    $("#client-secret").value = ""; $("#client-id").value = "";
    await refreshState();
  } else formMsg(msg, r.error || "No se pudo guardar.", "bad");
}

async function doLogin() {
  const msg = $("#login-msg"), btn = $("#do-login");
  const st = await refreshState();
  if (!st.configured) return formMsg(msg, "Primero completa el paso 1.", "bad");
  btn.disabled = true;
  formMsg(msg, "Esperando en tu navegador… elige tu cuenta y pulsa Aceptar (3 minutos).");
  await call("login_spotify");
  const timer = setInterval(async () => {
    const r = await call("get_login_state");
    if (r.state === "waiting") return;
    clearInterval(timer);
    btn.disabled = false;
    if (r.state === "ok") { formMsg(msg, `Listo. Sesión iniciada${r.message ? " como " + r.message : ""}.`, "ok"); refreshState(); }
    else formMsg(msg, r.message || "No se pudo iniciar sesión.", "bad");
  }, 1000);
}

/* ---------- faq ---------- */
const FAQ = [
  ["¿De dónde sale el audio?", "<p>Spotify no deja bajar su música. Burdamix busca en YouTube el audio que coincide con cada canción (comparando la duración con la de Spotify para no elegir una versión equivocada) y lo convierte a MP3 con sus etiquetas y su portada.</p>"],
  ["¿Qué calidad tienen los MP3?", "<p>La mejor que YouTube ofrece: unos 128 kbps. Pedir más no mejora nada, porque YouTube no tiene más; por eso nunca se ven 320 kbps.</p>"],
  ["¿Dónde se guardan las canciones?", "<p>En la carpeta que ves en <b>Configuración</b> (por defecto, <code>Música\\Burdamix</code>). Dentro hay una subcarpeta por álbum o playlist. Puedes cambiarla cuando quieras.</p>"],
  ["¿Por qué me pide iniciar sesión en Spotify?", "<p>Spotify solo entrega el contenido de las playlists a quien inició sesión, y solo las que son <b>tuyas</b> (o colaborativas). Para una canción suelta o un álbum no hace falta. Tu contraseña nunca se pide aquí.</p>"],
  ["Una canción se saltó. ¿Por qué?", "<p>Cada una dice su motivo. Los más comunes:</p><ul><li><b>No hay una versión con la misma duración:</b> prefiero saltarla antes que bajar una equivocada.</li><li><b>Mayores de edad:</b> YouTube exige sesión; puedes usar tu navegador en Configuración.</li><li><b>Aviso de robot:</b> YouTube recibió muchas solicitudes; espera unos minutos y pega el mismo enlace.</li></ul>"],
  ["¿Qué significa «YouTube te está bloqueando»?", "<p>Si YouTube rechaza varias canciones seguidas, paro para no empeorarlo. Espera un rato (a veces una hora) o cambia de red y vuelve a pegar el mismo enlace: lo ya descargado se salta y continúa donde quedó.</p>"],
  ["¿Por qué no se bajan las intros y los interludios?", "<p>Por defecto se omiten las pistas muy cortas (menos de 50 s, o intro/outro de menos de 95 s). Se puede desactivar en Configuración.</p>"],
  ["Dejó de funcionar de repente", "<p>YouTube cambia cada pocas semanas. En <b>Configuración → Actualizar yt-dlp</b> se baja la versión nueva (hace falta internet). Después cierra y abre el programa.</p>"],
  ["¿Para qué sirve «Completar etiquetas»?", "<p>Para canciones que ya tienes pero que en el reproductor salen sin nombre, sin artista o sin portada. Elige los archivos (o una carpeta), Burdamix busca de qué canción se trata y escribe título, artista, álbum, año, género, número de pista y portada. Antes de escribir te enseña qué va a cambiar; <b>no se puede deshacer</b>.</p>"],
  ["¿Es seguro?", onAndroid()
    ? "<p>Todo se hace en tu teléfono. Las claves de tu app de Spotify se guardan en la carpeta privada de la app, que ninguna otra app puede leer. Android puede avisar al instalar fuera de la tienda: es normal en apps gratuitas que no están en Google Play.</p>"
    : "<p>Todo se hace en tu computadora. Las claves de tu app de Spotify se guardan en una carpeta privada de tu usuario. Windows puede avisar de «editor desconocido» porque el programa no está firmado: es normal en programas gratuitos.</p>"],
];

function buildFaq() {
  $("#faq-list").innerHTML = FAQ.map(([q, a]) => `<details><summary>${esc(q)}</summary>${a}</details>`).join("");
}

/* ---------- settings ---------- */
let saveTimer = null;
async function loadSettings() {
  const s = await call("get_settings");
  if (s.error) return;
  applyRuntimeSettings(s);
  renderAccentPicker();
  $("#set-folder-path").textContent = folderLabel(s.effective_downloads_dir); $("#set-folder-path").title = s.effective_downloads_dir;
  $("#set-workers").value = s.workers; $("#set-workers-out").textContent = s.workers;
  if ($("#set-wifi-only")) $("#set-wifi-only").checked = s.wifi_only !== false;
  $("#set-interludes").checked = s.skip_interludes;
  if ($("#set-auto-lyrics")) $("#set-auto-lyrics").checked = !!s.auto_lyrics;
  if ($("#set-normalize")) $("#set-normalize").checked = !!s.normalize_volume;
  if ($("#set-haptics")) $("#set-haptics").checked = s.haptics !== false;
  const sel = $("#set-browser");
  sel.innerHTML = '<option value="">No usar</option>' + s.browsers.map(b => `<option value="${esc(b)}">${esc(b[0].toUpperCase() + b.slice(1))}</option>`).join("");
  sel.value = s.browser;
  $("#set-naming").innerHTML = (s.name_styles || []).map(n => `<option value="${esc(n.id)}">${esc(n.label)}</option>`).join("");
  $("#set-naming").value = s.name_style;
  showNamingExample();
  const st = await refreshState();
  $("#set-ytdlp").textContent = `yt-dlp ${st.ytdlp || "?"}. YouTube cambia cada pocas semanas: si una descarga falla de repente, actualiza esto.`;
  refreshDiagnostics();
  refreshTrash();
  refreshStorageStatus();
  refreshBatteryCard();
  refreshExtraFolders();
  refreshConnectCard();
}

async function refreshExtraFolders() {
  const list = $("#extra-folders-list");
  if (!list) return;
  const r = await call("extra_folders_list");
  const folders = (r && r.folders) || [];
  if (!folders.length) {
    list.innerHTML = '<p class="muted small">Sin carpetas externas. Usa «Agregar carpeta» si tienes música guardada fuera de Burdamix.</p>';
    return;
  }
  list.innerHTML = folders.map(f => `<div class="extra-folder-row"><span title="${esc(f)}">${esc(folderLabel(f))}</span>
    <button class="btn small-btn danger" type="button" data-rm-folder="${esc(f)}">Quitar</button></div>`).join("");
  $$("[data-rm-folder]", list).forEach(btn => btn.onclick = async () => {
    const res = await call("extra_folder_remove", btn.dataset.rmFolder);
    if (res && res.ok) {
      toast("Carpeta quitada de Burdamix (sus archivos siguen en disco).");
      refreshExtraFolders();
      if (typeof Player !== "undefined") Player.refresh();
    }
  });
}

async function refreshConnectCard() {
  const box = $("#connect-trusted-list"), sw = $("#set-lan-connect");
  if (!box) return;
  const st = await call("connect_status");
  if (!st || st.error) return;
  if (sw) sw.checked = st.enabled !== false;
  const trusted = st.trusted || [];
  if (!trusted.length) {
    box.innerHTML = '<p class="muted small">Ningún dispositivo emparejado todavía.</p>';
    return;
  }
  box.innerHTML = trusted.map(t => `<div class="extra-folder-row"><span><b>${esc(t.name)}</b> <small class="muted">${t.online ? "· En línea" : ""}</small></span>
    <button class="btn small-btn" type="button" data-forget-peer="${esc(t.id)}">Olvidar</button></div>`).join("");
  $$("[data-forget-peer]", box).forEach(btn => btn.onclick = async () => {
    await call("connect_forget", btn.dataset.forgetPeer);
    toast("Dispositivo olvidado.");
    refreshConnectCard();
  });
}

window.__burdamixFolderPicked = async path => {
  if (!path) return;
  const r = await call("extra_folder_add", path);
  if (!r || !r.ok) return toast((r && r.error) || "No pude agregar esa carpeta.", true);
  toast(r.already ? "Esa carpeta ya estaba agregada." : "Carpeta añadida. Escaneando biblioteca…");
  refreshExtraFolders();
  if (typeof Player !== "undefined") Player.refresh();
};

function applyRuntimeSettings(s) {
  if (!s || typeof P === "undefined") return;
  const normChanged = P.normalize !== !!s.normalize_volume;
  P.normalize = !!s.normalize_volume;
  P.haptics = s.haptics !== false;
  if (normChanged && typeof syncTrackLoudness === "function") {
    syncTrackLoudness(typeof current === "function" ? current() : null);
  }
}

function refreshBatteryCard() {
  const card = $("#battery-card"), host = window.BurdamixAndroid;
  if (!card || !host || typeof host.isBatteryOptimized !== "function") return;
  try {
    const opt = host.isBatteryOptimized();
    $("#battery-summary").textContent = opt
      ? "El teléfono puede congelar Burdamix en segundo plano durante descargas largas. Pulsa para permitir ejecución sin restricciones."
      : "Burdamix ya tiene permiso para ejecutarse sin restricciones de batería en segundo plano.";
    $("#set-battery-btn").textContent = opt ? "Sin restricciones" : "Revisar ajuste";
  } catch (e) { /* safe */ }
}

function renderDiagnostics(rep) {
  if (!rep || !rep.ok) {
    $("#diag-badge").textContent = "Error";
    $("#diag-badge").className = "badge bad";
    $("#diag-summary").textContent = (rep && rep.error) || "No pude inspeccionar el motor de descargas.";
    return;
  }
  const badgeMap = { ok: ["En buen estado", "ok"], warning: ["Con avisos", "warn"], critical: ["Requiere reparación", "bad"] };
  const [label, cls] = badgeMap[rep.overall] || ["Comprobado", ""];
  $("#diag-badge").textContent = label;
  $("#diag-badge").className = "badge " + cls;
  $("#diag-summary").textContent = rep.summary || "";

  const yt = rep.ytdlp || {}, ejs = rep.ejs || {}, ff = rep.ffmpeg || {}, st = rep.storage || {}, ca = rep.cache || {}, q = rep.queue || {};
  const runtimes = (rep.js_runtimes || []).map(r => r.name + (r.version ? " " + r.version : "")).join(", ") || "ninguno";
  const rows = [
    ["Plataforma", esc(rep.platform || "desconocida")],
    ["yt-dlp", `${yt.installed ? yt.version : "no instalado"}`],
    ["yt-dlp-ejs", `${ejs.installed ? ejs.version : "no instalado"}`],
    ["Runtimes JS", runtimes],
    ["FFmpeg", ff.ok ? (ff.version || "disponible") : `Error: ${ff.error || "no disponible"}`],
    ["Espacio libre", st.free_mb !== null && st.free_mb !== undefined ? `${st.free_mb} MB` : "desconocido"],
    ["Caché yt-dlp / Temp", `${ca.ytdlp_cache_kb ?? 0} KB / ${ca.temp_kb ?? 0} KB`],
    ["Cola / Circuit breaker", `pendientes: ${q.pending ?? 0} · fallidas: ${q.failed ?? 0} · ${q.circuit_open ? "en pausa por límite (" + (q.circuit_retry_in || 0) + " s)" : "activo"}`],
  ];
  const issuesHtml = (rep.issues || []).length
    ? `<ul class="diag-issues">${rep.issues.map(i => `<li class="${esc(i.severity)}">${esc(i.message)}</li>`).join("")}</ul>`
    : '<p class="muted small" style="margin-top:8px">Sin incidencias detectadas.</p>';
  $("#diag-tech").innerHTML = `<dl class="diag-grid">${rows.map(([k, v]) => `<div><dt>${esc(k)}</dt><dd>${esc(String(v))}</dd></div>`).join("")}</dl>${issuesHtml}`;
}

async function refreshDiagnostics() {
  const rep = await call("diagnostics_report");
  renderDiagnostics(rep);
}

async function runDiagnostics() {
  const btn = $("#diag-run");
  if (btn) btn.disabled = true;
  toast("Analizando motor de descargas…");
  const rep = await call("diagnostics_report");
  if (btn) btn.disabled = false;
  renderDiagnostics(rep);
}

async function repairDownloads() {
  const btn = $("#diag-repair");
  if (btn) btn.disabled = true;
  const r = await call("diagnostics_repair");
  if (btn) btn.disabled = false;
  if (r && r.report) renderDiagnostics(r.report);
  toast((r && r.message) || (r && r.error) || "Motor reparado.", !(r && r.ok));
}

async function clearDownloadCache() {
  const btn = $("#diag-clear-cache");
  if (btn) btn.disabled = true;
  const r = await call("diagnostics_clear_cache", "all_caches");
  if (btn) btn.disabled = false;
  toast(r && r.ok ? `Caché limpiada (${r.freed_kb || 0} KB). Tus canciones y listas no se han tocado.` : (r.error || "No pude limpiar la caché."), !(r && r.ok));
  refreshDiagnostics();
}

async function checkDownloadUpdates() {
  const btn = $("#diag-check-updates");
  if (btn) btn.disabled = true;
  const r = await call("diagnostics_check_updates");
  if (btn) btn.disabled = false;
  if (!r || !r.ok) return toast((r && r.error) || "No pude comprobar actualizaciones.", true);
  toast(r.advice || "Comprobación completada.");
  if (r.ytdlp) {
    $("#diag-details").open = true;
    const info = `<p class="muted small" style="margin-top:8px">PyPI → yt-dlp: actual ${esc(r.ytdlp.current)} · última ${esc(r.ytdlp.latest)} · yt-dlp-ejs: actual ${esc(r.ejs.current)} · última ${esc(r.ejs.latest)}</p>`;
    const prev = $("#diag-tech").innerHTML;
    if (!prev.includes("PyPI →")) $("#diag-tech").innerHTML = prev + info;
  }
}

async function refreshTrash() {
  const card = $("#trash-card");
  if (!card) return;
  const r = await call("trash_list");
  if (!r || (!r.supported && !(r.items && r.items.length))) {
    card.classList.add("hidden");
    return;
  }
  const items = r.items || [];
  card.classList.toggle("hidden", !onAndroid() && !items.length);
  $("#trash-count").textContent = plural(items.length, "elemento", "elementos");
  $("#trash-restore").disabled = !items.length;
  $("#trash-empty").disabled = !items.length;
}

async function restoreTrash() {
  const r = await call("trash_restore", null);
  toast(r && r.restored ? `${plural(r.restored, "canción restaurada", "canciones restauradas")}.` : (r.error || "Nada que restaurar."), !(r && r.ok));
  refreshTrash();
  if (typeof Player !== "undefined") Player.refresh();
}

async function emptyTrash() {
  const ok = await confirmDialog({
    title: "¿Vaciar la Papelera de Burdamix?",
    text: "Los archivos eliminados de la papelera se borrarán de forma permanente.",
    ok: "Vaciar papelera",
    danger: true,
  });
  if (!ok) return;
  const r = await call("trash_empty");
  toast(r && r.ok ? `Papelera vaciada (${r.removed || 0}).` : "No pude vaciar la papelera.", !(r && r.ok));
  refreshTrash();
}

function refreshStorageStatus() {
  const card = $("#storage-card"), host = window.BurdamixAndroid;
  if (!card || !host || typeof host.storageStatus !== "function") {
    if (card) card.classList.add("hidden");
    return;
  }
  try {
    const st = JSON.parse(host.storageStatus() || "{}");
    const n = st.legacyCount || 0;
    card.classList.toggle("hidden", n <= 0);
    if (n > 0) {
      $("#storage-badge").textContent = `${n} por migrar`;
      $("#storage-summary").textContent = `Tienes ${plural(n, "canción", "canciones")} en la carpeta privada anterior. Mígralas a Música/Burdamix para que sobrevivan si desinstalas la app.`;
    }
  } catch (e) {
    card.classList.add("hidden");
  }
}

function migrateStorage() {
  const host = window.BurdamixAndroid;
  if (!host || typeof host.storageMigrate !== "function") return;
  toast("Migrando canciones a Música/Burdamix…");
  try {
    const res = JSON.parse(host.storageMigrate() || "{}");
    toast(`Migración: ${res.migrated || 0} movidas, ${res.skipped || 0} ya estaban, ${res.failed || 0} errores.`, (res.failed || 0) > 0);
    refreshStorageStatus();
    if (typeof Player !== "undefined") Player.refresh();
  } catch (e) {
    toast("No pude migrar las canciones.", true);
  }
}

const NAMING_EXAMPLES = { artist_title: "The Weeknd - Blinding Lights.mp3", title_artist: "Blinding Lights - The Weeknd.mp3", title: "Blinding Lights.mp3" };
function showNamingExample() {
  $("#set-naming-example").textContent = "Ejemplo: " + (NAMING_EXAMPLES[$("#set-naming").value] || "");
}

function saveSettingsSoon() {
  clearTimeout(saveTimer);
  const payload = {
    workers: +$("#set-workers").value,
    skip_interludes: $("#set-interludes").checked,
    wifi_only: $("#set-wifi-only") ? $("#set-wifi-only").checked : true,
    browser: $("#set-browser").value,
    name_style: $("#set-naming").value,
    auto_lyrics: $("#set-auto-lyrics") ? $("#set-auto-lyrics").checked : false,
    normalize_volume: $("#set-normalize") ? $("#set-normalize").checked : false,
    haptics: $("#set-haptics") ? $("#set-haptics").checked : true,
  };
  applyRuntimeSettings(payload);
  saveTimer = setTimeout(async () => {
    const r = await call("save_settings", payload);
    if (r.ok === false) toast(r.error, true);
  }, 300);
}

let lastDupGroups = [];

function openDuplicatesModal() {
  const dlg = $("#tools-dialog");
  if (!dlg) return;
  dlg.innerHTML = `<div class="dialog-card tools-modal-card">
    <div class="diag-head"><h3>Detector de canciones duplicadas</h3><span class="badge" id="dup-badge">Sin analizar</span></div>
    <p class="muted" id="dup-summary">Encuentra copias repetidas de la misma canción y envía las sobrantes a la papelera conservando Me gusta y playlists.</p>
    <div class="btn-row diag-actions">
      <button class="btn primary" id="dup-scan" type="button">Buscar duplicados</button>
      <button class="btn danger hidden" id="dup-clean" type="button">Enviar copias a papelera</button>
      <button class="btn" id="tools-close" type="button">Cerrar</button>
    </div>
    <div id="dup-list" class="dup-list"></div>
  </div>`;
  dlg.classList.remove("hidden");
  $("#tools-close").onclick = () => dlg.classList.add("hidden");
  dlg.onclick = ev => { if (ev.target === dlg) dlg.classList.add("hidden"); };
  $("#dup-scan").onclick = scanDuplicates;
  $("#dup-clean").onclick = cleanDuplicates;
  scanDuplicates();
}

let lastCorruptItems = [];

function openCorruptModal() {
  const dlg = $("#tools-dialog");
  if (!dlg) return;
  dlg.innerHTML = `<div class="dialog-card tools-modal-card">
    <div class="diag-head"><h3>Detector de archivos dañados</h3><span class="badge" id="corrupt-badge">Listo</span></div>
    <p class="muted">Detecta MP3 vacíos, cortados o con cabeceras dañadas. Puedes mandarlos a la papelera o re-descargarlos en su misma carpeta.</p>
    <label class="check"><input id="corrupt-deep" type="checkbox"> Verificación profunda con FFmpeg (más lenta, detecta cortes a mitad de pista)</label>
    <div class="btn-row diag-actions">
      <button class="btn primary" id="corrupt-scan" type="button">Analizar biblioteca</button>
      <button class="btn danger hidden" id="corrupt-trash-all" type="button">Enviar todos a papelera</button>
      <button class="btn" id="tools-close" type="button">Cerrar</button>
    </div>
    <div id="corrupt-list" class="dup-list"></div>
  </div>`;
  dlg.classList.remove("hidden");
  $("#tools-close").onclick = () => dlg.classList.add("hidden");
  dlg.onclick = ev => { if (ev.target === dlg) dlg.classList.add("hidden"); };
  $("#corrupt-scan").onclick = scanCorruptFiles;
  $("#corrupt-trash-all").onclick = trashAllCorrupt;
  scanCorruptFiles();
}

async function scanCorruptFiles() {
  const btn = $("#corrupt-scan"), box = $("#corrupt-list"), badge = $("#corrupt-badge"), trashAll = $("#corrupt-trash-all");
  if (!btn || !box) return;
  btn.disabled = true;
  badge.textContent = "Analizando…"; badge.className = "badge";
  try {
    const deep = !!($("#corrupt-deep") && $("#corrupt-deep").checked);
    const r = await call("library_scan_corrupt", deep);
    if (!r || !r.ok) { badge.textContent = "Error"; return toast("No pude analizar los archivos.", true); }
    lastCorruptItems = r.items || [];
    badge.textContent = lastCorruptItems.length ? plural(lastCorruptItems.length, "dañado", "dañados") : plural(r.scanned || 0, "sano", "sanos");
    badge.className = "badge " + (lastCorruptItems.length ? "warn" : "ok");
    trashAll.classList.toggle("hidden", !lastCorruptItems.length);
    if (!lastCorruptItems.length) {
      const n = r.scanned || 0;
      box.innerHTML = `<p class="muted small">${n === 1 ? "Se revisó 1 archivo y no se encontraron errores." : `Se revisaron ${n} archivos y no se encontraron errores.`}</p>`;
      return;
    }
    box.innerHTML = lastCorruptItems.slice(0, 40).map(it => `<div class="dup-group" data-cid="${esc(it.id)}">
      <b>${esc(it.artist ? `${it.artist} — ${it.title}` : it.title)}</b>
      <div class="dup-item"><span>${esc(it.reason)}</span><span>${it.size_kb} KB</span></div>
      <div class="btn-row" style="margin-top:6px"><button class="btn small-btn primary" type="button" data-redl="${esc(it.id)}">Re-descargar</button>
      <button class="btn small-btn danger" type="button" data-ctrash="${esc(it.id)}">Papelera</button></div></div>`).join("");
    box.onclick = async ev => {
      const redl = ev.target.closest("[data-redl]"), tr = ev.target.closest("[data-ctrash]");
      if (redl) {
        redl.disabled = true;
        toast("Re-descargando canción…");
        const out = await call("library_redownload_corrupt", redl.dataset.redl);
        if (out && out.ok) { toast(`Re-descargada «${out.title}».`); if (typeof Player !== "undefined") Player.refresh(); scanCorruptFiles(); }
        else { toast((out && out.error) || "No pude re-descargarla.", true); redl.disabled = false; }
      } else if (tr) {
        const out = await call("library_trash_corrupt", [tr.dataset.ctrash]);
        if (out && out.ok) { toast("Movido a la papelera."); refreshTrash(); if (typeof Player !== "undefined") Player.refresh(); scanCorruptFiles(); }
      }
    };
  } finally {
    btn.disabled = false;
  }
}

async function trashAllCorrupt() {
  if (!lastCorruptItems.length) return;
  const ok = await confirmDialog({
    title: `¿Enviar ${lastCorruptItems.length} archivos dañados a la papelera?`,
    text: "Podrás restaurarlos o vaciarlos desde Configuración → Herramientas y mantenimiento → Papelera.",
    ok: "Enviar a papelera",
    danger: true,
  });
  if (!ok) return;
  const r = await call("library_trash_corrupt", lastCorruptItems.map(i => i.id));
  toast(r && r.ok ? `Enviados ${r.removed || 0} archivos a la papelera.` : "No pude moverlos.", !(r && r.ok));
  refreshTrash();
  if (typeof Player !== "undefined") Player.refresh();
  scanCorruptFiles();
}

let syncCodeCurrent = "", syncPollTimer = 0;

async function startLanSyncServer() {
  const btn = $("#sync-host-btn");
  if (btn) btn.disabled = true;
  try {
    const r = await call("lan_sync_start");
    if (!r || !r.ok) return toast((r && r.error) || "No pude abrir el servidor Wi‑Fi.", true);
    syncCodeCurrent = r.code || "";
    $("#sync-qr-img").src = r.qr_uri || "";
    $("#sync-qr-box").classList.remove("hidden");
    $("#sync-qr-hint").textContent = `Red local ${r.ip}:${r.port}. Escanea el QR desde el otro dispositivo en el mismo Wi‑Fi.`;
    $("#sync-badge").textContent = "Esperando QR";
    $("#sync-badge").className = "badge ok";
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function stopLanSyncServer() {
  await call("lan_sync_stop");
  syncCodeCurrent = "";
  $("#sync-qr-box").classList.add("hidden");
  $("#sync-badge").textContent = "Listo";
  $("#sync-badge").className = "badge";
}

function scanLanSyncQr() {
  if (typeof openQrScanner === "function" && typeof canScanQr === "function" && canScanQr()) {
    openQrScanner(code => {
      $("#sync-code-input").value = code;
      runLanSync(code);
    });
    return;
  }
  toast("Pega el código burdamix-sync:// generado en el otro dispositivo y pulsa «Sincronizar».");
  $("#sync-code-input").focus();
}

async function runLanSync(rawCode) {
  const code = (rawCode || $("#sync-code-input").value || "").trim();
  const mode = $("#sync-mode") ? $("#sync-mode").value : "full";
  const r = await call("lan_sync_run", code, mode);
  if (!r || !r.ok) return toast((r && r.error) || "No pude iniciar la sincronización.", true);
  $("#sync-badge").textContent = "Sincronizando…";
  $("#sync-badge").className = "badge warn";
  clearInterval(syncPollTimer);
  syncPollTimer = setInterval(async () => {
    const st = await call("lan_sync_status");
    if (!st) return;
    if (st.running) {
      $("#sync-summary").textContent = `Sincronizando (${st.stage || "…"}) · ${st.done || 0}/${st.total || 0}`;
      return;
    }
    clearInterval(syncPollTimer); syncPollTimer = 0;
    if (st.error) {
      $("#sync-badge").textContent = "Error"; $("#sync-badge").className = "badge bad";
      $("#sync-summary").textContent = st.error;
      return toast(st.error, true);
    }
    const res = st.result || {};
    $("#sync-badge").textContent = "Completada"; $("#sync-badge").className = "badge ok";
    $("#sync-summary").textContent = `Listo: +${res.downloaded || 0} recibidas, +${res.uploaded || 0} enviadas, perfil fusionado.`;
    toast("Sincronización Wi‑Fi completada.");
    loadSettings();
    if (typeof Player !== "undefined") Player.refresh();
  }, 600);
}

let latestUpdateTag = "", latestUpdateUrl = "";

async function checkAppUpdates(force = false) {
  const r = await call("app_check_update", !!force);
  if (!r || !r.enabled) {
    if ($("#update-card")) $("#update-card").classList.add("hidden");
    return;
  }
  if (r.has_update && r.url) {
    latestUpdateTag = r.latest_tag || "";
    latestUpdateUrl = r.url;
    if ($("#update-badge")) { $("#update-badge").textContent = r.latest_tag; $("#update-badge").className = "badge warn"; }
    if ($("#update-summary")) $("#update-summary").textContent = `Disponible: ${r.title || r.latest_tag} (actual: ${r.current}).`;
    if ($("#app-open-release")) $("#app-open-release").classList.remove("hidden");
    if (!r.dismissed && $("#update-banner")) {
      $("#update-banner-text").textContent = `Nueva versión disponible: ${r.latest_tag}`;
      $("#update-banner").classList.remove("hidden");
    }
  } else if (force) {
    if ($("#update-badge")) { $("#update-badge").textContent = "Al día"; $("#update-badge").className = "badge ok"; }
    if ($("#update-summary")) $("#update-summary").textContent = `Ya tienes la última versión (${r.current || ""}).`;
    toast("Burdamix ya está actualizado.");
  }
}

async function exportProfile() {
  const btn = $("#profile-export");
  if (btn) btn.disabled = true;
  try {
    if (onAndroid() && window.BurdamixAndroid && typeof window.BurdamixAndroid.shareFile === "function") {
      const r = await call("profile_export_file");
      if (r && r.ok && r.path) {
        if (!window.BurdamixAndroid.shareFile(r.path, "application/json", "Copia de seguridad Burdamix")) {
          toast("No pude abrir la hoja para compartir el archivo.", true);
        }
        return;
      }
    }
    const r = await call("profile_export_file");
    if (r && r.cancelled) return;
    if (r && r.ok && r.path) return toast("Perfil exportado.");
    const raw = await call("profile_export");
    if (!raw || !raw.ok) return toast("No pude exportar el perfil.", true);
    const blob = new Blob([raw.json], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = raw.filename || "burdamix-perfil.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
    toast("Perfil descargado.");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function applyProfileImport(raw) {
  const r = await call("profile_import", raw);
  if (!r || !r.ok) return toast((r && r.error) || "No pude importar esa copia.", true);
  toast(`Perfil fusionado: +${r.likes_added || 0} Me gusta, ${r.playlists_merged || 0} playlists, +${r.stats_added || 0} escuchas, +${r.lyrics_added || 0} letras.`);
  loadSettings();
  if (typeof Player !== "undefined") Player.refresh();
}

async function importProfileAction() {
  if (!onAndroid() && !location.search.includes("demo")) {
    const r = await call("profile_import_file");
    if (r && r.cancelled) return;
    if (r && r.ok) {
      toast(`Perfil fusionado: +${r.likes_added || 0} Me gusta, ${r.playlists_merged || 0} playlists, +${r.stats_added || 0} escuchas.`);
      loadSettings();
      if (typeof Player !== "undefined") Player.refresh();
      return;
    }
    if (r && r.error && r.error !== "Usa el selector de archivo de la interfaz.") {
      toast(r.error, true);
      return;
    }
  }
  $("#profile-file").click();
}

async function scanDuplicates() {
  const btn = $("#dup-scan"), cleanBtn = $("#dup-clean"), box = $("#dup-list");
  if (btn) btn.disabled = true;
  try {
    const r = await call("library_duplicates");
    if (!r || !r.ok) return toast("No pude analizar la biblioteca.", true);
    lastDupGroups = r.groups || [];
    $("#dup-badge").textContent = r.total_extra ? `${r.total_extra} repetidas (${r.reclaim_mb} MB)` : "Sin duplicados";
    $("#dup-badge").className = "badge " + (r.total_extra ? "warn" : "ok");
    if (!lastDupGroups.length) {
      box.innerHTML = "";
      cleanBtn.classList.add("hidden");
      toast("No se encontraron canciones duplicadas.");
      return;
    }
    cleanBtn.classList.remove("hidden");
    box.innerHTML = lastDupGroups.slice(0, 30).map(g => `<div class="dup-group"><b>${esc(g.label)}</b>${g.items.map(it =>
      `<div class="dup-item${it.keep ? " keep" : ""}"><span>${it.keep ? "Conservar" : "A papelera"} · ${esc(it.kind)}${it.group ? ` (${esc(it.group)})` : ""}</span><span>${it.size_kb} KB</span></div>`).join("")}</div>`).join("")
      + (lastDupGroups.length > 30 ? `<p class="muted small">… y ${lastDupGroups.length - 30} grupos más.</p>` : "");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function cleanDuplicates() {
  if (!lastDupGroups.length) return;
  const pairs = lastDupGroups.map(g => {
    const keep = (g.items.find(i => i.keep) || g.items[0]).id;
    const remove = g.items.filter(i => i.id !== keep).map(i => i.id);
    return { keep, remove };
  }).filter(p => p.remove.length);
  const ok = await confirmDialog({
    title: "¿Limpiar copias duplicadas?",
    text: "Se conservará la mejor copia de cada canción (sus Me gusta y playlists se mantienen) y el resto irá a la papelera.",
    ok: "Enviar a papelera",
    danger: true,
  });
  if (!ok) return;
  const r = await call("library_resolve_duplicates", pairs);
  toast(r && r.ok ? `Enviadas ${r.removed || 0} copias a la papelera (${r.reclaimed_mb || 0} MB).` : "No pude limpiar los duplicados.", !(r && r.ok));
  lastDupGroups = [];
  $("#dup-list").innerHTML = "";
  $("#dup-clean").classList.add("hidden");
  $("#dup-badge").textContent = "Limpia";
  $("#dup-badge").className = "badge ok";
  refreshTrash();
  if (typeof Player !== "undefined") Player.refresh();
}

/* ---------- demo mode (browser only) ---------- */
function demoApi() {
  const art = (a, b) => "data:image/svg+xml," + encodeURIComponent(`<svg xmlns='http://www.w3.org/2000/svg' width='96' height='96'><defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'><stop offset='0' stop-color='${a}'/><stop offset='1' stop-color='${b}'/></linearGradient></defs><rect width='96' height='96' fill='url(#g)'/></svg>`);
  const names = ["Blinding Lights", "Save Your Tears", "Starboy", "Heartless", "Die For You", "Take My Breath", "In Your Eyes", "Out of Time"];
  let queue = [], cfg = { configured: true, logged_in: true }, settings = { downloads_dir: "", workers: 5, skip_interludes: true, browser: "", name_style: "artist_title", auto_lyrics: false, normalize_volume: false, haptics: true };
  const items = names.map((t, i) => ({ key: "k" + i, title: t, artists: "The Weeknd", album: "After Hours", seconds: 190 + i * 7,
    cover: art(["#3a1c71", "#134e5e", "#7b2d26", "#1f4037"][i % 4], ["#d76d77", "#71b280", "#f0a500", "#99f2c8"][i % 4]), saved: "", already: i === 3 }));
  const push = (kind, data) => queue.push({ kind, t: Date.now(), ...data });
  return {
    get_state: async () => ({ version: "0.2.0-pre", ytdlp: "2026.10.21", frozen: false, configured: cfg.configured, logged_in: cfg.logged_in,
      redirect_uri: "http://127.0.0.1:5000/callback", dashboard_url: "", busy: false, downloads_dir: "C:\\Users\\Tú\\Music\\Burdamix" }),
    get_settings: async () => ({ ...settings, effective_downloads_dir: "C:\\Users\\Tú\\Music\\Burdamix", browsers: ["firefox", "chrome", "edge"],
      name_styles: [{ id: "artist_title", label: "Artista - Título" }, { id: "title_artist", label: "Título - Artista" }, { id: "title", label: "Solo el título" }] }),
    save_settings: async s => { settings = { ...settings, ...s }; return { ok: true }; },
    preview: async url => { await new Promise(r => setTimeout(r, 900));
      if (!/https?:\/\/|spotify[:.]/i.test(url)) { const hits = items.slice(0, 3).map((it, i) => ({ ...it, key: "t" + i, title: i ? it.title : "badtrip :(", artists: i ? "Mora, Eladio Carrión" : "Mora", album: "MICRODOSIS", seconds: 192 - i * 14 }));
        return { kind: "search", title: url, cover: hits[0].cover, items: hits, total: 3, folder: "C:\\Users\\Tú\\Music\\Burdamix\\tracks\\", interludes: [], repeated: 0, limited: false, preselect: ["t0"], view: "v1",
          cards: [{ key: "artist:demo:1", type: "artist", title: "Mora" }, { key: "album:demo:1", type: "album", title: "MICRODOSIS", artist: "Mora", year: "2022", tracks: 15, kind: "album" }] }; }
      return /spotify/.test(url) ? { kind: "album", title: "After Hours", cover: art("#7b2d26", "#f0a500"), items, total: 8, folder: "C:\\Users\\Tú\\Music\\Burdamix\\albums\\After Hours\\", interludes: ["Intro"], repeated: 0, limited: false } : { error: "Eso no parece un enlace de Spotify de una canción, playlist o álbum." }; },
    preview_liked: async n => { await new Promise(r => setTimeout(r, 900)); return { kind: "liked", title: "Liked Songs", cover: null, items, total: 1036, folder: "C:\\Users\\Tú\\Music\\Burdamix\\liked\\Liked Songs\\", interludes: [], repeated: 0, limited: true }; },
    open_card: async key => { await new Promise(r => setTimeout(r, 700));
      const folder = "C:\\Users\\Tú\\Music\\Burdamix\\";
      if (key.startsWith("album")) {
        const tracks = ["badtrip :(", "2010", "MEMORIAS", "ROBERT DE NIRO", "PECADO", "DROGA", "AURORA", "ESCALOFRÍOS"].map((t, i) => ({ key: "a" + i, title: t, artists: "Mora", album: "MICRODOSIS", seconds: 190 + i * 9, cover: art("#7b2d26", "#f0a500"), saved: "", already: i === 1, number: i + 1 }));
        return { kind: "album", title: "MICRODOSIS", subtitle: "Mora · 2022", cover: art("#7b2d26", "#f0a500"), items: tracks, total: 15, folder: folder + "albums\\Mora - MICRODOSIS\\", interludes: ["Intro"], repeated: 0, limited: false, view: "v2", back: true }; }
      const kinds = ["album", "album", "ep", "album", "single", "single", "single", "album"];
      const albums = kinds.map((k, i) => ({ key: "album:demo:" + (10 + i), type: "album", title: ["Cabernet", "LO MISMO DE SIEMPRE", "ESTRELLA", "PARAÍSO", "MICRODOSIS", "Volando (Remix)", "MEMORIAS", "Primer Día de Clases"][i], artist: "Mora", year: String(2026 - i), tracks: 0, kind: k }));
      const popular = ["Una Vez", "Tuyo", "512", "HIBIKI", "LA INOCENTE", "MEMORIAS", "DROGA", "AURORA"].map((t, i) => ({ key: "p" + i, title: t, artists: "Mora", album: "Varios", seconds: 180 + i * 8, cover: null, saved: "", already: false }));
      return { kind: "artist", title: "Mora", cover: null, items: popular, total: 8, folder: folder + "tracks\\", interludes: [], repeated: 0, limited: false, view: "v3", back: true, preselect: [], albums }; },
    item_cover: async (view, key) => { await new Promise(r => setTimeout(r, 250 + Math.random() * 500)); const n = [...key].reduce((a, c) => a + c.charCodeAt(0), 0);
      return art(["#3a1c71", "#134e5e", "#7b2d26", "#1f4037"][n % 4], ["#d76d77", "#71b280", "#f0a500", "#99f2c8"][n % 4]); },
    start_download: async keys => {
      keys.forEach((k, i) => {
        const at = ms => 700 + i * 900 + ms;
        setTimeout(() => push("stage", { key: k, stage: "searching" }), at(0));
        setTimeout(() => push("stage", { key: k, stage: "downloading" }), at(500));
        setTimeout(() => push("stage", { key: k, stage: "converting" }), at(1300));
        setTimeout(() => push(i === 2 ? "failed" : "done", i === 2 ? { key: k, reason: "YouTube pidió comprobar que no eres un robot (demasiadas solicitudes seguidas)." } : { key: k, existed: false }), at(1800));
      });
      setTimeout(() => push("finished", { folder: "C:\\Users\\Tú\\Music\\Burdamix\\albums\\After Hours\\", blocked: false, cancelled: false, outdated_ytdlp: false, error: null,
        failed: keys[2] ? [{ key: keys[2], title: names[2], artists: "The Weeknd", reason: "YouTube pidió comprobar que no eres un robot (demasiadas solicitudes seguidas).", category: "robot" }] : [],
        advice: keys[2] ? ["Las del aviso de robot: YouTube recibió muchas solicitudes. Espera unos minutos y ejecuta de nuevo el mismo enlace: solo bajará las que faltan."] : [] }), 1200 + keys.length * 900 + 1800);
      return { ok: true, count: keys.length };
    },
    get_events: async () => { const e = queue; queue = []; return e; },
    cancel_download: async () => true, open_folder: async () => true, choose_folder: async () => null, open_external: async () => true,
    save_spotify_app: async (id, sec) => (id && sec ? (cfg.configured = true, { ok: true }) : { ok: false, error: "Los dos datos son obligatorios." }),
    login_spotify: async () => { setTimeout(() => { cfg.logged_in = true; }, 1500); return { ok: true }; },
    get_login_state: async () => (cfg.logged_in ? { state: "ok", message: "Demo" } : { state: "waiting", message: "" }),
    update_ytdlp: async () => ({ ok: true, message: "Ya tienes la versión más nueva de yt-dlp." }),
    diagnostics_report: async () => ({
      ok: true, overall: "ok", summary: "El motor de descargas está en buen estado y listo para usar.",
      platform: "demo", busy: false,
      ytdlp: { installed: true, version: "2026.11.23" },
      ejs: { installed: true, version: "0.8.0" },
      js_runtimes: [{ name: "node", path: "node" }],
      ffmpeg: { ok: true, version: "ffmpeg 9.0" },
      storage: { downloads_dir: "C:\\Users\\Tú\\Music\\Burdamix", downloads_writable: true, free_mb: 12480 },
      cache: { ytdlp_cache_kb: 128.4, temp_kb: 0 },
      queue: { pending: 0, active: 0, done: 12, failed: 0, circuit_open: false },
      issues: [],
    }),
    diagnostics_clear_cache: async scope => ({ ok: true, scope, freed_kb: 128.4 }),
    diagnostics_repair: async () => ({
      ok: true,
      message: "Motor de descargas reparado. Tus canciones, playlists y cola pendiente siguen intactas.",
      report: {
        ok: true, overall: "ok", summary: "El motor de descargas está en buen estado y listo para usar.",
        platform: "demo", busy: false,
        ytdlp: { installed: true, version: "2026.11.23" }, ejs: { installed: true, version: "0.8.0" },
        js_runtimes: [{ name: "node", path: "node" }], ffmpeg: { ok: true, version: "ffmpeg 9.0" },
        storage: { downloads_dir: "C:\\Users\\Tú\\Music\\Burdamix", downloads_writable: true, free_mb: 12480 },
        cache: { ytdlp_cache_kb: 0, temp_kb: 0 },
        queue: { pending: 0, active: 0, done: 12, failed: 0, circuit_open: false },
        issues: [],
      },
    }),
    diagnostics_check_updates: async () => ({
      ok: true, platform: "demo",
      ytdlp: { current: "2026.11.23", latest: "2026.11.23", update_available: false },
      ejs: { current: "0.8.0", latest: "0.8.0", update_available: false },
      advice: "Todos los componentes verificables están al día.",
    }),
    trash_list: async () => ({ supported: false, items: [] }),
    trash_restore: async () => ({ ok: true, restored: 0, failed: 0 }),
    trash_empty: async () => ({ ok: true, removed: 0 }),
    tags_pause: async () => ({ ok: true, paused: true }),
    tags_resume: async () => ({ ok: true, paused: false }),
    tags_status: async () => ({ busy: false, paused: false }),
    tags_pending: async () => null,
    download_allow_mobile_once: async () => ({ ok: true }),
    playlist_check_updates: async () => ({ ok: true, new_count: 0, items: [] }),
    library_smart_mix: async id => ({ ok: true, seed: id, ids: [id] }),
    library_scan_corrupt: async () => ({ ok: true, scanned: 58, deep: false, items: [] }),
    library_trash_corrupt: async () => ({ ok: true, removed: 0, failed: 0 }),
    library_redownload_corrupt: async () => ({ ok: false, error: "Demo" }),
    stats_wrapped_preview: async p => ({ ok: true, data_uri: art(p === "year" ? "#1f4037" : "#3a1c71", "#b5ef4a") }),
    stats_wrapped_card: async () => ({ ok: true, cancelled: true }),
    lan_sync_start: async () => ({ ok: true, ip: "192.168.1.50", port: 51234, code: "burdamix-sync://1?url=http://192.168.1.50:51234&token=demo", qr_uri: art("#111", "#b5ef4a") }),
    lan_sync_stop: async () => ({ ok: true }),
    lan_sync_run: async () => ({ ok: true }),
    lan_sync_status: async () => ({ running: false, stage: "done", result: { downloaded: 0, uploaded: 0 } }),
    app_check_update: async () => ({ ok: true, enabled: true, has_update: false, current: "0.7.0-demo" }),
    app_dismiss_update: async () => ({ ok: true }),
    playlist_set_cover: async () => ({ ok: true, cover_url: art("#1f4037", "#b5ef4a") }),
    playlist_clear_cover: async () => ({ ok: true }),
    playlist_import_m3u: async (_t, name) => ({ ok: true, name: name || "Demo M3U8", total: 3, ids: ["demo0", "demo1"], missing: [["Feid", "Luna"]] }),
    extra_folders_list: async () => ({ ok: true, folders: [] }),
    extra_folder_add: async p => ({ ok: true, folders: p ? [p] : [] }),
    extra_folder_remove: async () => ({ ok: true, folders: [] }),
    preview_text_batch: async () => ({ kind: "batch", title: "Lista de texto (2)", cover: null, items: [{ key: "b1", title: "Normal", artists: "Feid", album: "Feliz", seconds: 170, cover: "", saved: "", already: false, preview_url: "" }], total: 1, folder: "C:\\Música\\tracks", interludes: [], repeated: 0, limited: false, preselect: ["b1"], view: "vdemo", cards: [] }),
    download_reorder: async () => ({ ok: true }),
    download_retry_failed_batch: async () => ({ ok: false, error: "Sin fallidas" }),
    download_pause: async () => ({ ok: true, paused: true }),
    download_resume: async () => ({ ok: true, paused: false }),
    tags_incomplete_library: async () => [],
    connect_status: async () => ({ ok: true, enabled: true, active: true, device_id: "demo", device_name: "Demo PC", peers: [], trusted: [] }),
    connect_set_enabled: async on => ({ ok: true, enabled: !!on, peers: [], trusted: [] }),
    connect_begin_pair: async () => ({ ok: true, pin: "1234", url: "http://192.168.1.50:55555", qr_uri: art("#111", "#b5ef4a") }),
    connect_pair: async () => ({ ok: false, error: "Demo" }),
    connect_forget: async () => ({ ok: true }),
    connect_report_state: async () => ({ ok: true }),
    connect_poll_commands: async () => [],
    connect_handoff: async () => ({ ok: false, error: "Demo" }),
    connect_command: async () => ({ ok: true }),
    connect_remote_state: async () => ({ ok: false }),
    ...demoTagsApi(art),
    ...demoPlayerApi(art),
  };
}

/* ---------- start ---------- */
function init() {
  $("#app").dataset.view = S.view;
  Player.init();
  // a second click on the section you are already in takes you back to its clean start
  $$(".nav").forEach(n => n.onclick = () => {
    if (n.dataset.view === "home" && S.view === "home" && (S.cur || $("#link").value)) clearSearch();
    else if (n.dataset.view === "library" && S.view === "library") libraryHome();    // Biblioteca again: back to the shelf
    else show(n.dataset.view);
  });
  $("#clear").onclick = clearSearch;
  // going back from an album or playlist you opened in Descargar: Esc, Backspace, Alt+←, the mouse's back button (like the library)
  document.addEventListener("error", ev => {
    const img = ev.target;
    if (!img || img.tagName !== "IMG" || img.dataset.fallbackDone) return;
    img.dataset.fallbackDone = "1";
    if (img.id === "pl-cover" || img.id === "vinyl-cover") {
      img.hidden = true; img.removeAttribute("src");
      if (img.id === "pl-cover") { const box = $(".pl-cover"); if (box) box.classList.add("ph"); }
      return;
    }
    const card = img.closest(".row, .lib-row, .q-row, .ms-card, .crate-item, .list-head, .tcard, .cand");
    const label = (card && (card.querySelector("b")?.textContent || card.title)) || img.alt || "♪";
    let h = 128;
    for (let i = 0; i < label.length; i++) h = (h * 31 + label.charCodeAt(i)) % 360;
    try { img.src = fallbackCoverSvg(label, h); } catch (e) { img.src = fallbackCoverSvg("♪", h); }
  }, true);
  document.addEventListener("keydown", ev => {
    if (ev.key !== "Escape") return;
    for (const id of ["wrapped-dialog", "tools-dialog", "batch-dialog", "connect-dialog"]) {
      const dlg = document.getElementById(id);
      if (dlg && !dlg.classList.contains("hidden")) {
        ev.preventDefault(); ev.stopPropagation();
        dlg.classList.add("hidden");
        return;
      }
    }
  });
  document.addEventListener("keydown", ev => {
    if (S.view !== "home" || !S.stack.length || ev.ctrlKey || ev.metaKey) return;
    const t = ev.target, typing = t.closest && t.closest("input:not([type=range]), textarea, select, [contenteditable]");
    if (typing || anyDialogOpen() || document.getElementById("ctx") || LY.open || !$("#dialog").classList.contains("hidden")) return;
    if (ev.key === "Escape" || ev.key === "Backspace" || (ev.altKey && ev.key === "ArrowLeft")) { ev.preventDefault(); goBack(); }
  });
  addEventListener("mouseup", ev => { if (ev.button === 3 && S.view === "home" && S.stack.length) { ev.preventDefault(); goBack(); } });
  $("#link").addEventListener("input", syncClear);
  $("#link").addEventListener("keydown", ev => { if (ev.key === "Escape" && ($("#link").value || S.cur)) { ev.preventDefault(); clearSearch(); } });
  $("#toggle").onclick = () => setSidebar(!$("#app").classList.contains("sidebar-open"));
  $("#toggle2").onclick = () => setSidebar(true);
  $("#conn").onclick = () => show("tutorial");
  try { if (localStorage.getItem("sidebar") === "0") setSidebar(false); } catch (e) { /* default: open */ }
  if (innerWidth <= 760) $("#app").classList.remove("sidebar-open");   // on a narrow window the menu is a drawer: starts closed
  $("#main").addEventListener("click", ev => { if (innerWidth <= 760 && $("#app").classList.contains("sidebar-open") && !ev.target.closest("#toggle2")) { ev.stopPropagation(); setSidebar(false); } }, true);

  $("#composer").onsubmit = ev => { ev.preventDefault(); submitLink(); };
  $("#paste").onclick = async () => {
    let text = "";
    try { text = (await readClipboard()).trim(); }
    catch (e) { $("#link").focus(); toast(matchMedia("(pointer: coarse)").matches ? "No pude leer el portapapeles. Mantén pulsado en el cuadro y elige Pegar." : "Pulsa Ctrl+V dentro del cuadro para pegar."); return; }
    if (!text) { $("#link").focus(); toast("El portapapeles está vacío: copia primero un enlace."); return; }
    $("#link").value = text; submitLink();
  };
  $("#link").addEventListener("paste", ev => {
    const text = ((ev.clipboardData || window.clipboardData).getData("text") || "").trim();
    if (/spotify/.test(text)) { ev.preventDefault(); $("#link").value = text; submitLink(); }
  });

  $$("#fav-counts button").forEach(b => b.onclick = () => {
    $$("#fav-counts button").forEach(x => x.classList.toggle("on", x === b));
    moveSegInd();
    S.favCount = +b.dataset.n; $("#fav-custom").value = "";
  });
  $("#fav-custom").oninput = () => {
    if ($("#fav-custom").value) { $$("#fav-counts button").forEach(x => x.classList.remove("on")); $("#fav-counts .seg-ind").style.opacity = 0; }
  };
  $("#fav-go").onclick = submitFavorites;

  $("#open-dash").onclick = () => call("open_external", S.state.dashboard_url || "https://developer.spotify.com/dashboard");
  $("#copy-redirect").onclick = () => copyText($("#redirect").textContent);
  $("#creds").onsubmit = saveCreds;
  $("#do-login").onclick = doLogin;

  $("#set-folder-open").onclick = async () => {
    const opened = await call("open_folder");
    if (opened === false && onAndroid()) {
      const ask = window.BurdamixAndroid && window.BurdamixAndroid.requestStorageAccess;
      toast("Tus canciones están dentro de la app y Android no deja abrir esa carpeta.", false, ask ? { label: "Mover a Música", run: () => window.BurdamixAndroid.requestStorageAccess() } : undefined);
    }
  };
  $("#set-folder-change").onclick = async () => {
    const chosen = await call("choose_folder");
    if (!chosen) return;
    const r = await call("save_settings", { downloads_dir: chosen });
    if (r.ok) { $("#set-folder-path").textContent = folderLabel(r.effective_downloads_dir); $("#set-folder-path").title = r.effective_downloads_dir; toast("Carpeta cambiada."); }
  };
  $("#set-workers").oninput = () => { $("#set-workers-out").textContent = $("#set-workers").value; saveSettingsSoon(); };
  $("#set-interludes").onchange = saveSettingsSoon;
  if ($("#set-auto-lyrics")) $("#set-auto-lyrics").onchange = saveSettingsSoon;
  if ($("#set-normalize")) $("#set-normalize").onchange = saveSettingsSoon;
  if ($("#set-haptics")) $("#set-haptics").onchange = saveSettingsSoon;
  if ($("#set-battery-btn")) $("#set-battery-btn").onclick = () => {
    if (window.BurdamixAndroid && typeof window.BurdamixAndroid.openBatterySettings === "function") {
      window.BurdamixAndroid.openBatterySettings();
    }
  };
  if ($("#profile-export")) $("#profile-export").onclick = exportProfile;
  if ($("#profile-import")) $("#profile-import").onclick = importProfileAction;
  if ($("#profile-file")) $("#profile-file").onchange = ev => {
    const file = ev.target.files && ev.target.files[0];
    ev.target.value = "";
    if (!file) return;
    if (file.size > 25e6) return toast("Ese archivo supera el límite de 25 MB.", true);
    const reader = new FileReader();
    reader.onload = () => applyProfileImport(String(reader.result || ""));
    reader.readAsText(file, "utf-8");
  };
  if ($("#dup-scan")) $("#dup-scan").onclick = scanDuplicates;
  if ($("#dup-clean")) $("#dup-clean").onclick = cleanDuplicates;
  if ($("#sync-host-btn")) $("#sync-host-btn").onclick = startLanSyncServer;
  if ($("#sync-stop-btn")) $("#sync-stop-btn").onclick = stopLanSyncServer;
  if ($("#sync-scan-btn")) $("#sync-scan-btn").onclick = scanLanSyncQr;
  if ($("#sync-copy-code")) $("#sync-copy-code").onclick = () => { if (syncCodeCurrent) copyText(syncCodeCurrent); };
  if ($("#sync-connect-btn")) $("#sync-connect-btn").onclick = () => runLanSync();
  if ($("#app-check-update")) $("#app-check-update").onclick = () => checkAppUpdates(true);
  if ($("#app-open-release")) $("#app-open-release").onclick = () => { if (latestUpdateUrl) call("open_external", latestUpdateUrl); };
  if ($("#update-banner-go")) $("#update-banner-go").onclick = () => { if (latestUpdateUrl) call("open_external", latestUpdateUrl); };
  if ($("#update-banner-close")) $("#update-banner-close").onclick = () => {
    $("#update-banner").classList.add("hidden");
    if (latestUpdateTag) call("app_dismiss_update", latestUpdateTag);
  };
  $("#set-wifi-only") && ($("#set-wifi-only").onchange = saveSettingsSoon);
  $("#set-browser").onchange = saveSettingsSoon;
  $("#set-naming").onchange = () => { showNamingExample(); saveSettingsSoon(); };
  $("#set-update").onclick = updateYtdlp;
  $("#diag-run").onclick = runDiagnostics;
  $("#diag-repair").onclick = repairDownloads;
  $("#diag-clear-cache").onclick = clearDownloadCache;
  $("#diag-check-updates").onclick = checkDownloadUpdates;
  $("#trash-restore").onclick = restoreTrash;
  $("#trash-empty").onclick = emptyTrash;
  $("#storage-migrate").onclick = migrateStorage;
  if ($("#batch-btn")) $("#batch-btn").onclick = openBatchDialog;
  if ($("#extra-folder-add")) $("#extra-folder-add").onclick = async () => {
    const h = window.BurdamixAndroid;
    if (h && typeof h.pickExternalFolder === "function") { h.pickExternalFolder(); return; }
    const r = await call("extra_folder_add", null);
    if (r && r.cancelled) return;
    if (!r || !r.ok) return toast((r && r.error) || "No pude agregar la carpeta.", true);
    toast("Carpeta añadida. Escaneando biblioteca…");
    refreshExtraFolders();
    if (typeof Player !== "undefined") Player.refresh();
  };
  if ($("#set-lan-connect")) $("#set-lan-connect").onchange = async ev => {
    await call("connect_set_enabled", !!ev.target.checked);
    refreshConnectCard();
  };

  buildFaq();
  initTags();
  moveNavInd();
  let wasNarrow = innerWidth <= 760;
  addEventListener("resize", () => {
    const narrow = innerWidth <= 760;
    if (narrow && !wasNarrow) $("#app").classList.remove("sidebar-open");
    wasNarrow = narrow; moveNavInd(); moveSegInd();
  });
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { moveNavInd(); moveSegInd(); });
  call("get_settings").then(s => { if (s && !s.error) applyRuntimeSettings(s); }).catch(() => {});
  checkAppUpdates(false).catch(() => {});
  refreshState().then(st => {
    if (st && st.configured === false) { show("tutorial"); toast("Primero conecta el programa con Spotify."); }
  });
}

(function boot() {
  const start = realApi => { if (api) return; api = realApi; init(); };
  if (location.search.includes("demo")) return start(demoApi());
  if (window.pywebview && window.pywebview.api) return start(window.pywebview.api);
  window.addEventListener("pywebviewready", () => start(window.pywebview.api));
})();

/* demo for "Completar etiquetas" */
function demoTagsApi(art) {
  let queue = [], busy = false;
  const push = (kind, data) => queue.push({ kind, t: Date.now(), ...data });
  const emptyTags = { title: "", artist: "", album: "", album_artist: "", year: "", genre: "", track: 0, track_total: 0, disc: 0, has_cover: false, duration: 200, complete: false };
  const cand = (title, album, year, kind, label, source, genre, n, a, b) => ({ source, title, artist: "The Weeknd", album, album_artist: "The Weeknd", year, genre,
    track_number: n, track_total: 14, disc_number: 1, kind, kind_label: label, duration: 200, cover_urls: [], thumb_url: art(a, b), release_id: "", score: 100 });
  const files = {
    "C:/Música/Blinding Lights - The Weeknd.mp3": { tags: { ...emptyTags }, status: "sure", candidates: [cand("Blinding Lights", "After Hours", "2020", "album", "Álbum de estudio", "musicbrainz", "", 9, "#7b2d26", "#f0a500"), cand("Blinding Lights", "Blinding Lights", "2019", "single", "Sencillo", "musicbrainz", "", 1, "#3a1c71", "#d76d77")] },
    "C:/Música/audio_173.mp3": { tags: { ...emptyTags, title: "Starboy" }, status: "review", candidates: [cand("Starboy", "Starboy", "2016", "album", "Álbum de estudio", "deezer", "R&B", 1, "#134e5e", "#71b280"), cand("Starboy", "Greatest Hits", "2018", "compilation", "Recopilatorio", "itunes", "Pop", 4, "#1f4037", "#99f2c8")] },
    "C:/Música/grabación rara.flac": { tags: { ...emptyTags }, status: "notfound", error: "No encontré esta canción en MusicBrainz, Deezer ni iTunes. Prueba escribiendo el título y el artista.", candidates: [] },
    "C:/Música/Save Your Tears.m4a": { tags: { ...emptyTags, title: "Save Your Tears", artist: "The Weeknd", album: "After Hours", year: "2020", track: 4, has_cover: true, complete: true }, status: "complete", candidates: [] },
  };
  const name = p => p.split("/").pop();
  return {
    tags_pick_files: async () => Object.keys(files),
    tags_pick_folder: async () => Object.keys(files),
    tags_scan: async paths => paths.map(p => ({ path: p, name: name(p), tags: files[p] ? files[p].tags : emptyTags })),
    tags_identify: async (paths, title, artist) => {
      busy = true;
      paths.forEach((p, i) => {
        setTimeout(() => push("identifying", { path: p }), 400 + i * 900);
        setTimeout(() => {
          const f = files[p] || { status: "notfound", candidates: [], tags: emptyTags, error: "No encontré esta canción." };
          const retried = (title || artist) && f.status === "notfound";
          push("identified", retried ? { path: p, status: "review", tags: f.tags, candidates: [cand(title || "Canción", "Álbum", "2021", "album", "Álbum de estudio", "musicbrainz", "", 1, "#3a1c71", "#d76d77")] }
                                      : { path: p, status: f.status, tags: f.tags, candidates: f.candidates, error: f.error });
        }, 900 + i * 900);
      });
      setTimeout(() => { busy = false; push("finished", { job: "identify", total: paths.length, counts: {}, cancelled: false, error: null }); }, 1200 + paths.length * 900);
      return { ok: true };
    },
    tags_cover_preview: async c => ({ ok: true, preview: art("#7b2d26", "#f0a500"), problem: null }),
    tags_prepare: async (path, c) => ({ ok: true, candidate: { ...c, genre: c.genre || "R&B" }, file_name: c.artist + " - " + c.title + ".mp3", cover_preview: art("#7b2d26", "#f0a500"), cover_problem: null, changes: [
      { field: "title", label: "Título", old: "", new: c.title }, { field: "artist", label: "Artista", old: "", new: c.artist },
      { field: "album", label: "Álbum", old: "", new: c.album }, { field: "year", label: "Año", old: "", new: c.year },
      { field: "genre", label: "Género", old: "", new: c.genre || "R&B" }, { field: "track", label: "Pista", old: "", new: c.track_number + "/" + c.track_total },
      { field: "cover", label: "Portada", old: "no", new: "nueva" }] }),
    tags_apply: async items => {
      items.forEach((it, i) => {
        setTimeout(() => push("applying", { path: it.path }), 300 + i * 700);
        setTimeout(() => push("applied", { path: it.path, new_path: it.path, cover: true, cover_thumb: art("#7b2d26", "#f0a500"), genre: "R&B",
          tags: { ...emptyTags, title: it.candidate.title, artist: it.candidate.artist, album: it.candidate.album, year: it.candidate.year, genre: "R&B", track: it.candidate.track_number, has_cover: true, complete: true } }), 700 + i * 700);
      });
      setTimeout(() => push("finished", { job: "apply", total: items.length, done: items.length, failed: 0, cancelled: false, error: null }), 900 + items.length * 700);
      return { ok: true, count: items.length };
    },
    tags_cancel: async () => busy,
    tags_pick_image: async () => "C:/Imagenes/portada.jpg",
    tags_set_cover: async () => ({ ok: true, tags: { ...emptyTags, has_cover: true } }),
    get_tag_events: async () => { const e = queue; queue = []; return e; },
  };
}
