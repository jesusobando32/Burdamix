"use strict";
/* The library as collections: albums and playlists as record sleeves in a crate you flip through, the songs you like, and every
   song. A collection is only a way of looking at the same files: nothing is moved or copied.
   Uses player.js (P, trackOf, playList, renderSongList, ...) and the helpers of app.js ($, $$, esc, fmt, plural, call, toast, placeInd). */

const L = { tab: "albums", open: null, folder: "", groups: { albums: [], playlists: [] }, byKey: new Map(), focus: "", moved: false,
  liked: new Set(), mine: [], smart: [], sources: {} };   // smart: rule-based playlists; sources: auto-saved Spotify URLs
const TABS = [["albums", "Álbumes"], ["playlists", "Playlists"], ["likes", "Me gusta"], ["songs", "Canciones"]];
const CRATE_TABS = ["albums", "playlists"];

const norm = text => String(text || "").normalize("NFKD").replace(/[̀-ͯ]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
const songKeys = new WeakMap();                                                  // normalizing is slow: a song's key is worked out once
const songKey = track => songKeys.get(track) || (songKeys.set(track, norm(track.artist) + "|" + norm(track.title)), songKeys.get(track));   // the same song kept as two files has one key

/* The most repeated value, if at least `share` of the values agree on it. */
function mostCommon(values, share) {
  const counts = new Map();
  values.forEach(v => { if (v) counts.set(v, (counts.get(v) || 0) + 1); });
  let best = "", most = 0;
  counts.forEach((n, v) => { if (n > most) { best = v; most = n; } });
  return most / (values.length || 1) >= share ? best : "";
}

/* `order`: an album goes by disc and track number; a playlist downloaded from Spotify by the order it was downloaded in; one of
   your own keeps the order you put its songs in. */
function makeGroup(kind, name, tracks, order = "tracks", extra = {}) {
  if (order === "tracks") tracks.sort((a, b) => (a.disc || 1) - (b.disc || 1) || (a.number || 999) - (b.number || 999) || a.title.localeCompare(b.title));
  else if (order === "added") tracks.sort((a, b) => a.added - b.added);
  return {
    ...extra, key: (extra.smart ? "smart" : extra.mine ? "mine" : kind) + ":" + (extra.pid || extra.sid || name), kind, name, tracks, ids: tracks.map(t => t.id), count: tracks.length,
    seconds: tracks.reduce((s, t) => s + (t.duration || 0), 0),
    title: kind === "album" ? mostCommon(tracks.map(t => t.album), .5) || name : name,                  // the album's own name when the songs agree on it
    artist: kind === "album" ? mostCommon(tracks.map(t => t.artist), .6) || "Varios artistas" : "",
    cover: tracks.find(t => t.cover_url) || tracks[0], mosaic: tracks.slice(0, 4),
  };
}

let groupsMemo = null;
function buildGroups() {
  const pVer = typeof P !== "undefined" ? (P.tracksVer || 0) : 0;
  const cVer = typeof P !== "undefined" ? (P.colVer || 0) : 0;
  const tracks = typeof P !== "undefined" ? P.tracks : [];
  if (groupsMemo && groupsMemo.pVer === pVer && groupsMemo.cVer === cVer
      && groupsMemo.tracks === tracks && groupsMemo.mine === L.mine && groupsMemo.smart === L.smart) {
    if (L.open && !L.byKey.has(L.open)) L.open = null;
    return;
  }
  const albums = new Map(), lists = new Map();
  for (const t of tracks) {
    const bucket = t.kind === "album" ? albums : t.kind === "playlist" ? lists : null;
    if (bucket && t.group) (bucket.get(t.group) || bucket.set(t.group, []).get(t.group)).push(t);
  }
  const mine = L.mine.map(p => makeGroup("playlist", p.name, p.ids.map(id => P.byId.get(id)).filter(Boolean), "keep", { mine: true, pid: p.id, customCover: p.cover_url || "" }));
  const smart = L.smart.map(s => makeGroup("playlist", s.name, s.ids.map(id => P.byId.get(id)).filter(Boolean), "keep", { smart: true, sid: s.id, builtin: s.builtin, def: s }));
  L.groups = {
    albums: [...albums].map(([name, ts]) => makeGroup("album", name, ts)).sort((a, b) => a.artist.localeCompare(b.artist) || a.title.localeCompare(b.title)),
    playlists: [...mine, ...smart, ...[...lists].map(([name, ts]) => makeGroup("playlist", name, ts, "added")).sort((a, b) => a.title.localeCompare(b.title))],   // yours first
  };
  L.byKey = new Map([...L.groups.albums, ...L.groups.playlists].map(g => [g.key, g]));
  groupsMemo = { pVer, cVer, tracks, mine: L.mine, smart: L.smart };
  if (L.open && !L.byKey.has(L.open)) L.open = null;
}

/* Songs the user likes (the program side decides: hearts given, the liked/ folder, and every copy of a liked song). One row per
   song even if it exists as several files. */
const isLiked = track => L.liked.has(track.id);
const KIND_RANK = { album: 0, playlist: 1, track: 2, liked: 3, other: 4 };
let likedMemo = null;                                    // { tracks, liked, result }: the same answer while neither list has been replaced
function likedTracks() {
  if (likedMemo && likedMemo.tracks === P.tracks && likedMemo.liked === L.liked) return likedMemo.result;
  const best = new Map();
  for (const t of P.tracks) {
    if (!isLiked(t)) continue;
    const key = songKey(t), kept = best.get(key);
    if (!kept || KIND_RANK[t.kind] < KIND_RANK[kept.kind]) best.set(key, t);
  }
  likedMemo = { tracks: P.tracks, liked: L.liked, result: [...best.values()] };
  return likedMemo.result;
}

/* The songs the list below the tabs shows (before the search): those of the open album or playlist, the liked ones, or all. */
function baseTracks() {
  if (L.open) return (L.byKey.get(L.open) || { tracks: [] }).tracks;
  return L.tab === "likes" ? likedTracks() : P.tracks;
}

const inCrate = () => CRATE_TABS.includes(L.tab) && !L.open;

/* ---------- covers ---------- */
function sleeveArt(track) {
  if (!track) return '<span class="cover-ph ph" style="--h:200"><span class="initial">♪</span></span>';
  return track.cover_url ? `<img src="${esc(track.cover_url)}" alt="" loading="lazy" decoding="async">`
    : `<span class="cover-ph ph" style="--h:${hueOf(track)}"><span class="initial">${esc(firstGrapheme(track.title, "♪"))}</span></span>`;
}

/* A playlist's cover: its first four songs' covers together. */
function mosaicArt(group) {
  const tile = i => group.mosaic[i] ? sleeveArt(group.mosaic[i]) : '<span class="cover-ph ph" style="--h:120"></span>';
  return `<span class="mosaic">${[0, 1, 2, 3].map(tile).join("")}</span>`;
}

const groupArt = g => g.customCover ? `<img src="${esc(g.customCover)}" alt="" loading="lazy" decoding="async">` : g.kind === "playlist" ? mosaicArt(g) : sleeveArt(g.cover);
const labelStyle = g => {
  const c = g.customCover || (g.cover && g.cover.cover_url);
  return c ? ` style="--cover:url('${esc(c)}')"` : "";
};
const groupSub = g => g.kind === "album" ? `${g.artist} · ${plural(g.count, "canción", "canciones")}` : plural(g.count, "canción", "canciones");

/* ---------- tabs ---------- */
function tabCount(tab) {
  return tab === "albums" ? L.groups.albums.length : tab === "playlists" ? L.groups.playlists.length : tab === "likes" ? likedTracks().length : P.tracks.length;
}

function renderTabs() {
  const bar = $("#lib-tabs");
  bar.querySelectorAll("button").forEach(b => b.remove());
  TABS.forEach(([id, label]) => {
    const b = document.createElement("button");
    b.type = "button"; b.dataset.tab = id; b.setAttribute("role", "tab"); b.setAttribute("aria-selected", id === L.tab);
    b.classList.toggle("on", id === L.tab);
    b.innerHTML = `${label}<span class="tab-n">${tabCount(id)}</span>`;
    bar.append(b);
  });
  requestAnimationFrame(() => placeInd($("#tab-ind"), $(".on", bar), false));
}

function showTab(tab) {
  L.tab = tab; L.open = null;
  P.q = ""; $("#lib-q").value = "";
  renderLibrary();
  saveSoon();
}

/* ---------- the whole view ---------- */
function renderLibrary() {
  buildGroups();
  renderTabs();
  const crate = inCrate(), detail = !!L.open;
  $("#crate-box").classList.toggle("hidden", !crate);
  $("#lib-detail").classList.toggle("hidden", !detail);
  $("#lib-list").classList.toggle("hidden", crate);
  $$("#lib-play-all, #lib-shuffle").forEach(b => b.classList.toggle("hidden", crate || detail));
  $(".dd", $(".lib-tools")).classList.toggle("hidden", crate || detail);       // the sort only orders lists of songs
  $("#lib-q").placeholder = crate ? (L.tab === "albums" ? "Buscar álbumes" : "Buscar playlists") : "Buscar canciones";
  if (crate) { $("#lib-empty").classList.add("hidden"); renderCrate(); }
  else {
    crateState = null;
    const crateEl = $("#crate");
    if (crateEl) { crateEl.innerHTML = ""; crateEl.style.paddingLeft = ""; crateEl.style.paddingRight = ""; }
    if (detail) { renderDetail(); renderSongList(); }
    else renderSongList();
  }
  paintCount();
}

function paintCount() {
  const text = $("#lib-count");
  if (L.open) { const g = L.byKey.get(L.open); text.textContent = g ? `${plural(g.count, "canción", "canciones")}${g.seconds ? " · " + durationText(g.seconds) : ""}` : ""; return; }
  if (inCrate()) { const n = visibleGroups().length; text.textContent = n ? plural(n, L.tab === "albums" ? "álbum" : "playlist", L.tab === "albums" ? "álbumes" : "playlists") : ""; return; }
  const all = baseTracks(), shown = visibleTracks(), total = all.reduce((s, t) => s + (t.duration || 0), 0);
  text.textContent = all.length ? `${plural(all.length, "canción", "canciones")}${total ? " · " + durationText(total) : ""}${P.q && shown.length !== all.length ? ` · ${shown.length} coinciden` : ""}` : "";
}

/* ---------- the crate ---------- */
function visibleGroups() {
  const q = norm(P.q);
  return (L.groups[L.tab] || []).filter(g => !q || norm(`${g.title} ${g.artist} ${g.name}`).includes(q));
}

const CRATE_THRESHOLD = 50, CRATE_OVERSCAN = 8;
let crateState = null;

function renderCrateEntry(entry, playing) {
  if (entry.action === "new") {
    return `<button type="button" class="crate-item new" role="option" data-key="new" title="Crear una playlist">
      <span class="sleeve"><span class="new-art"><svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg></span></span><b>Nueva playlist</b><span class="muted small">Con las canciones que quieras</span></button>`;
  }
  if (entry.action === "newsmart") {
    return `<button type="button" class="crate-item new" role="option" data-key="newsmart" title="Crear una playlist inteligente">
      <span class="sleeve"><span class="new-art">${ICON_BOLT}</span></span><b>Playlist inteligente</b><span class="muted small">Con reglas: se llena sola</span></button>`;
  }
  if (entry.action === "import") {
    return `<button type="button" class="crate-item new" role="option" data-key="import" title="Importar una playlist que te compartieron">
      <span class="sleeve"><span class="new-art">${ICON_IMPORT}</span></span><b>Importar</b><span class="muted small">Con un código o una tarjeta</span></button>`;
  }
  const g = entry.group;
  const isPlaying = !!(playing && g.ids.includes(playing));
  return `<button type="button" class="crate-item${isPlaying ? " playing" : ""}" role="option" data-key="${esc(g.key)}" title="${esc(g.title)}">
      <span class="sleeve"${labelStyle(g)}>${DISC}${groupArt(g)}${g.smart ? `<i class="bolt" aria-hidden="true">${ICON_BOLT}</i>` : ""}</span><b>${esc(g.title)}</b><span class="muted small">${esc(groupSub(g))}</span></button>`;
}

function renderCrateSlice(force = false, targetLeft = null) {
  const crate = $("#crate");
  if (!crate || !crateState || !crateState.virtual) return false;
  const maxBoxW = ($("#lib-scroll") && $("#lib-scroll").clientWidth) || window.innerWidth || 390;
  const rawW = crate.clientWidth || maxBoxW;
  const viewW = Math.min(rawW, maxBoxW + 60);
  const step = crateState.stepPx;
  const left = targetLeft !== null ? targetLeft : crate.scrollLeft;
  const relLeft = Math.max(0, left - crateState.basePadL);
  const visible = Math.ceil(viewW / step);
  const start = Math.max(0, Math.floor(relLeft / step) - CRATE_OVERSCAN);
  const end = Math.min(crateState.entries.length, Math.max(start + 1, start + visible + CRATE_OVERSCAN * 2));
  if (!force && start === crateState.start && end === crateState.end) return false;
  crateState.start = start;
  crateState.end = end;
  crate.style.paddingLeft = (crateState.basePadL + start * step) + "px";
  crate.style.paddingRight = (crateState.basePadR + Math.max(0, crateState.entries.length - end) * step) + "px";
  let html = "";
  for (let i = start; i < end; i++) {
    html += renderCrateEntry(crateState.entries[i], crateState.playing);
  }
  crate.innerHTML = html;
  if (!crateState.calibrated && crate.firstElementChild) {
    const first = crate.firstElementChild;
    const w = first.offsetWidth;
    const cs = getComputedStyle(first);
    const ml = parseFloat(cs.marginLeft) || 0;
    const mr = parseFloat(cs.marginRight) || 0;
    const gap = parseFloat(getComputedStyle(crate).columnGap || getComputedStyle(crate).gap) || 0;
    if (w >= 80 && w < 400) {
      crateState.calibrated = true;
      const measured = Math.max(40, Math.round(w + ml + mr + gap));
      if (Math.abs(measured - crateState.stepPx) >= 1) {
        crateState.stepPx = measured;
        crate.style.paddingLeft = (crateState.basePadL + start * measured) + "px";
        crate.style.paddingRight = (crateState.basePadR + Math.max(0, crateState.entries.length - end) * measured) + "px";
      }
    }
  }
  return true;
}

function renderCrate() {
  const crate = $("#crate"), list = visibleGroups(), empty = $("#lib-empty");
  const addTile = L.tab === "playlists" && !P.q.trim();         // the first sleeve of the playlists makes a new one
  empty.classList.toggle("hidden", !!list.length || addTile);
  $("#crate-box").classList.toggle("hidden", !list.length && !addTile);
  if (!list.length && !addTile) {
    crateState = null;
    crate.style.paddingLeft = ""; crate.style.paddingRight = "";
    crate.innerHTML = "";
    const none = !(L.groups[L.tab] || []).length;
    empty.innerHTML = `<div class="panel-ic">${ICONS.search}</div><div class="panel-body"><h3>${none ? (L.tab === "albums" ? "Todavía no tienes álbumes" : "Todavía no tienes playlists") : `Nada coincide con «${esc(P.q)}»`}</h3>
      <p class="muted">${none ? (L.tab === "albums" ? "Los álbumes que descargues aparecen aquí como discos, con su portada." : "Las playlists que descargues aparecen aquí, con las portadas de sus primeras canciones.") : "Prueba con otro nombre."}</p>
      ${none ? '<div class="btn-row"><button class="btn primary" id="lib-go-home" type="button">Descargar canciones</button></div>' : ""}</div>`;
    const go = $("#lib-go-home"); if (go) go.onclick = () => show("home");
    return;
  }
  const playing = current() && current().id;
  const entries = [];
  if (addTile) {
    entries.push({ key: "new", action: "new" }, { key: "newsmart", action: "newsmart" }, { key: "import", action: "import" });
  }
  for (const g of list) entries.push({ key: g.key, group: g });
  if (entries.length <= CRATE_THRESHOLD) {
    crateState = null;
    crate.style.paddingLeft = ""; crate.style.paddingRight = "";
    crate.innerHTML = entries.map(e => renderCrateEntry(e, playing)).join("");
    const target = L.focus && $$(".crate-item", crate).find(el => el.dataset.key === L.focus);
    crate.scrollLeft = target ? target.offsetLeft + target.offsetWidth / 2 - crate.clientWidth / 2 : 0;
    layoutCrate();
    return;
  }
  crate.style.paddingLeft = ""; crate.style.paddingRight = "";
  const crateCs = getComputedStyle(crate);
  const basePadL = Math.max(0, Math.round(parseFloat(crateCs.paddingLeft) || 0));
  const basePadR = Math.max(0, Math.round(parseFloat(crateCs.paddingRight) || 0));
  const stepPx = crateState && crateState.calibrated ? crateState.stepPx : (window.innerWidth <= 760 ? 119 : 168);
  let focusIdx = L.focus ? entries.findIndex(e => e.key === L.focus) : 0;
  if (focusIdx < 0) focusIdx = 0;
  const maxBoxW = ($("#lib-scroll") && $("#lib-scroll").clientWidth) || window.innerWidth || 390;
  const viewW = Math.min(crate.clientWidth || maxBoxW, maxBoxW + 60);
  const targetLeft = Math.max(0, basePadL + focusIdx * stepPx + stepPx / 2 - viewW / 2);
  crateState = { virtual: true, entries, start: -1, end: -1, stepPx, calibrated: false, basePadL, basePadR, playing };
  renderCrateSlice(true, targetLeft);
  crate.scrollLeft = targetLeft;
  layoutCrate();
}

/* Each sleeve leans and sinks according to how far it is from the middle of the crate, like records seen from above in a box;
   the one in the middle stands up and its record slides out a little. The numbers go to css variables, the css does the drawing. */
let crateFrame = 0;
function layoutCrate() {
  cancelAnimationFrame(crateFrame);
  crateFrame = requestAnimationFrame(() => {
    const crate = $("#crate");
    if (!crate || !crate.clientWidth) return;
    if (crateState && crateState.virtual) renderCrateSlice(false);
    const middle = crate.scrollLeft + crate.clientWidth / 2;
    const children = [...crate.children];
    // Phase 1: batch all DOM geometric reads before writing any styles (zero layout thrashing)
    const measured = children.map(el => {
      const w = el.offsetWidth || 160;
      const d = (el.offsetLeft + w / 2 - middle) / (w * .7);
      return { el, d, gap: Math.abs(d) };
    });
    let nearest = null, nearestGap = Infinity;
    for (const m of measured) {
      if (m.gap < nearestGap) { nearestGap = m.gap; nearest = m.el; }
    }
    // Phase 2: batch style writes only for sleeves near viewport (or recently active)
    for (const m of measured) {
      const { el, d, gap } = m;
      el.classList.toggle("focus", el === nearest);
      if (gap > 4.2) continue;
      el.style.setProperty("--d", clamp(d, -2.4, 2.4).toFixed(3));
      el.style.setProperty("--a", Math.min(gap, 3).toFixed(3));
      el.style.zIndex = String(100 - Math.round(Math.min(gap, 9) * 10));
    }
    if (nearest) L.focus = nearest.dataset.key;
  });
}

function crateStep(by) {
  const crate = $("#crate");
  if (crateState && crateState.virtual) {
    const entries = crateState.entries, at = entries.findIndex(e => e.key === L.focus);
    const idx = clamp((at < 0 ? 0 : at) + by, 0, entries.length - 1);
    const targetLeft = Math.max(0, crateState.basePadL + idx * crateState.stepPx + crateState.stepPx / 2 - crate.clientWidth / 2);
    crate.scrollTo({ left: targetLeft, behavior: "smooth" });
    return;
  }
  const items = [...crate.children], at = items.findIndex(el => el.dataset.key === L.focus);
  const next = items[clamp((at < 0 ? 0 : at) + by, 0, items.length - 1)];
  if (next) crate.scrollTo({ left: next.offsetLeft + next.offsetWidth / 2 - crate.clientWidth / 2, behavior: "smooth" });
}

function wireCrate() {
  const crate = $("#crate");
  crate.addEventListener("scroll", layoutCrate, { passive: true });
  addEventListener("resize", layoutCrate);
  // the wheel turns the page of the records, not the page of the window
  crate.addEventListener("wheel", ev => {
    if (Math.abs(ev.deltaY) <= Math.abs(ev.deltaX)) return;
    ev.preventDefault();
    crate.scrollLeft += ev.deltaY * .9;
  }, { passive: false });
  crate.addEventListener("keydown", ev => {
    if (ev.key === "ArrowRight") { ev.preventDefault(); crateStep(1); }
    else if (ev.key === "ArrowLeft") { ev.preventDefault(); crateStep(-1); }
    else if (ev.key === "Home") { ev.preventDefault(); crateStep(-1e6); }
    else if (ev.key === "End") { ev.preventDefault(); crateStep(1e6); }
    else if (ev.key === "Enter" && L.focus) { ev.preventDefault(); openGroup(L.focus); }
  });
  // dragging with the mouse; a drag is not a click
  let down = null;
  crate.addEventListener("pointerdown", ev => { if (ev.pointerType === "mouse" && ev.button === 0) { down = { x: ev.clientX, left: crate.scrollLeft }; L.moved = false; } });
  crate.addEventListener("pointermove", ev => {
    if (!down) return;
    const dx = ev.clientX - down.x;
    if (Math.abs(dx) > 6) { L.moved = true; crate.classList.add("dragging"); }
    if (L.moved) crate.scrollLeft = down.left - dx;
  });
  const end = () => { down = null; crate.classList.remove("dragging"); };
  addEventListener("pointerup", end); crate.addEventListener("pointerleave", end);
  crate.addEventListener("click", ev => {
    const item = ev.target.closest(".crate-item");
    if (!item || L.moved) { L.moved = false; return; }
    openGroup(item.dataset.key);
  });
  // the tab you are already on takes you back to its shelf, out of any album you have open
  $("#lib-tabs").addEventListener("click", ev => {
    const b = ev.target.closest("[data-tab]");
    if (!b) return;
    if (b.dataset.tab !== L.tab) showTab(b.dataset.tab); else if (L.open) closeGroup();
  });
  wireLibraryBack();
}

/* ---------- ways back: Esc, Backspace, Alt+←, the mouse's back button, the sidebar entry ---------- */
const libraryVisible = () => S.view === "library";
function libraryBack() {
  if (!libraryVisible()) return false;
  if (L.open) { closeGroup(); return true; }
  if (P.q) { P.q = ""; $("#lib-q").value = ""; renderLibrary(); return true; }
  return false;
}
// clicking "Biblioteca" while already in it: leave any album and clear the search; a tab with nothing to leave scrolls to the top
function libraryHome() {
  if (!libraryBack()) $("#lib-scroll").scrollTo({ top: 0, behavior: "smooth" });
}
function wireLibraryBack() {
  // capture phase: look at what is open before the player closes its own panels on the same key
  document.addEventListener("keydown", ev => {
    if (!libraryVisible() || ev.ctrlKey || ev.metaKey) return;
    const t = ev.target, typing = t.closest && t.closest("input:not([type=range]), textarea, select, [contenteditable]");
    const covered = LY.open || anyDialogOpen() || $("#ctx") || !$("#dialog").classList.contains("hidden") || !$("#pl-queue-panel").classList.contains("hidden") || !$("#pl-eq-panel").classList.contains("hidden");
    if (covered) { if (ev.key === "Escape" && !$("#ctx") && $("#dialog").classList.contains("hidden")) closePanels(); return; }
    if (ev.key === "/" && !typing) { ev.preventDefault(); $("#lib-q").focus(); return; }
    const back = ev.key === "Escape" || (ev.altKey && ev.key === "ArrowLeft") || (ev.key === "Backspace" && !typing);
    if (!back) return;
    if (typing && ev.key === "Escape" && t.id === "lib-q" && t.value) { P.q = ""; t.value = ""; renderLibrary(); ev.preventDefault(); return; }
    if (typing && t.id === "lib-q") { if (ev.key === "Escape") t.blur(); return; }
    if (typing) return;
    if (libraryBack()) ev.preventDefault();
  }, true);
  addEventListener("mouseup", ev => { if (ev.button === 3 && libraryBack()) ev.preventDefault(); });
}

/* ---------- the page of an album or a playlist ---------- */
function openGroup(key) {
  if (key === "new") return newPlaylist();
  if (key === "newsmart") return openSmartEditor();
  if (key === "import") return openImport();
  if (!L.byKey.has(key)) return;
  L.open = key; P.q = ""; $("#lib-q").value = "";
  renderLibrary();
  $("#lib-scroll").scrollTop = 0;
}

function closeGroup() {
  L.open = null; P.q = ""; $("#lib-q").value = "";
  renderLibrary();
}

function renderDetail() {
  const g = L.byKey.get(L.open), box = $("#lib-detail");
  if (!g) return;
  const album = g.kind === "album";
  const hasSource = !album && !g.mine && !g.smart && !!(L.sources && L.sources[String(g.name || g.title || "").trim().toLowerCase()]);
  box.innerHTML = `<button class="linkish back" id="detail-back" type="button">← ${album ? "Álbumes" : "Playlists"}</button>
    <div class="detail-top">
      <div class="detail-art"><span class="sleeve big"${labelStyle(g)}>${DISC}${groupArt(g)}</span></div>
      <div class="detail-info">
        <span class="kind">${album ? "Álbum" : g.smart ? "Playlist inteligente" : "Playlist"}</span>
        <h2>${esc(g.title)}</h2>
        <p class="muted">${esc([album ? g.artist : "", plural(g.count, "canción", "canciones"), g.seconds ? durationText(g.seconds) : ""].filter(Boolean).join(" · "))}</p>
        ${g.smart ? `<p class="muted small smart-rules">${esc(describeSmart(g.def))}${g.builtin ? " Viene con Burdamix." : ""}</p>` : ""}
        <div class="btn-row"><button class="btn primary" id="detail-play" type="button"${g.count ? "" : " disabled"}>Reproducir</button><button class="btn" id="detail-shuffle" type="button"${g.count ? "" : " disabled"}>Aleatorio</button><button class="btn" id="detail-share" type="button"${g.count ? "" : " disabled"}>Compartir</button>
          ${hasSource ? '<button class="btn" id="detail-update" type="button">Actualizar</button>' : ""}
          ${g.mine ? `<button class="btn" id="detail-cover" type="button">Portada…</button>${g.customCover ? '<button class="btn" id="detail-cover-reset" type="button">Quitar portada</button>' : ""}<button class="btn" id="detail-m3u" type="button" ${g.count ? "" : "disabled"}>Exportar .m3u8</button><button class="btn" id="detail-rename" type="button">Cambiar el nombre</button><button class="btn danger" id="detail-delete" type="button">Eliminar playlist</button>` : g.smart && !g.builtin ? '<button class="btn" id="detail-edit" type="button">Editar reglas</button><button class="btn danger" id="detail-delete" type="button">Eliminar playlist</button>' : ""}</div>
      </div>
    </div>`;
  $("#detail-back").onclick = closeGroup;
  $("#detail-play").onclick = () => playList(g.ids);
  $("#detail-share").onclick = () => openShare(g);
  $("#detail-shuffle").onclick = () => { P.shuffle = true; playList(g.ids, g.ids[Math.floor(Math.random() * g.ids.length)]); render(); };
  if (hasSource) $("#detail-update").onclick = () => checkPlaylistUpdates(g.name || g.title);
  if (g.mine) {
    $("#detail-rename").onclick = () => renamePlaylist(g);
    $("#detail-delete").onclick = () => deletePlaylist(g);
    $("#detail-m3u").onclick = async () => {
      const r = await call("playlist_export_m3u", g.ids, g.title);
      if (r && r.ok && r.path && window.BurdamixAndroid && typeof window.BurdamixAndroid.shareFile === "function") {
        window.BurdamixAndroid.shareFile(r.path, "audio/x-mpegurl", g.title || "Playlist");
        return;
      }
      if (r && r.ok) toast("Lista .m3u8 guardada.");
      else if (r && !r.cancelled) toast((r && r.error) || "No pude guardar la lista.", true);
    };
    $("#detail-cover").onclick = async () => {
      if (document.documentElement.classList.contains("android") || location.search.includes("demo")) {
        const inp = document.getElementById("pl-cover-file");
        if (!inp) return;
        inp.value = "";
        inp.onchange = () => {
          const f = inp.files && inp.files[0];
          if (!f) return;
          const rd = new FileReader();
          rd.onload = async () => {
            const res = await call("playlist_set_cover", g.pid, String(rd.result || ""));
            if (!res || !res.ok) return toast((res && res.error) || "No pude cambiar la portada.", true);
            await refreshCollections();
            toast("Portada de la playlist actualizada.");
          };
          rd.readAsDataURL(f);
        };
        inp.click();
        return;
      }
      const res = await call("playlist_set_cover", g.pid, null);
      if (res && res.cancelled) return;
      if (!res || !res.ok) return toast((res && res.error) || "No pude cambiar la portada.", true);
      await refreshCollections();
      toast("Portada de la playlist actualizada.");
    };
    const rst = $("#detail-cover-reset");
    if (rst) rst.onclick = async () => {
      const res = await call("playlist_clear_cover", g.pid);
      if (res && res.ok) { await refreshCollections(); toast("Portada automática restaurada."); }
    };
  }
  if (g.smart && !g.builtin) { $("#detail-edit").onclick = () => openSmartEditor(g.def); $("#detail-delete").onclick = () => deleteSmart(g); }
}

async function checkPlaylistUpdates(groupName) {
  toast("Buscando canciones nuevas en Spotify…");
  const r = await call("playlist_check_updates", groupName);
  if (!r || !r.ok) return toast((r && r.error) || "No pude revisar esta playlist.", true);
  if (!r.new_count) return toast("Esta playlist ya tiene todas las canciones descargadas.");
  const ok = await confirmDialog({
    title: `${plural(r.new_count, "canción nueva", "canciones nuevas")} en «${r.title || groupName}»`,
    text: `Se descargarán ${plural(r.new_count, "pista nueva", "pistas nuevas")} al final de la playlist.`,
    ok: `Descargar ${r.new_count}`,
  });
  if (!ok) return;
  const start = await call("start_download", (r.items || []).map(i => i.key), r.view);
  if (!start || !start.ok) return toast((start && start.error) || "No se pudo empezar la descarga.", true);
  toast(`Descargando ${plural(r.new_count, "canción nueva", "canciones nuevas")} en segundo plano…`);
}

/* ---------- likes and your playlists ---------- */
const ICON_PLUS = '<svg viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>';

async function loadCollections() {
  const state = await call("collections_get");
  if (!state || state.error) return;
  L.liked = new Set(Array.isArray(state.liked) ? state.liked : []);
  L.mine = Array.isArray(state.playlists) ? state.playlists : [];
  L.smart = Array.isArray(state.smart) ? state.smart : [];
  L.sources = state.sources && typeof state.sources === "object" ? state.sources : {};
  if (typeof P !== "undefined") P.colVer = (P.colVer || 0) + 1;
}

async function refreshCollections() {
  await loadCollections();
  renderLibrary();
  render();                                    // the heart of the bar
}

/* Hearts: the program side decides what changes (a song kept as two files is liked in both). */
async function toggleLike(id, button) {
  if (window.haptic) window.haptic("confirm");
  const result = await call("like_toggle", id);
  if (!result || !result.ok) return toast((result && result.error) || "No pude cambiarlo.", true);
  await refreshCollections();
  if (window.NativePlayer && typeof window.NativePlayer.setLiked === "function" && current() && current().id === id) {
    window.NativePlayer.setLiked(!!result.liked);
  }
  toast(result.liked ? "Añadida a Me gusta." : "Quitada de Me gusta.");
  if (result.liked && !reduced()) [$(`.lib-row[data-id="${CSS.escape(id)}"] .heart`), current() && current().id === id ? $("#pl-like") : null].forEach(el => {
    if (el) el.animate([{ transform: "scale(1)" }, { transform: "scale(1.45)" }, { transform: "scale(1)" }], { duration: 380, easing: "cubic-bezier(.23, 1, .32, 1)" });
  });
}

function openPlaylistMenu(x, y, ids) {
  const items = L.mine.map(p => ({ label: p.name, icon: ICON_PLAYLIST, run: () => addToPlaylist(p.id, ids) }));
  if (items.length) items.push({ sep: true });
  items.push({ label: "Nueva playlist…", icon: ICON_PLUS, run: () => newPlaylist(ids) });
  openMenu(x, y, items);
}

async function addToPlaylist(playlistId, ids) {
  const playlist = L.mine.find(p => p.id === playlistId);
  const result = await call("playlist_add", playlistId, ids);
  if (!result || !result.ok) return toast((result && result.error) || "No pude añadirla.", true);
  await refreshCollections();
  toast(ids.length === 1 ? `Añadida a «${playlist ? playlist.name : "la playlist"}».` : `${ids.length} canciones añadidas a «${playlist ? playlist.name : "la playlist"}».`);
}

async function newPlaylist(ids = []) {
  const name = await confirmDialog({ title: "Nueva playlist", ok: "Crear", input: { value: "" } });
  if (name === null) return;
  if (!name) return toast("Ponle un nombre a la playlist.", true);
  const result = await call("playlist_create", name, ids);
  if (!result || !result.ok) return toast((result && result.error) || "No pude crear la playlist.", true);
  await refreshCollections();
  toast(ids.length ? `Playlist «${name}» creada con ${plural(ids.length, "canción", "canciones")}.` : `Playlist «${name}» creada.`, false,
        { label: "Abrir", run: () => { L.tab = "playlists"; L.open = "mine:" + result.id; P.q = ""; $("#lib-q").value = ""; show("library"); renderLibrary(); } });
}

async function removeFromPlaylist(playlistId, ids) {
  for (const id of ids) await call("playlist_remove", playlistId, id);
  await refreshCollections();
  toast(ids.length === 1 ? "Quitada de la playlist." : `${ids.length} canciones quitadas de la playlist.`);
}

async function renamePlaylist(group) {
  const name = await confirmDialog({ title: "Cambiar el nombre", ok: "Guardar", input: { value: group.title } });
  if (name === null || name === group.title) return;
  const result = await call("playlist_rename", group.pid, name);
  if (!result.ok) return toast(result.error || "No pude cambiar el nombre.", true);
  await refreshCollections();
}

async function deletePlaylist(group) {
  const ok = await confirmDialog({ title: "¿Eliminar la playlist?", text: `«${group.title}» desaparece, pero sus canciones se quedan en tu biblioteca.`, ok: "Eliminar playlist", danger: true });
  if (!ok) return;
  const result = await call("playlist_delete", group.pid);
  if (!result.ok) return toast(result.error || "No pude eliminarla.", true);
  L.open = null;
  await refreshCollections();
}
