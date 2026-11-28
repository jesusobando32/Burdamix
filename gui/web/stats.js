/* Listening statistics. The player reports a listen after 30 seconds or half of the song (this file counts the time actually heard, so
   pausing or skipping around does not inflate it); the backend keeps them; this screen shows the summary of a week, a month, a year or all. */
const ST = { period: "week", asking: 0 };
const LISTEN = { id: "", seconds: 0, counted: false, last: 0 };

/* ---------- counting what is heard ---------- */
function resetListening() { LISTEN.id = ""; LISTEN.seconds = 0; LISTEN.counted = false; LISTEN.last = 0; }

function countListening(el) {
  const track = current(), now = Date.now();
  if (!track) { resetListening(); return; }
  if (LISTEN.id !== track.id) { resetListening(); LISTEN.id = track.id; }
  const dt = LISTEN.last ? Math.min((now - LISTEN.last) / 1000, 1.5) : 0;    // a gap (the window was asleep) is not listening
  LISTEN.last = now;
  const active = typeof isPlaying === "function" ? isPlaying() : (el && !el.paused);
  if (!active || LISTEN.counted) return;
  LISTEN.seconds += dt;
  const dur = typeof durationSec === "function" ? durationSec() : (el && isFinite(el.duration) ? el.duration : 60);
  const need = Math.min(30, Math.max(5, (dur > 0 ? dur : 60) / 2));
  if (LISTEN.seconds >= need) { LISTEN.counted = true; call("stats_play", track.id, Math.round(LISTEN.seconds)); }
}

/* ---------- the screen ---------- */
const PERIODS = [["week", "Semana"], ["month", "Mes"], ["year", "Año"], ["all", "Siempre"]];

function wireStats() {
  const seg = $("#st-periods");
  seg.addEventListener("click", ev => {
    const b = ev.target.closest("[data-p]");
    if (b && b.dataset.p !== ST.period) { ST.period = b.dataset.p; loadStats(); }
  });
  const wrapBtn = $("#st-wrapped-btn");
  if (wrapBtn) wrapBtn.onclick = () => openWrappedDialog();
}

async function openWrappedDialog(initialPeriod) {
  const dlg = $("#wrapped-dialog");
  if (!dlg) return;
  const p = initialPeriod || (ST.period === "year" ? "year" : "month");
  const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#b5ef4a";
  dlg.innerHTML = `<div class="dialog-card tools-modal-card">
    <h3>Tarjeta de resumen</h3>
    <div class="btn-row" style="margin:6px 0">
      <button class="btn small-btn${p === "month" ? " primary" : ""}" id="wr-month" type="button">Este mes</button>
      <button class="btn small-btn${p === "year" ? " primary" : ""}" id="wr-year" type="button">Este año</button>
    </div>
    <p class="muted small" id="wr-status">Generando tarjeta 1080×1350…</p>
    <img id="wr-img" class="wrapped-card-preview hidden" alt="Tarjeta de resumen">
    <div class="btn-row"><button class="btn primary" id="wr-save" type="button" disabled>${onAndroid() ? "Compartir / guardar" : "Guardar PNG…"}</button><button class="btn" id="wr-close" type="button">Cerrar</button></div>
  </div>`;
  dlg.classList.remove("hidden");
  $("#wr-close").onclick = () => dlg.classList.add("hidden");
  dlg.onclick = ev => { if (ev.target === dlg) dlg.classList.add("hidden"); };
  $("#wr-month").onclick = () => openWrappedDialog("month");
  $("#wr-year").onclick = () => openWrappedDialog("year");
  const res = await call("stats_wrapped_preview", p, accent);
  if (res && res.ok && res.data_uri) {
    $("#wr-img").src = res.data_uri;
    $("#wr-img").classList.remove("hidden");
    $("#wr-status").textContent = p === "year" ? "Resumen anual listo (1080×1350)" : "Resumen mensual listo (1080×1350)";
    $("#wr-save").disabled = false;
  } else {
    $("#wr-status").textContent = "No pude generar la tarjeta.";
  }
  $("#wr-save").onclick = async () => {
    const out = await call("stats_wrapped_card", p, accent);
    if (!out || out.cancelled) return;
    if (out.ok && out.path && onAndroid() && window.BurdamixAndroid && typeof window.BurdamixAndroid.shareFile === "function") {
      window.BurdamixAndroid.shareFile(out.path, "image/png", "Resumen Burdamix");
      return;
    }
    toast(out && out.ok ? "Tarjeta guardada." : "No pude guardar la tarjeta.", !(out && out.ok));
  };
}

async function loadStats() {
  const seg = $("#st-periods");
  $$("button", seg).forEach(b => { b.classList.toggle("on", b.dataset.p === ST.period); b.setAttribute("aria-pressed", b.dataset.p === ST.period); });
  requestAnimationFrame(() => placeInd($(".seg-ind", seg), $("button.on", seg), false));
  const ask = ++ST.asking;
  let data;
  try { data = await call("stats_summary", ST.period); } catch (e) { data = null; }
  if (ask !== ST.asking) return;
  paintStats(data);
}

const hoursText = seconds => {
  const h = Math.floor(seconds / 3600), m = Math.round(seconds % 3600 / 60);
  return h ? `${h} h ${m} min` : seconds ? `${Math.max(1, m)} min` : "0 min";
};

function paintStats(d) {
  const body = $("#st-body");
  if (!d) { body.innerHTML = '<div class="panel bad"><div class="panel-body"><h3>No pude leer las estadísticas</h3><p class="muted">Cierra y abre la ventana e inténtalo otra vez.</p></div></div>'; return; }
  if (!d.plays) {
    body.innerHTML = `<div class="panel"><div class="panel-ic">${ICONS.search}</div><div class="panel-body"><h3>${ST.period === "all" ? "Todavía no hay escuchas" : "Nada escuchado en este periodo"}</h3>
      <p class="muted">Lo que escuches en la Biblioteca se cuenta aquí. Una canción cuenta cuando la oyes 30 segundos o la mitad. Todo se queda en este dispositivo.</p></div></div>`;
    return;
  }
  const top = d.artists[0];
  const tiles = [["Escuchas", String(d.plays)], ["Tiempo", hoursText(d.seconds)], ["Racha", d.streak ? plural(d.streak, "día", "días") : "—"], ["Artista del periodo", top ? top.artist : "—"]];
  const max = Math.max(1, ...d.series.map(b => b.minutes));
  const dense = d.series.length > 14;
  const bars = d.series.map(b => `<div class="st-bar${b.minutes ? "" : " none"}" title="${esc(b.label)} · ${b.minutes ? hoursText(b.minutes * 60) : "nada"}">
      <i style="height:${Math.max(b.minutes ? 4 : 2, b.minutes / max * 100)}%"></i><span${dense ? ' class="thin"' : ""}>${esc(b.label)}</span></div>`).join("");
  const list = (title, rows, line, play) => `<section class="st-list"><h3>${title}</h3>${rows.length ? "<ol>" + rows.map((r, i) => `<li${play && play(r) ? ` data-id="${esc(play(r))}" tabindex="0" role="button"` : ""}>
      <span class="st-n">${i + 1}</span><span class="st-name">${line(r)}</span><span class="st-c">${plural(r.plays, "vez", "veces")}</span></li>`).join("") + "</ol>" : '<p class="muted small">Sin datos.</p>'}</section>`;
  body.innerHTML = `<div class="st-tiles">${tiles.map(([k, v]) => `<div class="st-tile"><span class="muted small">${k}</span><b>${esc(v)}</b></div>`).join("")}</div>
    <section class="st-chart" aria-label="Minutos escuchados"><h3>Minutos escuchados</h3><div class="st-bars${dense ? " dense" : ""}" role="img" aria-label="${esc(`${hoursText(d.seconds)} en total`)}">${bars}</div></section>
    <div class="st-lists">
      ${list("Canciones más escuchadas", d.songs, r => `<b>${esc(r.title)}</b><small class="muted">${esc(r.artist)}</small>`, r => r.id)}
      ${list("Artistas", d.artists, r => `<b>${esc(r.artist)}</b><small class="muted">${esc(hoursText(r.seconds))}</small>`)}
      ${list("Álbumes", d.albums, r => `<b>${esc(r.album)}</b><small class="muted">${esc(r.artist)}</small>`)}
    </div>`;
  // the library may not have been opened yet in this run: load it first, then play
  const play = async el => { const id = el.dataset.id; if (!id) return; if (!P.byId.has(id)) await loadLibrary(); if (P.byId.has(id)) playList([id]); };
  $$(".st-list li[data-id]", body).forEach(li => { li.onclick = () => play(li); li.onkeydown = ev => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); play(li); } }; });
}
