"use strict";
/* Player: the library view, the bar that stays at the bottom, the equalizer and the crossfade.
   Uses the helpers of app.js ($, $$, esc, fmt, call, toast, show); the program side is Api.library_list / get_player / save_player.
   Audio graph: two decks (so that two songs can overlap) -> preamp -> 10 filters -> analyser -> volume -> speakers. */

const EQ_FREQS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000];
const EQ_LABELS = ["31", "62", "125", "250", "500", "1k", "2k", "4k", "8k", "16k"];
const EQ_RANGE = 12;
/* Starting points: the blogs that publish "best settings" disagree with each other, so these are moderate curves
   (nothing beyond +5.5 dB) in the spirit of the classic desktop-player presets. The preamp lowers the level by
   the biggest boost, so a preset never clips. */
const EQ_PRESETS = [
  { id: "flat", name: "Plano", bands: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0] },
  { id: "bass", name: "Bajos", bands: [5, 4.5, 3.5, 2, .5, 0, 0, 0, 0, 0] },
  { id: "treble", name: "Agudos", bands: [0, 0, 0, 0, 0, 1, 2.5, 4, 5, 5.5] },
  { id: "pop", name: "Pop", bands: [-1.5, -.5, 1, 2.5, 3.5, 3, 1.5, 0, -.5, -1] },
  { id: "rock", name: "Rock", bands: [4, 3, 2, .5, -1, -.5, 1.5, 3, 4, 4.5] },
  { id: "hiphop", name: "Hip-hop y reggaetón", bands: [5, 5, 3.5, 1, -2, -1, .5, 1.5, 2, 2] },
  { id: "electronic", name: "Electrónica", bands: [4.5, 4, 2, 0, -1, -1.5, 0, 2, 4, 4.5] },
  { id: "jazz", name: "Jazz", bands: [3, 2, 1, 1.5, -1.5, -1.5, 0, 1, 2, 3] },
  { id: "classical", name: "Clásica", bands: [2, 1.5, 1, .5, 0, 0, 0, .5, 1.5, 2] },
  { id: "acoustic", name: "Acústica", bands: [2, 2, 1.5, .5, .5, 1, 1.5, 2, 2, 1.5] },
  { id: "vocal", name: "Voz", bands: [-2, -1.5, -1, .5, 2, 3, 3, 2, .5, 0] },
  { id: "loudness", name: "Volumen bajo", bands: [4.5, 3.5, 1, 0, -1, -.5, 0, 1.5, 3.5, 4.5] },
];
const FLAT = EQ_PRESETS[0].bands;
const MAX_CUSTOM = 8, MIN_CUSTOM = 3, MAX_SAVED_QUEUE = 2000;
const QUEUE_PAGE = 100, NATIVE_QUEUE_BEFORE = 10, NATIVE_QUEUE_AHEAD = 100;
const QUICK_FADE = .35;     // seconds: when the user skips by hand
const TICK = 250;
const TICK_BG = 1200;
const MAX_RECENT = 30;
const LIB_FRESH_MS = 15000;
const libFreshMs = () => (typeof document !== "undefined" && document.documentElement.classList.contains("android") ? 120000 : LIB_FRESH_MS);
const SAVE_INTERVAL_MS = 15000;
const COLLATOR = new Intl.Collator(undefined, { sensitivity: "base" });

const MAX_SEEN = 5000;
const P = {
  tracks: [], tracksVer: 0, colVer: 0, visCache: null, baseSortCache: null, libLoadedAt: 0, libDirty: false, libPromise: null, libRescanQueued: false,
  byId: new Map(), queue: [], original: null, pos: -1,
  shuffle: false, repeat: "off", volume: .8, muted: false, xf: 0,
  eq: { on: true, bands: [...FLAT], preset: "flat" },
  custom: [1, 2, 3].map(n => ({ id: "c" + n, name: "Personalizado " + n, bands: [...FLAT] })),
  seen: new Map(), q: "", sort: "artist", pulseOn: true, discId: "", swapToken: 0, armAngle: null, armLifted: true, armBusy: false, ready: false, dragging: false, errors: 0,
  ctx: null, decks: [], active: 0, pre: null, normGain: null, filters: [], analyser: null, master: null,
  fading: null, timer: 0, tickMs: 0, saveTimer: 0, lastSaved: 0, lastSnapJson: "", accent: "", bars: 0, wired: false,
  libVirtual: null, qVirtual: null, qLimit: QUEUE_PAGE, qScrollHandler: null, nativeQueueMap: [], preloadedUrl: "", history: [], prevTrackId: "",
  _lastCur: "", _lastDur: "", _lastPct: "",
  normalize: false, haptics: true, normCache: new Map(),
  eqAutoDevice: true, eqByDevice: {}, outputDevice: { id: "default", label: "Salida predeterminada", kind: "speaker" }, sinkId: "",
  remotePeer: null, connectPollTimer: 0, remoteStateTimer: 0,
  nativeState: { has: false, id: "", pos: -1, playing: false, positionMs: 0, durationMs: 0, updatedAt: 0 },
  recent: [],      // the ids of the songs played last, newest first (the start page of the phone layout shows them)
};

const usingNative = () => !!window.NativePlayer;
const reduced = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const trackOf = id => P.byId.get(id) || P.seen.get(id) || null;
const current = () => trackOf(P.queue[P.pos]);
const deck = () => P.decks[P.active];
const isPlaying = () => usingNative() ? !!P.nativeState.playing : !!(P.decks.length && !deck().el.paused);
const durationSec = () => {
  const t = current();
  if (usingNative()) {
    const ms = P.nativeState.durationMs || 0;
    return ms > 0 ? ms / 1000 : ((t && t.duration) || 0);
  }
  const el = P.decks.length ? deck().el : null;
  return el && isFinite(el.duration) && el.duration > 0 ? el.duration : ((t && t.duration) || 0);
};
const currentTimeSec = () => {
  if (usingNative()) {
    const s = P.nativeState;
    const base = (s.positionMs || 0) / 1000;
    const extra = s.playing && s.updatedAt ? Math.min(0.45, Math.max(0, (Date.now() - s.updatedAt) / 1000)) : 0;
    const dur = durationSec();
    return dur > 0 ? Math.min(dur, base + extra) : base + extra;
  }
  return P.decks.length ? (deck().el.currentTime || 0) : 0;
};
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

/* ---------- audio graph ---------- */
function buildAudio() {
  if (P.ctx) return;
  const Ctx = window.AudioContext || window.webkitAudioContext;
  // "playback": bigger audio buffers. The default ("interactive") is tuned for games and risks cuts on a phone that is busy;
  // for music a few tens of milliseconds more delay (an EQ slider answers a hair later) cost nothing.
  try { P.ctx = new Ctx({ latencyHint: "playback" }); } catch (e) { P.ctx = new Ctx(); }
  P.pre = P.ctx.createGain();
  P.normGain = P.ctx.createGain();
  P.filters = EQ_FREQS.map((f, i) => {
    const node = P.ctx.createBiquadFilter();
    node.type = i === 0 ? "lowshelf" : i === EQ_FREQS.length - 1 ? "highshelf" : "peaking";
    node.frequency.value = f; node.Q.value = 1.4;
    return node;
  });
  // 512 samples = bands of ~94 Hz (the bass gets its own bands); the default range tops out at -30 dB, where loud music's bass
  // saturates and every hit looks the same
  P.analyser = P.ctx.createAnalyser(); P.analyser.fftSize = 512; P.analyser.smoothingTimeConstant = .6;
  P.analyser.minDecibels = -90; P.analyser.maxDecibels = -8;
  P.master = P.ctx.createGain();
  P.decks = [0, 1].map(() => {
    const el = new Audio();
    el.crossOrigin = "anonymous"; el.preload = "auto";
    const gain = P.ctx.createGain();
    P.ctx.createMediaElementSource(el).connect(gain);
    gain.connect(P.pre);
    const d = { el, gain };
    el.addEventListener("ended", () => { if (d === deck()) { resetListening(); advance(true); } });
    el.addEventListener("error", () => { if (d === deck() && el.getAttribute("src")) onBroken(); });
    el.addEventListener("play", () => { if (d === deck()) { render(); syncMediaState(); } });
    el.addEventListener("seeked", () => { if (d === deck()) syncMediaState(); });
    el.addEventListener("loadedmetadata", () => { if (d === deck()) syncMediaState(); });
    el.addEventListener("playing", () => { if (d === deck()) P.errors = 0; });   // a song that plays ends the run of broken ones
    el.addEventListener("pause", () => { if (d === deck()) { render(); saveSoon(); syncMediaState(); } });
    return d;
  });
  P.decks[1].gain.gain.value = 0;
  [P.pre, P.normGain, ...P.filters, P.analyser, P.master].reduce((a, b) => (a.connect(b), b));
  P.master.connect(P.ctx.destination);
  applyEq(); applyVolume(); applyNormalization(0);
}

function applyNormalization(gainDb = 0) {
  const on = !!P.normalize;
  const clamped = clamp(Number(gainDb) || 0, -12, 6);
  if (usingNative()) {
    if (typeof window.NativePlayer.setNormalization === "function") window.NativePlayer.setNormalization(on, clamped);
    return;
  }
  if (!P.normGain || !P.ctx) return;
  const linear = on ? Math.pow(10, clamped / 20) : 1;
  try { P.normGain.gain.setTargetAtTime(linear, P.ctx.currentTime, 0.06); } catch (e) { P.normGain.gain.value = linear; }
}

async function syncTrackLoudness(track) {
  if (!P.normalize || !track) {
    applyNormalization(0);
    return;
  }
  if (P.normCache.has(track.id)) {
    applyNormalization(P.normCache.get(track.id));
    return;
  }
  try {
    const res = await call("track_loudness", track.id);
    if (res && res.ok && typeof res.gain_db === "number") {
      P.normCache.set(track.id, res.gain_db);
      if (current() && current().id === track.id && P.normalize) applyNormalization(res.gain_db);
      return;
    }
  } catch (e) { /* keep unity gain */ }
  applyNormalization(0);
}

function applyEq() {
  if (usingNative()) {
    window.NativePlayer.setEqualizer(P.eq.on, P.eq.bands);
    return;
  }
  if (!P.ctx) return;
  const bands = P.eq.on ? P.eq.bands : FLAT;
  bands.forEach((g, i) => { P.filters[i].gain.value = g; });
  P.pre.gain.value = 10 ** (-Math.max(0, ...bands) / 20);
}

function applyVolume() {
  if (usingNative()) {
    window.NativePlayer.setVolume(P.volume, P.muted, P.fade ?? 1);
    return;
  }
  if (P.master) P.master.gain.value = P.muted ? 0 : P.volume * P.volume * (P.fade ?? 1);   // P.fade: the sleep timer lowering the volume
}

/* Equal-power fade: the two songs keep a steady loudness while they overlap. */
function fadeGain(node, from, seconds) {
  const g = node.gain, now = P.ctx.currentTime, steps = 48, curve = new Float32Array(steps);
  for (let i = 0; i < steps; i++) { const t = i / (steps - 1); curve[i] = from ? Math.cos(t * Math.PI / 2) : Math.sin(t * Math.PI / 2); }
  g.cancelScheduledValues(now);
  g.setValueAtTime(g.value, now);
  g.setValueCurveAtTime(curve, now + .001, Math.max(.05, seconds));
}

function endFade() {
  if (!P.fading) return;
  clearTimeout(P.fading.timer);
  const old = P.fading.old;
  old.el.pause(); old.el.removeAttribute("src"); old.el.load();
  old.gain.gain.cancelScheduledValues(0); old.gain.gain.value = 0;
  P.fading = null;
}

function nativeWindowSlice(centerPos = P.pos) {
  if (!P.queue.length || centerPos < 0) {
    P.nativeQueueMap = [];
    return { ids: [], localPos: -1 };
  }
  const map = [];
  if (P.queue.length <= NATIVE_QUEUE_BEFORE + NATIVE_QUEUE_AHEAD) {
    for (let i = 0; i < P.queue.length; i++) map.push(i);
  } else {
    const winStart = Math.max(0, centerPos - NATIVE_QUEUE_BEFORE);
    const winEnd = Math.min(P.queue.length, centerPos + NATIVE_QUEUE_AHEAD);
    for (let i = winStart; i < winEnd; i++) map.push(i);
    if (P.repeat === "all" && winEnd === P.queue.length && winStart > 0) {
      const wrapCap = Math.min(10, winStart);
      for (let i = 0; i < wrapCap; i++) map.push(i);
    }
  }
  P.nativeQueueMap = map;
  return { ids: map.map(i => P.queue[i]), localPos: map.indexOf(centerPos) };
}

function loadNativeWindow(autoPlay = true, startPosMs = 0) {
  const { ids, localPos } = nativeWindowSlice(P.pos);
  window.NativePlayer.loadQueue(ids, localPos, autoPlay, startPosMs, P.shuffle, P.repeat);
}

function syncNativeWindow() {
  const { ids, localPos } = nativeWindowSlice(P.pos);
  window.NativePlayer.updateOrder(ids, localPos);
}

function maybeReplenishNativeWindow() {
  if (!usingNative() || P.queue.length <= NATIVE_QUEUE_BEFORE + NATIVE_QUEUE_AHEAD || !P.nativeQueueMap.length) return;
  const localIdx = P.nativeQueueMap.indexOf(P.pos);
  if (localIdx < 0) { syncNativeWindow(); return; }
  const tailIdx = P.nativeQueueMap[P.nativeQueueMap.length - 1];
  if (localIdx >= Math.floor(P.nativeQueueMap.length * 0.8) && (tailIdx < P.queue.length - 1 || P.repeat === "all")) {
    syncNativeWindow();
  } else if (localIdx <= 2 && P.nativeQueueMap[0] > 0) {
    syncNativeWindow();
  }
}

/* ---------- playing ---------- */
function cueTrack(track, atTime = 0) {
  if (usingNative()) {
    loadNativeWindow(false, Math.max(0, Math.round((atTime || 0) * 1000)));
    window.NativePlayer.setVolume(P.volume, P.muted, P.fade ?? 1);
    window.NativePlayer.setCrossfade(P.xf);
    window.NativePlayer.setEqualizer(P.eq.on, P.eq.bands);
    return;
  }
  buildAudio();
  endFade();
  const d = deck();
  d.gain.gain.cancelScheduledValues(0); d.gain.gain.value = 1;
  d.el.src = track.url;
  if (atTime > 0) d.el.addEventListener("loadedmetadata", () => { d.el.currentTime = Math.min(atTime, Math.max(0, d.el.duration - 1)); }, { once: true });
}

async function startTrack(track, seconds = 0) {
  if (usingNative()) {
    const localIdx = P.nativeQueueMap.indexOf(P.pos);
    if (localIdx >= 0) window.NativePlayer.jump(localIdx, Math.max(0, Math.round(seconds || 0)));
    else loadNativeWindow(true, 0);
    trackChanged();
    maybeReplenishNativeWindow();
    return;
  }
  buildAudio();
  try { await P.ctx.resume(); } catch (e) { /* the bar still shows the song */ }
  const old = deck();
  const overlap = seconds > 0 && !old.el.paused && old.el.getAttribute("src");
  endFade();
  const nextDeck = P.decks[1 - P.active];
  const canGaplessSwap = !overlap && P.preloadedUrl === track.url && nextDeck.el.getAttribute("src") === track.url && nextDeck.el.readyState >= 2;
  P.preloadedUrl = "";
  if (overlap) {
    nextDeck.el.src = track.url;
    P.active = 1 - P.active;
    fadeGain(nextDeck.gain, 0, seconds);
    fadeGain(old.gain, 1, seconds);
    P.fading = { old, timer: setTimeout(endFade, seconds * 1000 + 80) };
    nextDeck.el.play().catch(onPlayRefused);
  } else if (canGaplessSwap) {
    old.el.pause();
    old.gain.gain.cancelScheduledValues(0); old.gain.gain.value = 0;
    P.active = 1 - P.active;
    nextDeck.gain.gain.cancelScheduledValues(0); nextDeck.gain.gain.value = 1;
    nextDeck.el.play().catch(onPlayRefused);
  } else {
    old.el.pause();
    old.gain.gain.cancelScheduledValues(0); old.gain.gain.value = 1;
    old.el.src = track.url;
    old.el.play().catch(onPlayRefused);
  }
  trackChanged();
}

function preloadNextForGapless() {
  if (usingNative() || P.xf > 0 || P.repeat === "one" || P.fading || !P.decks.length) return;
  const el = deck().el;
  if (!el || el.paused || !isFinite(el.duration) || el.duration <= 0) return;
  const left = el.duration - el.currentTime;
  if (left > 8 || left <= 0.1) return;
  let nextIdx = P.pos + 1;
  if (nextIdx >= P.queue.length) {
    if (P.repeat === "all" && P.queue.length > 1) nextIdx = 0;
    else return;
  }
  const nextTrack = trackOf(P.queue[nextIdx]);
  if (!nextTrack || !nextTrack.url || P.preloadedUrl === nextTrack.url) return;
  const spare = P.decks[1 - P.active];
  spare.gain.gain.cancelScheduledValues(0); spare.gain.gain.value = 0;
  spare.el.src = nextTrack.url;
  spare.el.load();
  P.preloadedUrl = nextTrack.url;
}

function onPlayRefused(error) {
  if (error && ["AbortError", "NotSupportedError"].includes(error.name)) return;   // skipped before it started / a broken file (its own error event reports it)
  toast("No pude reproducir esa canción.", true);
}

function onBroken() {
  const track = current();
  toast(`No pude reproducir «${track ? track.title : "la canción"}». La salto.`, true);
  if (++P.errors > Math.min(P.queue.length, 5)) { P.errors = 0; return; }
  advance(true, true);
}

function hasNext() { return P.pos + 1 < P.queue.length || (P.repeat === "all" && P.queue.length > 0); }

function advance(auto, skipBroken = false) {
  if (P.remotePeer && !auto) { call("connect_command", P.remotePeer.id, "next", {}); setTimeout(pollRemoteStateOnce, 250); return; }
  if (!P.queue.length) return;
  if (usingNative() && !auto) { window.NativePlayer.next(); return; }
  if (auto && SL.mode === "song") {      // the sleep timer waits for this song to end: no crossfade into the next, no next
    const el = deck().el;
    if (el.ended || (isFinite(el.duration) && el.duration - el.currentTime < .8)) finishSleep();
    return;
  }
  if (auto && P.repeat === "one" && !skipBroken) { deck().el.currentTime = 0; deck().el.play().catch(onPlayRefused); return; }
  let next = P.pos + 1;
  if (next >= P.queue.length) {
    if (P.repeat !== "all") {
      if (auto) { P.askedAt = Date.now(); deck().el.pause(); deck().el.currentTime = 0; render(); }
      return;
    }
    next = 0;
  }
  goTo(next, auto ? Math.min(P.xf, Math.max(0, deck().el.duration - deck().el.currentTime)) : QUICK_FADE);
}

function goTo(position, seconds = QUICK_FADE) {
  const track = trackOf(P.queue[position]);
  if (!track) return;
  P.pos = position;
  if (usingNative()) {
    const localIdx = P.nativeQueueMap.indexOf(position);
    if (localIdx >= 0) window.NativePlayer.jump(localIdx, Math.round(seconds || 0));
    else loadNativeWindow(true, 0);
    trackChanged();
    maybeReplenishNativeWindow();
    return;
  }
  startTrack(track, reduced() ? 0 : seconds);
}

function previous() {
  if (P.remotePeer) { call("connect_command", P.remotePeer.id, "prev", {}); setTimeout(pollRemoteStateOnce, 250); return; }
  if (!P.queue.length) return;
  if (usingNative()) { window.NativePlayer.previous(); return; }
  if (deck().el.currentTime > 3 || P.pos <= 0 && P.repeat !== "all") { deck().el.currentTime = 0; return; }
  goTo(P.pos <= 0 ? P.queue.length - 1 : P.pos - 1);
}

function toggle() {
  if (P.remotePeer) { call("connect_command", P.remotePeer.id, "toggle", {}); setTimeout(pollRemoteStateOnce, 250); return; }
  if (!current()) return;
  P.askedAt = Date.now();     // androidmedia.js tells a pause the user asked for from one that Android did (another app took the audio)
  if (usingNative()) {
    const next = !isPlaying();
    P.nativeState.playing = next;
    P.nativeState.updatedAt = Date.now();
    render();
    window.NativePlayer.toggle();
    return;
  }
  buildAudio();
  if (deck().el.paused) {
    if (!deck().el.getAttribute("src")) { cueTrack(current(), P.resume || 0); P.resume = 0; }   // it was unloaded to be tagged
    P.ctx.resume().catch(() => {}); deck().el.play().catch(onPlayRefused);
  }
  else { endFade(); deck().el.pause(); }   // a pause during a crossfade cuts the song that was leaving
}

function seek(seconds) {
  if (P.remotePeer) { call("connect_command", P.remotePeer.id, "seek", { pos: Math.max(0, Number(seconds) || 0) }); setTimeout(pollRemoteStateOnce, 250); return; }
  if (!current()) return;
  const dur = durationSec();
  if (!(dur > 0)) return;
  const target = clamp(seconds, 0, dur);
  if (usingNative()) {
    P.nativeState.positionMs = Math.round(target * 1000);
    P.nativeState.updatedAt = Date.now();
    window.NativePlayer.seek(target);
    paint();
    return;
  }
  deck().el.currentTime = target;
  paint();
}

function setVolume(v) {
  P.volume = clamp(v, 0, 1);
  if (P.volume > 0) P.muted = false;
  if (P.remotePeer) { call("connect_command", P.remotePeer.id, "volume", { volume: P.volume }); paintVolume(); return; }
  applyVolume(); paintVolume(); saveSoon();
}

/* ---------- queue ---------- */
function shuffled(list) {
  const out = [...list];
  for (let i = out.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [out[i], out[j]] = [out[j], out[i]]; }
  return out;
}

function playList(ids, startId) {
  const start = startId || ids[0];
  if (!ids.length) return;
  P.qLimit = QUEUE_PAGE;
  P.original = [...ids];
  if (P.shuffle) { P.queue = [start, ...shuffled(ids.filter(id => id !== start))]; P.pos = 0; }
  else { P.queue = [...ids]; P.pos = Math.max(0, ids.indexOf(start)); }
  if (usingNative()) {
    P.nativeState.id = P.queue[P.pos] || "";
    P.nativeState.pos = P.pos;
    P.nativeState.playing = true;
    P.nativeState.positionMs = 0;
    P.nativeState.updatedAt = Date.now();
    loadNativeWindow(true, 0);
    window.NativePlayer.setVolume(P.volume, P.muted, P.fade ?? 1);
    window.NativePlayer.setCrossfade(P.xf);
    window.NativePlayer.setEqualizer(P.eq.on, P.eq.bands);
    trackChanged();
  } else {
    startTrack(current(), 0);
  }
  renderQueue(); saveSoon();
}

function setShuffle(on) {
  P.shuffle = on;
  P.qLimit = QUEUE_PAGE;
  const id = P.queue[P.pos];
  if (on && P.queue.length) {
    P.original = P.original || [...P.queue];
    P.queue = [id, ...shuffled(P.queue.filter(x => x !== id))]; P.pos = 0;
  } else if (!on && P.original) {
    const kept = P.original.filter(x => trackOf(x));
    if (kept.includes(id)) { P.queue = kept; P.pos = kept.indexOf(id); }
  }
  if (usingNative()) {
    window.NativePlayer.setShuffle(P.shuffle);
    syncNativeWindow();
  }
  render(); renderQueue(); saveSoon();
  if (window.__nativeMedia) window.__nativeMedia();      // the phone's notification shows the shuffle state
}

function cycleRepeat() {
  P.repeat = { off: "all", all: "one", one: "off" }[P.repeat];
  if (usingNative()) window.NativePlayer.setRepeat(P.repeat);
  render(); saveSoon();
}

function enqueue(id, asNext, source) {
  if (!trackOf(id)) return;
  if (!P.queue.length) return playList([id], id);
  P.original = null;
  P.queue.splice(asNext ? P.pos + 1 : P.queue.length, 0, id);
  if (usingNative()) syncNativeWindow();
  flyToQueue(source);
  toast(asNext ? "Sonará a continuación." : "Añadida a la cola.");
  renderQueue(); saveSoon();
}

/* The song's cover leaves its row, curves down and shrinks into the queue button, which then gives a little bump. */
function flyToQueue(source) {
  const target = $("#pl-queue");
  if (!source || reduced() || $("#player").classList.contains("hidden")) return;
  const from = source.getBoundingClientRect(), to = target.getBoundingClientRect();
  const ghost = source.cloneNode(true);
  Object.assign(ghost.style, { position: "fixed", left: from.left + "px", top: from.top + "px", width: from.width + "px", height: from.height + "px",
    margin: 0, zIndex: 40, pointerEvents: "none", borderRadius: "10px", boxShadow: "0 10px 30px rgba(0,0,0,.5)" });
  document.body.append(ghost);
  const dx = to.left + to.width / 2 - (from.left + from.width / 2), dy = to.top + to.height / 2 - (from.top + from.height / 2);
  const fly = ghost.animate([
    { transform: "translate(0, 0) scale(1)", opacity: 1, offset: 0 },
    { transform: `translate(${dx * .35}px, ${dy * .1 - 40}px) scale(1.12) rotate(-6deg)`, opacity: 1, offset: .35 },
    { transform: `translate(${dx}px, ${dy}px) scale(.3) rotate(8deg)`, opacity: .35, offset: 1 },
  ], { duration: 650, easing: "cubic-bezier(.45, 0, .55, 1)", fill: "forwards" });
  fly.onfinish = () => {
    ghost.remove();
    target.animate([{ transform: "scale(1)" }, { transform: "scale(1.35)" }, { transform: "scale(1)" }], { duration: 360, easing: "cubic-bezier(.23, 1, .32, 1)" });
  };
}

function removeFromQueue(index) {
  const wasCurrent = index === P.pos, wasPlaying = isPlaying();
  P.original = null;
  P.queue.splice(index, 1);
  if (index < P.pos) P.pos--;
  if (!P.queue.length) {
    P.pos = -1;
    P.qLimit = QUEUE_PAGE;
    P.nativeQueueMap = [];
    if (usingNative()) window.NativePlayer.loadQueue([], -1, false, 0, P.shuffle, P.repeat);
    else if (P.decks.length) { P.askedAt = Date.now(); deck().el.pause(); deck().el.removeAttribute("src"); deck().el.load(); }
  } else if (wasCurrent) {
    if (P.pos >= P.queue.length) P.pos = P.queue.length - 1;   // it was the last one: the new last one is cued, not played
    else if (wasPlaying) {
      if (usingNative()) loadNativeWindow(true, 0);
      else startTrack(current(), QUICK_FADE);
      return renderQueue(), saveSoon();
    }
    if (!wasPlaying || index >= P.queue.length) {
      if (!usingNative() && P.decks.length) { P.askedAt = Date.now(); deck().el.pause(); }
      cueTrack(current());
    }
  } else if (usingNative()) {
    syncNativeWindow();
  }
  trackChanged(); renderQueue(); saveSoon();
}

function moveInQueue(from, to) {
  if (from === to || from < 0 || to < 0 || from >= P.queue.length || to >= P.queue.length) return;
  const id = P.queue[P.pos];
  P.original = null;
  const [moved] = P.queue.splice(from, 1);
  P.queue.splice(to, 0, moved);
  P.pos = P.queue.indexOf(id);
  if (usingNative()) syncNativeWindow();
  if (window.haptic) window.haptic("confirm");
  renderQueue(); saveSoon();
}

function clearQueue() {
  const id = P.queue[P.pos];
  P.original = null;
  P.qLimit = QUEUE_PAGE;
  P.queue = id ? [id] : []; P.pos = id ? 0 : -1;
  if (usingNative()) syncNativeWindow();
  renderQueue(); saveSoon();
}

/* ---------- the bar ---------- */
/* A song without a cover gets a gradient whose hue comes from its name, so the same song always looks the same. */
function hueOf(track) {
  let h = 0;
  for (const c of `${track.artist}|${track.title}`) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}

function coverHTML(track) {
  return track.cover_url ? `<img src="${esc(track.cover_url)}" alt="" loading="lazy" decoding="async">` : "";
}

function noteRecent(track) {
  P.recent = [track.id, ...P.recent.filter(id => id !== track.id)].slice(0, MAX_RECENT);
}

function trackChanged() {
  const track = current();
  const nextId = track ? track.id : "";
  if (P.prevTrackId && P.prevTrackId !== nextId && trackOf(P.prevTrackId)) {
    P.history = [P.prevTrackId, ...P.history.filter(id => id !== P.prevTrackId)].slice(0, 40);
  }
  P.prevTrackId = nextId;
  if (track) {
    P.seen.set(track.id, track);
    if (P.seen.size > MAX_SEEN) P.seen.delete(P.seen.keys().next().value);
    noteRecent(track);
  }
  if (!track) extractAccent({});
  paintCover(track);
  render();
  paintLibraryMarks();
  renderQueue();
  setMediaSession(track);
  lyricsTrackChanged();
  resetListening();
  if (track) {
    extractAccent(track);
    if (usingNative() && typeof window.NativePlayer.setLiked === "function") {
      window.NativePlayer.setLiked(L.liked.has(track.id));
    }
    syncTrackLoudness(track);
  } else {
    applyNormalization(0);
  }
  saveSoon(true);
}

function render() {
  const track = current(), playing = isPlaying();
  $("#player").classList.toggle("hidden", !track);
  $("#app").classList.toggle("has-player", !!track);
  document.body.classList.toggle("has-player", !!track);   // the toasts rise above the bar
  $("#player").classList.toggle("is-playing", playing);
  $("#app").classList.toggle("audio-on", playing);   // the vinyl and the little bars move only while it sounds
  if (!track) return paintArm();
  $("#pl-title").textContent = track.title;
  $("#pl-artist").textContent = track.artist || "Artista desconocido";
  const liked = L.liked.has(track.id);
  $("#pl-like").classList.toggle("on", liked); $("#pl-like").setAttribute("aria-pressed", liked);
  $("#pl-like").title = liked ? "Quitar de Me gusta" : "Me gusta";
  $("#pl-play").setAttribute("aria-label", playing ? "Pausa" : "Reproducir");
  $("#pl-play").title = playing ? "Pausa" : "Reproducir";
  $("#pl-shuffle").setAttribute("aria-pressed", P.shuffle);
  $("#pl-repeat").setAttribute("aria-pressed", P.repeat !== "off");
  $("#pl-repeat").dataset.mode = P.repeat;
  $("#pl-repeat").title = { off: "Repetir: no", all: "Repetir toda la cola", one: "Repetir esta canción" }[P.repeat];
  paintVolume();
  paint();
  syncTickTimer();
  if (typeof syncLyricsTimer === "function") syncLyricsTimer();
  loopSpectrum();   // also paused: the bars sink to a flat line (or draw it the first time)
}

function paintCover(track) {
  const img = $("#pl-cover"), disc = $("#vinyl-cover"), has = !!(track && track.cover_url);
  $("#pl-initial").textContent = track ? firstGrapheme(track.title, "♪") : "♪";
  $(".pl-cover").classList.toggle("ph", !has);
  if (track) $(".pl-cover").style.setProperty("--h", hueOf(track));
  const paintDisc = () => {
    if (has) { disc.src = track.cover_url; disc.hidden = false; }
    else { disc.hidden = true; disc.removeAttribute("src"); }
  };
  if (has) { img.src = track.cover_url; img.hidden = false; }
  else { img.hidden = true; img.removeAttribute("src"); }
  const id = track ? track.id : "";
  if (id !== P.discId) { const first = !P.discId; P.discId = id; swapVinyl(paintDisc, first); }
  else paintDisc();
}

/* Changing song changes the record, as on a turntable: the one on the platter lifts off to the side and fades, the new one
   (its label is the new cover) drops in from above and settles, turning all the while. The turning is the css animation on
   `transform`; these use the separate `translate`, `scale` and `opacity` properties, so the two do not fight. */
async function swapVinyl(apply, first) {
  const disc = $("#vinyl");
  const token = ++P.swapToken;
  disc.getAnimations().forEach(a => { if (a.id === "swap") a.cancel(); });
  const opacity = parseFloat(getComputedStyle(disc).opacity);
  if (reduced() || getComputedStyle(disc).display === "none" || opacity < .05) {   // not on screen: just change it
    apply(); P.armBusy = false; paintArm();
    return;
  }
  const run = (keyframes, options) => { const a = disc.animate(keyframes, { id: "swap", ...options }); return a.finished.catch(() => {}); };
  // The needle goes first: it lifts and swings clear of the record, then the record goes and the next one comes.
  if (first) { P.armBusy = true; setArm(ARM.rest, 0, true); }
  else {
    await armAway();
    if (token !== P.swapToken) return;
    await run([{ translate: "0 0", scale: "1", opacity }, { translate: "90px -46px", scale: ".9", opacity: 0 }],
              { duration: 340, easing: "cubic-bezier(.5, 0, .9, .45)", fill: "forwards" });
    if (token !== P.swapToken) return;
  }
  apply();
  disc.getAnimations().forEach(a => { if (a.id === "swap") a.cancel(); });
  await run([{ translate: "-30px -80px", scale: "1.08", opacity: 0 }, { translate: "0 0", scale: "1", opacity, offset: .7 }, { translate: "0 0", scale: "1", opacity }],
            { duration: 620, easing: "cubic-bezier(.23, 1, .32, 1)", fill: "backwards" });
  if (token === P.swapToken) await armBack();      // ...and the needle comes down on the new record, where the song is
}

/* ---------- the tonearm ---------- */
const ARM = { out: 153, inn: 121.8, rest: 170, lift: 3 };    // degrees: needle on the outer groove, on the inner one, clear of the record
const ARM_EASE = "cubic-bezier(.4, 0, .2, 1)";
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

const armShown = () => !document.documentElement.classList.contains("android");     // the phone has no needle (mobile.css hides it)

function setArm(angle, ms, lifted, ease = "linear") {
  if (!armShown()) return;
  const arm = $(".ta-arm");
  P.armAngle = angle; P.armLifted = lifted;
  arm.style.transition = reduced() || !ms ? "none" : `rotate ${ms}ms ${ease}`;
  arm.style.rotate = angle + "deg";
  $("#tonearm").classList.toggle("lifted", lifted);
}

/* Where the needle belongs now: along the record as far as the song has gone (a little lifted while paused); with nothing
   loaded it rests clear of the record. */
function armPlace() {
  const track = current();
  if (!track || (!usingNative() && !P.decks.length)) return { angle: ARM.rest, lifted: true };
  const dur = durationSec(), cur = currentTimeSec();
  const base = ARM.out - (ARM.out - ARM.inn) * clamp(dur ? cur / dur : 0, 0, 1);
  return !isPlaying() ? { angle: base + ARM.lift, lifted: true } : { angle: base, lifted: false };
}

/* Called on every tick: the needle follows the playing time in small steps; when the time jumps (the bar is dragged, a seek) or
   it lifts or lands (pause, play), it glides there instead of snapping. */
function paintArm() {
  if (P.armBusy || !armShown()) return;
  const { angle, lifted } = armPlace();
  const jump = Math.abs(angle - (P.armAngle ?? angle)) > 1.2, toggled = lifted !== P.armLifted;
  if (angle === P.armAngle && !toggled) return;
  setArm(angle, jump ? 700 : toggled ? 450 : 220, lifted, jump || toggled ? ARM_EASE : "linear");
}

async function armAway() {
  if (!armShown()) return;
  P.armBusy = true;
  setArm(ARM.rest, 380, true, ARM_EASE);
  await wait(380);
}

async function armBack() {
  if (!armShown()) return;
  const { angle, lifted } = armPlace();
  P.armAngle = null;
  setArm(angle, 620, lifted, ARM_EASE);
  await wait(620);
  P.armBusy = false;
  paintArm();
}

function syncTickTimer() {
  const playing = isPlaying();
  const wanted = !playing ? 0 : document.hidden ? TICK_BG : TICK;
  if (wanted === P.tickMs) return;
  clearInterval(P.timer);
  P.timer = 0;
  P.tickMs = wanted;
  if (wanted > 0) P.timer = setInterval(tick, wanted);
}

function paint() {
  const track = current();
  if (!track || (!usingNative() && !P.decks.length)) return;
  const dur = durationSec(), cur = currentTimeSec();
  const bar = $("#pl-progress");
  const durStr = String(dur || 1);
  if (bar.max !== durStr) bar.max = durStr;
  if (!P.dragging) bar.value = String(Math.min(cur, dur || 1));
  const shown = P.dragging ? +bar.value : cur;
  const pct = dur ? (Math.round(shown / dur * 1000) / 10) + "%" : "0%";
  if (pct !== P._lastPct) { P._lastPct = pct; bar.style.setProperty("--p", pct); }
  paintArm();
  const curText = fmt(Math.floor(shown));
  if (curText !== P._lastCur) { P._lastCur = curText; $("#pl-cur").textContent = curText; }
  const durText = fmt(Math.floor(dur));
  if (durText !== P._lastDur) { P._lastDur = durText; $("#pl-dur").textContent = durText; }
}

function paintVolume() {
  const bar = $("#pl-volume");
  bar.value = String(P.muted ? 0 : P.volume);
  bar.style.setProperty("--p", (P.muted ? 0 : P.volume * 100) + "%");
  $("#pl-mute").classList.toggle("is-muted", P.muted || P.volume === 0);
}

function tick() {
  if (!usingNative() && !P.decks.length) return;
  if (!document.hidden) paint();
  const el = P.decks.length ? deck().el : null;
  countListening(el);
  if (!usingNative() && el && !el.paused && P.xf > 0 && P.repeat !== "one" && !P.fading && hasNext()) {
    const left = el.duration - el.currentTime;
    if (isFinite(left) && el.duration > P.xf * 2 && left <= P.xf) advance(true);
  }
  if (!usingNative() && el && !el.paused && P.xf === 0) {
    preloadNextForGapless();
  }
  if (!document.hidden && Date.now() - P.lastSaved > SAVE_INTERVAL_MS && isPlaying()) {
    const snap = snapshot(), snapJson = JSON.stringify(snap);
    P.lastSaved = Date.now();
    if (snapJson !== P.lastSnapJson) { P.lastSnapJson = snapJson; call("save_player", snap); }
  }
}

// inside the Android app: the notification and the lock screen (androidmedia.js). Android's WebView may not have navigator.mediaSession at
// all, so this is told whatever the browser supports.
const notifyNative = () => { if (window.__nativeMedia) window.__nativeMedia(); };

function setMediaSession(track) {
  if (!("mediaSession" in navigator)) return notifyNative();
  if (!track) { navigator.mediaSession.metadata = null; return notifyNative(); }
  navigator.mediaSession.metadata = new MediaMetadata({
    title: track.title, artist: track.artist, album: track.album,
    // Windows shows the cover in its media panel; sizes are a hint, the same picture serves them all
    artwork: track.cover_url ? ["96x96", "256x256", "512x512"].map(sizes => ({ src: track.cover_url, sizes })) : [],
  });
  syncMediaState();
}

// what the system panel (and the keyboard's media keys) show: playing or paused, and where in the song
function syncMediaState() {
  if (!("mediaSession" in navigator)) return notifyNative();
  const el = P.decks.length ? deck().el : null;
  navigator.mediaSession.playbackState = !current() ? "none" : isPlaying() ? "playing" : "paused";
  try {
    if (el && isFinite(el.duration) && el.duration > 0) navigator.mediaSession.setPositionState({ duration: el.duration, position: Math.min(el.currentTime, el.duration), playbackRate: el.playbackRate || 1 });
  } catch (e) { /* the browser refuses odd values while a song is loading */ }
  notifyNative();
}

/* ---------- colour from the cover ---------- */
const defaultAccent = () => getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#b5ef4a";
function extractAccent(track) {
  const style = $("#app").style;
  const apply = tones => {
    if (!tones) { P.accent = defaultAccent(); ["--pc", "--blob1", "--blob2", "--blob3"].forEach(k => style.removeProperty(k)); return; }
    P.accent = tones.accent;
    style.setProperty("--pc", tones.accent);
    style.setProperty("--blob1", tones.b1); style.setProperty("--blob2", tones.b2); style.setProperty("--blob3", tones.b3);
  };
  if (!track.cover_url) return apply(null);
  const img = new Image();
  img.crossOrigin = "anonymous";
  img.onload = () => {
    if (current() !== track) return;
    try {
      const c = document.createElement("canvas"); c.width = c.height = COVER_SAMPLE;
      const x = c.getContext("2d", { willReadFrequently: true });
      x.drawImage(img, 0, 0, COVER_SAMPLE, COVER_SAMPLE);
      apply(tonesOf(x.getImageData(0, 0, COVER_SAMPLE, COVER_SAMPLE).data));
    } catch (e) { apply(null); }
  };
  img.onerror = () => apply(null);
  img.src = track.cover_url;
}

/* The colours of the window for a cover, from the RGBA pixels of a small copy of it. The three blobs of the background take the
   three most present colours of the cover, so the whole window changes with the song and not just one corner.
   The colours are found by counting hues (how vivid and bright each pixel is decides its weight), not by averaging: a cover that
   is red and turquoise averages to grey, and the window must be red and turquoise. A grey, black or white cover (a third of a
   real library) has no hue at all: it gets a cool neutral, and its brightness decides how bright the glow is (dim for a black
   cover, soft and light for a white one). */
const COVER_SAMPLE = 20, HUE_BINS = 24;
const hueGap = (a, b) => { const d = Math.abs(a - b) % 360; return d > 180 ? 360 - d : d; };

function tonesOf(pixels) {
  const weight = new Float32Array(HUE_BINS), vx = new Float32Array(HUE_BINS), vy = new Float32Array(HUE_BINS), sat = new Float32Array(HUE_BINS);
  let n = 0, lightSum = 0;
  for (let i = 0; i < pixels.length; i += 4) {
    const r = pixels[i] / 255, g = pixels[i + 1] / 255, b = pixels[i + 2] / 255;
    const max = Math.max(r, g, b), min = Math.min(r, g, b), c = max - min;
    n++; lightSum += (max + min) / 2;
    if (c < .1 || max < .15) continue;                                  // greys and near-blacks carry no hue
    const h = (max === r ? ((g - b) / c) % 6 : max === g ? (b - r) / c + 2 : (r - g) / c + 4) * 60;
    const bin = Math.floor(((h + 360) % 360) / (360 / HUE_BINS)) % HUE_BINS, w = c * (.4 + max * .6);
    weight[bin] += w; vx[bin] += Math.cos(h * Math.PI / 180) * w; vy[bin] += Math.sin(h * Math.PI / 180) * w;
    sat[bin] += c / (1 - Math.abs(max + min - 1) || 1) * w;
  }
  const light = lightSum / n * 100, total = weight.reduce((a, b) => a + b, 0);
  const near = i => weight[(i + HUE_BINS - 1) % HUE_BINS] * .5 + weight[i] + weight[(i + 1) % HUE_BINS] * .5;   // neighbouring bins are one colour
  // the most present colours, each at least 50° from the ones already chosen
  const peaks = [];
  [...weight.keys()].sort((a, b) => near(b) - near(a)).forEach(bin => {
    const share = near(bin) / (total || 1);
    if (peaks.length >= 3 || share < .06) return;
    const around = [bin - 1, bin, bin + 1].map(k => (k + HUE_BINS) % HUE_BINS);
    const x = around.reduce((a, k) => a + vx[k], 0), y = around.reduce((a, k) => a + vy[k], 0), w = around.reduce((a, k) => a + weight[k], 0);
    const hue = (Math.atan2(y, x) * 180 / Math.PI + 360) % 360;
    if (peaks.every(p => hueGap(p.hue, hue) >= 50)) peaks.push({ hue, s: around.reduce((a, k) => a + sat[k], 0) / (w || 1) });
  });
  const neutral = total < n * .03 || !peaks.length;                      // hardly any colour in the whole cover
  const hsl = (h, s, l) => `hsl(${Math.round((h + 360) % 360)} ${Math.round(s * 100)}% ${l}%)`;
  if (neutral) {
    const tone = l => hsl(215, .07, l);
    return { accent: tone(clamp(40 + light * .5, 55, 84)), b1: tone(clamp(18 + light * .6, 22, 70)), b2: tone(clamp(22 + light * .6, 26, 72)), b3: tone(clamp(24 + light * .6, 28, 74)) };
  }
  // fewer than three colours in the cover: the missing ones are neighbours of the main one, as before
  const [first, second = { hue: first.hue + 55, s: first.s * .9 }, third = { hue: first.hue - 50, s: first.s * .9 }] = peaks;
  const strong = s => clamp(s * 1.25, .4, .85);
  return { accent: hsl(first.hue, strong(first.s), 62), b1: hsl(first.hue, strong(first.s), 52), b2: hsl(second.hue, strong(second.s), 56), b3: hsl(third.hue, strong(third.s), 58) };
}

/* ---------- spectrum ---------- */
/* The bars grow from the middle line up and down. Each one eases towards its level (quickly up, slowly down), so a pause
   lets them sink to a flat line instead of vanishing; the loop stops by itself once they are flat. */
/* Fits a canvas to the pixels it really covers (css size x screen density), so the bars stay sharp on any window size and screen. */
function fitCanvas(canvas, scale = 1) {
  const w = Math.max(1, Math.round(canvas.clientWidth * scale)), h = Math.max(1, Math.round(canvas.clientHeight * scale));
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  return [w, h];
}

/* One level per bar, each easing towards its target (quickly up, slowly down), so a pause lets everything sink instead of
   vanishing. Bars are spread over the lower 70 % of the spectrum, where the music is. */
function easeLevels(store, key, n, data, live) {
  if (!store[key] || store[key].length !== n) store[key] = new Float32Array(n);
  const lv = store[key];
  let moving = false;
  for (let i = 0; i < n; i++) {
    const v = live ? Math.min(1, (data[Math.floor(Math.pow(i / n, 1.4) * data.length * .7) + 1] / 255) ** 1.7 * 1.25) : 0;
    lv[i] += (v - lv[i]) * (v > lv[i] ? .5 : .1);
    if (lv[i] > .01) moving = true; else if (!live) lv[i] = 0;
  }
  return { lv, moving };
}

const viz = { store: {}, spring: null, pulse: 0, K: .1, D: .84, soft: .2, mem: .1, size: .13, reach: 22 };   // the pulse: spring stiffness and damping, how soft the target is, how far the halos move

/* The little bars in the player bar: from the middle line up and down; as many as fit in the width. */
function drawSmall(data, live) {
  const canvas = $("#pl-spectrum");
  if (!canvas.clientWidth) return false;           // hidden in narrow windows
  const dpr = devicePixelRatio || 1;
  const [w, h] = fitCanvas(canvas, dpr);
  const n = clamp(Math.floor(canvas.clientWidth / 5), 6, 24), slot = w / n, gap = Math.max(1, Math.round(slot * .3));
  const { lv, moving } = easeLevels(viz.store, "small", n, data, live);
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = P.accent || defaultAccent();
  for (let i = 0; i < n; i++) {
    const bar = Math.max(2 * dpr, lv[i] * h);
    ctx.globalAlpha = .4 + lv[i] * .6;
    ctx.fillRect(i * slot + gap / 2, (h - bar) / 2, slot - gap, bar);
  }
  return moving;
}

/* The halos sway with the music. A kick (the bass jumping above its own recent average) moves a soft spring: the target is
   smoothed first and the spring is well damped, so the halos swell and settle gently (a hint of overshoot, no jolt). Each halo
   leans in its own direction. The vinyl does not take part: it only turns. */
const BLOB_PUSH = [[-1, -.8], [1, -.3], [.4, 1]];     // where each of the three halos leans on a hit (x, y)
function drawPulse(data, live) {
  const spring = viz.spring || (viz.spring = { x: 0, v: 0, t: 0, avg: 0, peak: .05 });
  const bass = live ? (data[0] + data[1] + data[2]) / 765 : 0;      // up to ~280 Hz: kick and bass line
  // A hit is the bass rising above what it was a moment ago, judged against the biggest recent rise: loud and compressed music
  // (bass always near the top) and quiet music both give hits that fill the range.
  const rise = live ? Math.max(0, bass - spring.avg) : 0;
  spring.avg += (bass - spring.avg) * viz.mem;
  spring.peak = Math.max(rise, spring.peak * .99, .03);
  spring.t += ((live ? Math.min(1, rise / spring.peak) : 0) - spring.t) * viz.soft;     // no sudden jumps of the target
  spring.v = (spring.v + (spring.t - spring.x) * viz.K) * viz.D;
  spring.x += spring.v;
  const x = Math.abs(spring.x) < .003 && Math.abs(spring.v) < .003 && spring.t < .003 ? 0 : spring.x;
  if (!x) spring.x = spring.v = spring.t = 0;
  $$(".bg i:not(.glow)").forEach((blob, i) => {
    const [dx, dy] = BLOB_PUSH[i % BLOB_PUSH.length];
    blob.style.scale = x ? String(1 + x * (viz.size + i * .06)) : "";
    blob.style.translate = x ? `${dx * x * viz.reach}px ${dy * x * viz.reach}px` : "";
  });
  viz.pulse = x;               // read by the tests
  return x !== 0;
}

function loopSpectrum() {
  if (P.bars || !P.analyser) return;
  const data = new Uint8Array(P.analyser.frequencyBinCount);
  const draw = () => {
    P.bars = 0;
    // nothing to draw (no halos, and the small spectrum hidden as it is on a phone): no analysis and no frames at all
    const live = (P.pulseOn || $("#pl-spectrum").clientWidth > 0) && isPlaying() && !document.hidden && !reduced();
    if (live) P.analyser.getByteFrequencyData(data);
    const small = drawSmall(data, live), halos = P.pulseOn ? drawPulse(data, live) : false;
    if (live || small || halos) P.bars = requestAnimationFrame(draw);
  };
  P.bars = requestAnimationFrame(draw);
}

/* The background that beats with the music (the halos of colour) on or off; the halos go back to rest when it is turned off. */
function setPulse(on) {
  P.pulseOn = !!on;
  $("#viz-on").checked = P.pulseOn;
  $$(".bg i:not(.glow)").forEach(blob => { blob.style.scale = ""; blob.style.translate = ""; });
  viz.spring = null; viz.pulse = 0;
  loopSpectrum(); saveSoon();
}

/* ---------- panels ---------- */
function togglePanel(which) {
  const panels = { queue: ["#pl-queue-panel", "#pl-queue"], eq: ["#pl-eq-panel", "#pl-eq"], devices: ["#pl-devices-panel", "#pl-devices"] };
  Object.entries(panels).forEach(([name, [panel, button]]) => {
    const el = $(panel), btn = $(button);
    if (!el || !btn) return;
    const open = name === which && el.classList.contains("hidden");
    el.classList.toggle("hidden", !open);
    btn.setAttribute("aria-expanded", open);
    if (name === "queue" && !open && P.qScrollHandler) {
      el.removeEventListener("scroll", P.qScrollHandler);
      P.qScrollHandler = null;
    }
  });
  if (which === "queue") renderQueue();
  if (which === "devices") renderDevicesPanel();
}
const closePanels = () => togglePanel(null);

function qRowHTML(id, i, opts = {}) {
  const t = trackOf(id);
  if (!t) return "";
  const isNow = !!opts.now;
  const readonly = !!opts.readonly;
  return `<div class="q-row${isNow ? " now" : ""}${readonly ? " hist" : ""}"${readonly ? "" : ` draggable="true"`} data-i="${i}" data-id="${esc(id)}">
      <span class="q-cover${t.cover_url ? "" : " ph"}" style="--h:${hueOf(t)}"><span class="initial">${esc(firstGrapheme(t.title, "♪"))}</span>${coverHTML(t)}<i class="q-eq" aria-hidden="true"><b></b><b></b><b></b></i></span>
      <span class="q-t"><b>${esc(t.title)}</b><span class="muted small">${esc(t.artist || "Artista desconocido")}</span></span>
      ${readonly || isNow ? "" : '<button class="icon-btn q-grip" type="button" aria-label="Arrastrar para reordenar" title="Arrastrar para reordenar"><svg viewBox="0 0 24 24"><path d="M5 9h14M5 15h14"/></svg></button>'}
      ${readonly || isNow ? "" : `<button class="icon-btn q-rm" type="button" data-rm="${i}" aria-label="Quitar de la cola" title="Quitar de la cola"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button>`}</div>`;
}

function queueTotalUpcoming() {
  if (!P.queue.length || P.pos < 0) return 0;
  return Math.max(0, P.queue.length - 1 - P.pos) + (P.repeat === "all" && P.pos > 0 ? P.pos : 0);
}

function sliceUpcoming(limit) {
  const out = [];
  if (!P.queue.length || P.pos < 0) return out;
  for (let i = P.pos + 1; i < P.queue.length && out.length < limit; i++) {
    out.push({ id: P.queue[i], index: i });
  }
  if (P.repeat === "all") {
    for (let i = 0; i < P.pos && out.length < limit; i++) {
      out.push({ id: P.queue[i], index: i });
    }
  }
  return out;
}

function renderQueue() {
  const panel = $("#pl-queue-panel");
  if (P.qScrollHandler) {
    panel.removeEventListener("scroll", P.qScrollHandler);
    P.qScrollHandler = null;
  }
  if (panel.classList.contains("hidden")) return;
  const list = $("#q-list");
  if (P.qVirtual) { P.qVirtual.destroy(); P.qVirtual = null; }
  if (!P.queue.length || P.pos < 0) {
    list.classList.remove("virtual");
    list.innerHTML = '<p class="muted small q-empty">La cola está vacía. Elige una canción en la biblioteca.</p>';
    return;
  }

  // Progressive 100-item queue window: show at most P.qLimit upfront and append +100 when scrolled >= 80%.
  const total = queueTotalUpcoming();
  P.qLimit = Math.max(QUEUE_PAGE, Math.min(total || QUEUE_PAGE, P.qLimit || QUEUE_PAGE));
  const shown = sliceUpcoming(P.qLimit);

  const nowHtml = `<div class="q-sec-head">Sonando ahora</div>${qRowHTML(P.queue[P.pos], P.pos, { now: true })}`;
  const histIds = P.history.filter(id => trackOf(id) && id !== P.queue[P.pos]);
  const histHtml = histIds.length
    ? `<details class="q-hist"><summary>Escuchadas en esta sesión (${histIds.length})</summary><div class="q-hist-items">${histIds.map(id => qRowHTML(id, -1, { readonly: true })).join("")}</div></details>`
    : "";

  const statusText = (n, tot) => n < tot ? `Mostrando ${n} de ${tot} · desliza para ver más` : "";

  if ((shown.length > 40 || total > QUEUE_PAGE) && typeof window.mountVirtualList === "function") {
    list.classList.add("virtual");
    const moreText = statusText(shown.length, total);
    list.innerHTML = `${nowHtml}<div class="q-sec-head" id="q-next-head">A continuación (${total})</div><div id="q-up-box"></div><div id="q-more-status" class="q-more"${moreText ? "" : " hidden"}>${esc(moreText)}</div>${histHtml}`;
    P.qVirtual = window.mountVirtualList({
      scroller: panel,
      container: $("#q-up-box"),
      items: shown,
      rowHeight: 54,
      overscan: window.innerWidth <= 760 ? 6 : 12,
      threshold: 40,
      renderRow: item => qRowHTML(item.id, item.index),
    });
    if (total > shown.length) {
      P.qScrollHandler = () => {
        if (P.qLimit >= total) return;
        const ratio = (panel.scrollTop + panel.clientHeight) / Math.max(1, panel.scrollHeight);
        if (ratio >= 0.8) {
          P.qLimit = Math.min(total, P.qLimit + QUEUE_PAGE);
          const nextSlice = sliceUpcoming(P.qLimit);
          if (P.qVirtual) P.qVirtual.update(nextSlice);
          const st = $("#q-more-status");
          if (st) {
            const msg = statusText(nextSlice.length, total);
            st.textContent = msg;
            st.hidden = !msg;
          }
          if (P.qLimit >= total && P.qScrollHandler) {
            panel.removeEventListener("scroll", P.qScrollHandler);
            P.qScrollHandler = null;
          }
        }
      };
      panel.addEventListener("scroll", P.qScrollHandler, { passive: true });
    }
    return;
  }

  list.classList.remove("virtual");
  const nextHtml = shown.length
    ? `<div class="q-sec-head">A continuación</div>${shown.map(it => qRowHTML(it.id, it.index)).join("")}`
    : `<p class="muted small q-empty">No hay más canciones después de esta.</p>`;
  list.innerHTML = `${nowHtml}${nextHtml}${histHtml}`;
}

function wireQueue() {
  const list = $("#q-list");
  let from = -1;
  list.addEventListener("click", ev => {
    const rm = ev.target.closest("[data-rm]");
    if (rm) return removeFromQueue(+rm.dataset.rm);
    const row = ev.target.closest(".q-row");
    if (!row) return;
    if (row.classList.contains("hist") && row.dataset.id) { play(row.dataset.id); return; }
    const idx = +row.dataset.i;
    if (idx >= 0 && !row.classList.contains("now")) goTo(idx);
  });
  list.addEventListener("dragstart", ev => { const row = ev.target.closest(".q-row"); if (!row) return; from = +row.dataset.i; row.classList.add("drag"); ev.dataTransfer.effectAllowed = "move"; ev.dataTransfer.setData("text/plain", String(from)); });
  // A finger cannot start HTML5 drag and drop cleanly: dragging the grip locks motion to the Y axis and shifts neighbors live.
  list.addEventListener("pointerdown", ev => {
    const grip = ev.target.closest(".q-grip");
    if (!grip || ev.button > 0) return;
    const row = grip.closest(".q-row");
    const panel = $("#pl-queue-panel");
    const rows = $$(".q-row:not(.now):not(.hist)", list);
    const startSlot = rows.indexOf(row);
    const startIdx = row ? +row.dataset.i : -1;
    if (!row || !panel || startSlot < 0 || startIdx < 0 || rows.length < 2) return;
    const rowH = rows[1] ? Math.max(44, rows[1].offsetTop - rows[0].offsetTop) : (row.getBoundingClientRect().height + 2);
    const startY = ev.clientY;
    const startScroll = panel.scrollTop;
    const minDy = -startSlot * rowH;
    const maxDy = (rows.length - 1 - startSlot) * rowH;
    let lastSlot = startSlot;
    let autoScrollTimer = 0;
    let lastClientY = startY;
    ev.preventDefault();
    try { grip.setPointerCapture(ev.pointerId); } catch (e) { /* safe if pointer already ended */ }
    list.classList.add("reordering");
    row.classList.add("dragging");

    const updatePositions = clientY => {
      const dy = clamp((clientY - startY) + (panel.scrollTop - startScroll), minDy, maxDy);
      row.style.transform = `translate3d(0, ${dy.toFixed(1)}px, 0) scale(1.02)`;
      const targetSlot = clamp(startSlot + Math.round(dy / rowH), 0, rows.length - 1);
      for (let i = 0; i < rows.length; i++) {
        if (i === startSlot) continue;
        if (targetSlot > startSlot && i > startSlot && i <= targetSlot) {
          rows[i].style.transform = `translate3d(0, ${-rowH}px, 0)`;
        } else if (targetSlot < startSlot && i >= targetSlot && i < startSlot) {
          rows[i].style.transform = `translate3d(0, ${rowH}px, 0)`;
        } else {
          rows[i].style.transform = "";
        }
      }
      if (targetSlot !== lastSlot) {
        lastSlot = targetSlot;
        if (window.haptic) window.haptic("light");
      }
    };

    const tickAutoScroll = () => {
      const rect = panel.getBoundingClientRect();
      let delta = 0;
      if (lastClientY < rect.top + 56) delta = -8;
      else if (lastClientY > rect.bottom - 56) delta = 8;
      if (delta !== 0) {
        panel.scrollBy(0, delta);
        updatePositions(lastClientY);
        autoScrollTimer = requestAnimationFrame(tickAutoScroll);
      } else {
        autoScrollTimer = 0;
      }
    };

    const move = e => {
      lastClientY = e.clientY;
      updatePositions(lastClientY);
      const rect = panel.getBoundingClientRect();
      if ((lastClientY < rect.top + 56 || lastClientY > rect.bottom - 56) && !autoScrollTimer) {
        autoScrollTimer = requestAnimationFrame(tickAutoScroll);
      }
    };

    const end = () => {
      if (autoScrollTimer) cancelAnimationFrame(autoScrollTimer);
      grip.removeEventListener("pointermove", move);
      grip.removeEventListener("pointerup", end);
      grip.removeEventListener("pointercancel", end);
      list.classList.remove("reordering");
      row.classList.remove("dragging");
      rows.forEach(r => { r.style.transform = ""; });
      if (lastSlot !== startSlot) {
        const destIdx = +rows[lastSlot].dataset.i;
        if (destIdx >= 0 && destIdx !== startIdx) moveInQueue(startIdx, destIdx);
      }
    };

    grip.addEventListener("pointermove", move);
    grip.addEventListener("pointerup", end);
    grip.addEventListener("pointercancel", end);
  });
  list.addEventListener("dragend", () => { from = -1; $$(".q-row", list).forEach(r => r.classList.remove("drag", "over")); });
  list.addEventListener("dragover", ev => {
    const row = ev.target.closest(".q-row");
    if (from < 0 || !row) return;
    ev.preventDefault();
    $$(".q-row.over", list).forEach(r => r !== row && r.classList.remove("over"));
    row.classList.add("over");
  });
  list.addEventListener("drop", ev => {
    const row = ev.target.closest(".q-row");
    if (from < 0 || !row) return;
    ev.preventDefault();
    moveInQueue(from, +row.dataset.i);
  });
  $("#q-clear").onclick = clearQueue;
  const qMix = $("#q-mix");
  if (qMix) qMix.onclick = () => { const cur = current(); if (cur) startSmartMix(cur.id); };
}

async function startSmartMix(trackId) {
  if (!trackId) return;
  const r = await call("library_smart_mix", trackId, 30);
  if (!r || !r.ok || !Array.isArray(r.ids) || !r.ids.length) {
    return toast((r && r.error) || "No pude armar la mezcla similar.", true);
  }
  playList(r.ids, r.ids[0]);
  const seed = trackOf(trackId);
  toast(`Mezcla similar desde «${seed ? seed.title : "tu canción"}» (${r.ids.length} pistas).`);
}

/* ---------- equalizer ---------- */
function sameBands(a, b) { return a.every((v, i) => Math.abs(v - b[i]) < .01); }
const activeCustom = () => P.custom.find(c => c.id === P.eq.preset) || null;

function buildEq() {
  $("#eq-bands").innerHTML = EQ_FREQS.map((_, i) => `<label class="eq-band"><output data-out="${i}">0</output>
    <input type="range" min="${-EQ_RANGE}" max="${EQ_RANGE}" step="0.5" value="0" data-band="${i}" aria-label="${EQ_LABELS[i]} Hz" orient="vertical">
    <span class="muted small">${EQ_LABELS[i]}</span></label>`).join("");
  $("#eq-bands").addEventListener("input", ev => {
    const i = ev.target.dataset.band;
    if (i === undefined) return;
    P.eq.bands[+i] = +ev.target.value;
    const slot = activeCustom();
    if (slot) slot.bands = [...P.eq.bands];                 // an own equalizer remembers what you do to it
    else P.eq.preset = EQ_PRESETS.find(p => sameBands(p.bands, P.eq.bands))?.id || "manual";
    applyEq(); paintEq(true); rememberDeviceEq(); saveSoon();
  });
  $("#eq-bands").addEventListener("dblclick", ev => {
    const i = ev.target.dataset.band;
    if (i === undefined) return;
    ev.target.value = "0"; ev.target.dispatchEvent(new Event("input", { bubbles: true }));
  });
  $("#eq-presets").addEventListener("click", ev => {
    const b = ev.target.closest("[data-preset]");
    if (b) choosePreset(b.dataset.preset);
  });
  $("#eq-on").onchange = () => { P.eq.on = $("#eq-on").checked; applyEq(); paintEq(); rememberDeviceEq(); saveSoon(); };
  if ($("#eq-auto-device")) $("#eq-auto-device").onchange = ev => { P.eqAutoDevice = !!ev.target.checked; rememberDeviceEq(); saveSoon(); };
  if ($("#eq-bt-perm")) $("#eq-bt-perm").onclick = () => {
    const h = window.BurdamixAndroid;
    if (h && typeof h.requestBluetoothPermission === "function") h.requestBluetoothPermission();
  };
  $("#eq-save").onclick = saveCurrentEq;
  $("#eq-custom").addEventListener("click", ev => {
    const rename = ev.target.closest("[data-rename]"), del = ev.target.closest("[data-del]"), pick = ev.target.closest("[data-slot]");
    if (rename) return startRename(rename.dataset.rename);
    if (del) return deleteSlot(del.dataset.del);
    if (pick && !ev.target.closest("input")) choosePreset(pick.dataset.slot);
  });
  $("#eq-custom").addEventListener("dblclick", ev => { const pick = ev.target.closest("[data-slot]"); if (pick) startRename(pick.dataset.slot); });
}

function rememberDeviceEq() {
  if (!P.eqAutoDevice || !P.outputDevice || !P.outputDevice.id) return;
  P.eqByDevice[P.outputDevice.id] = { on: !!P.eq.on, bands: [...P.eq.bands], preset: P.eq.preset };
}

function applyAudioOutputChange(dev, quiet = false) {
  if (!dev || !dev.id) return;
  const changed = P.outputDevice.id !== dev.id;
  P.outputDevice = dev;
  const lbl = $("#eq-device-name");
  if (lbl) lbl.textContent = dev.label || "Salida actual";
  const btBtn = $("#eq-bt-perm");
  if (btBtn) {
    const h = window.BurdamixAndroid;
    const needBt = !!(h && dev.kind === "bluetooth" && typeof h.hasBluetoothPermission === "function" && !h.hasBluetoothPermission());
    btBtn.classList.toggle("hidden", !needBt);
  }
  if (!changed || !P.eqAutoDevice) return;
  const saved = P.eqByDevice && P.eqByDevice[dev.id];
  if (saved && Array.isArray(saved.bands) && saved.bands.length === 10) {
    P.eq = { on: saved.on !== false, bands: [...saved.bands], preset: saved.preset || "manual" };
    applyEq();
    paintEq();
    saveSoon();
    if (!quiet) toast(`Ecualizador aplicado para ${dev.label}.`);
  }
}

async function refreshAudioOutputInfo(quiet = false) {
  const h = window.BurdamixAndroid;
  if (h && typeof h.currentAudioOutput === "function") {
    try {
      const dev = JSON.parse(h.currentAudioOutput() || "{}");
      if (dev && dev.id) applyAudioOutputChange(dev, quiet);
    } catch (e) { /* ignore */ }
    return;
  }
  if (navigator.mediaDevices && typeof navigator.mediaDevices.enumerateDevices === "function") {
    try {
      const list = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === "audiooutput");
      const active = list.find(d => d.deviceId === (P.sinkId || "default")) || list[0];
      if (active) {
        const label = active.label || (active.deviceId === "default" ? "Altavoces del equipo" : "Salida de audio");
        applyAudioOutputChange({ id: `win:${active.deviceId || "default"}`, label, kind: "desktop" }, quiet);
      }
    } catch (e) { /* ignore */ }
  }
}
window.__burdamixAudioOutput = raw => {
  try {
    const dev = typeof raw === "string" ? JSON.parse(raw) : raw;
    if (dev && dev.id) applyAudioOutputChange(dev, false);
  } catch (e) { /* ignore */ }
};

function choosePreset(id) {
  const found = EQ_PRESETS.find(p => p.id === id) || P.custom.find(c => c.id === id);
  if (!found) return;
  P.eq.preset = id; P.eq.bands = [...found.bands]; P.eq.on = true;
  applyEq(); paintEq(); rememberDeviceEq(); saveSoon();
}

function saveCurrentEq() {
  if (activeCustom()) return toast(`«${activeCustom().name}» ya guarda cada cambio que haces.`);
  let slot = P.custom.find(c => sameBands(c.bands, FLAT));
  if (!slot && P.custom.length < MAX_CUSTOM) {
    slot = { id: "c" + Date.now().toString(36), name: "Personalizado " + (P.custom.length + 1), bands: [...FLAT] };
    P.custom.push(slot);
  }
  if (!slot) return toast("Ya tienes 8 ecualizadores. Elige uno y ajústalo, o borra alguno.", true);
  slot.bands = [...P.eq.bands]; P.eq.preset = slot.id;
  paintEq(); saveSoon();
  toast(`Guardado en «${slot.name}». Pulsa el lápiz para cambiarle el nombre.`);
}

function startRename(id) {
  const slot = P.custom.find(c => c.id === id);
  const row = $$("[data-slot]").find(r => r.dataset.slot === id);
  if (!slot || !row) return;
  const label = $(".slot-name", row);
  const input = document.createElement("input");
  input.type = "text"; input.value = slot.name; input.maxLength = 24; input.className = "slot-input"; input.setAttribute("aria-label", "Nombre del ecualizador");
  label.replaceWith(input);
  input.focus(); input.select();
  let done = false;
  const finish = save => {
    if (done) return;
    done = true;
    if (save && input.value.trim()) slot.name = input.value.trim();
    paintEq(); saveSoon();
  };
  input.onkeydown = ev => { if (ev.key === "Enter") finish(true); else if (ev.key === "Escape") finish(false); ev.stopPropagation(); };
  input.onblur = () => finish(true);
}

function deleteSlot(id) {
  if (P.custom.length <= MIN_CUSTOM) {
    const slot = P.custom.find(c => c.id === id);
    if (slot) { slot.bands = [...FLAT]; if (P.eq.preset === id) { P.eq.bands = [...FLAT]; applyEq(); } }
  } else {
    P.custom = P.custom.filter(c => c.id !== id);
    if (P.eq.preset === id) P.eq.preset = "manual";
  }
  paintEq(); saveSoon();
}

function paintEq(fromSlider = false) {
  $("#eq-on").checked = P.eq.on;
  $("#pl-eq-panel").classList.toggle("off", !P.eq.on);
  $("#pl-eq").classList.toggle("active", P.eq.on && !sameBands(P.eq.bands, FLAT));
  $$("#eq-bands input").forEach((input, i) => {
    if (!fromSlider) input.value = String(P.eq.bands[i]);
    input.style.setProperty("--p", ((+input.value + EQ_RANGE) / (EQ_RANGE * 2) * 100) + "%");
    const v = P.eq.bands[i];
    $(`[data-out="${i}"]`).textContent = (v > 0 ? "+" : "") + (Number.isInteger(v) ? v : v.toFixed(1));
  });
  if (fromSlider && $("#eq-presets").dataset.shown === P.eq.preset) return;
  $("#eq-presets").dataset.shown = P.eq.preset;
  $("#eq-presets").innerHTML = EQ_PRESETS.map(p => `<button type="button" class="chip-btn${P.eq.preset === p.id ? " on" : ""}" data-preset="${esc(p.id)}">${esc(p.name)}</button>`).join("")
    + (P.eq.preset === "manual" ? '<span class="chip-btn on static">Ajuste manual</span>' : "");
  $("#eq-custom").innerHTML = P.custom.map(c => {
    const empty = sameBands(c.bands, FLAT);
    return `<div class="slot${P.eq.preset === c.id ? " on" : ""}" data-slot="${esc(c.id)}" role="button" tabindex="0">
      <span class="slot-name">${esc(c.name)}</span><span class="muted small">${empty ? "vacío" : "guardado"}</span>
      <button class="icon-btn" type="button" data-rename="${esc(c.id)}" aria-label="Cambiar el nombre" title="Cambiar el nombre"><svg viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4"/></svg></button>
      <button class="icon-btn" type="button" data-del="${esc(c.id)}" aria-label="${P.custom.length > MIN_CUSTOM ? "Borrar" : "Vaciar"}" title="${P.custom.length > MIN_CUSTOM ? "Borrar" : "Vaciar"}"><svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>`;
  }).join("");
}

function paintCrossfade() {
  $("#xf").value = String(P.xf);
  $("#xf").style.setProperty("--p", (P.xf / 12 * 100) + "%");
  $("#xf-out").textContent = P.xf ? P.xf + " s" : "Apagado";
}

/* ---------- remembering ---------- */
function snapshot() {
  const curSec = currentTimeSec();
  return {
    volume: P.volume, muted: P.muted, xf: P.xf, shuffle: P.shuffle, repeat: P.repeat, pulse: P.pulseOn, pulseMobile: P.pulseOn, tab: L.tab,
    eq: { on: P.eq.on, bands: P.eq.bands, preset: P.eq.preset },
    eqAutoDevice: P.eqAutoDevice,
    eqByDevice: P.eqByDevice,
    custom: P.custom.map(c => ({ id: c.id, name: c.name, bands: c.bands })),
    queue: P.queue.slice(0, MAX_SAVED_QUEUE), pos: P.pos, track: P.queue[P.pos] || "", recent: P.recent,
    time: isFinite(curSec) ? Math.floor(curSec) : 0,
  };
}

function saveSoon(now = false) {
  clearTimeout(P.saveTimer);
  P.saveTimer = setTimeout(() => { P.lastSaved = Date.now(); call("save_player", snapshot()); }, now ? 50 : 600);
}

function restore(saved) {
  if (!saved || typeof saved !== "object") return;
  const num = (v, lo, hi, d) => typeof v === "number" && isFinite(v) ? clamp(v, lo, hi) : d;
  P.volume = num(saved.volume, 0, 1, .8); P.muted = !!saved.muted; P.xf = Math.round(num(saved.xf, 0, 12, 0));
  P.shuffle = !!saved.shuffle; P.repeat = ["off", "all", "one"].includes(saved.repeat) ? saved.repeat : "off";
  // on unless it was turned off (older saves kept a mode: "off" was off, the other modes — pulse among them — become the pulse)
  // The halos beat with the music on the phone too, like on the computer; the switch in the equalizer panel turns them off, and that choice
  // is kept apart (pulseMobile) so the setting of the computer never decides it. (They started off on the phone while it was not known
  // whether it could draw them smoothly: it can, see the frame measurements in HANDOFF.md.)
  P.pulseOn = document.documentElement.classList.contains("android") ? saved.pulseMobile !== false
    : typeof saved.pulse === "boolean" ? saved.pulse : saved.viz !== "off";
  if (Array.isArray(saved.recent)) P.recent = saved.recent.filter(id => typeof id === "string").slice(0, MAX_RECENT);
  if (TABS.some(([id]) => id === saved.tab)) L.tab = saved.tab;      // the section of the library you were in
  const bands = b => Array.isArray(b) && b.length === 10 && b.every(v => typeof v === "number") ? b.map(v => clamp(v, -EQ_RANGE, EQ_RANGE)) : null;
  if (saved.eq && typeof saved.eq === "object") {
    P.eq.on = saved.eq.on !== false; P.eq.bands = bands(saved.eq.bands) || [...FLAT];
    P.eq.preset = typeof saved.eq.preset === "string" ? saved.eq.preset : "manual";
  }
  if (Array.isArray(saved.custom)) {
    const slots = saved.custom.filter(c => c && typeof c.id === "string" && /^[\w-]{1,20}$/.test(c.id) && bands(c.bands)).slice(0, MAX_CUSTOM)
      .map(c => ({ id: c.id, name: String(c.name || "").slice(0, 24) || "Personalizado", bands: bands(c.bands) }));
    if (slots.length >= MIN_CUSTOM) P.custom = slots;
  }
  if (P.eq.preset !== "manual" && ![...EQ_PRESETS, ...P.custom].some(p => p.id === P.eq.preset)) P.eq.preset = "manual";
  P.eqAutoDevice = saved.eqAutoDevice !== false;
  if ($("#eq-auto-device")) $("#eq-auto-device").checked = P.eqAutoDevice;
  if (saved.eqByDevice && typeof saved.eqByDevice === "object") {
    const cleanMap = {};
    for (const [k, v] of Object.entries(saved.eqByDevice)) {
      if (typeof k === "string" && v && bands(v.bands)) {
        cleanMap[k.slice(0, 80)] = { on: v.on !== false, bands: bands(v.bands), preset: typeof v.preset === "string" ? v.preset : "manual" };
      }
    }
    P.eqByDevice = cleanMap;
  }
}

function restoreQueue(saved) {
  if (!saved || !Array.isArray(saved.queue)) return;
  const ids = saved.queue.filter(id => typeof id === "string" && trackOf(id));
  if (!ids.length || !trackOf(saved.track)) return;
  P.queue = ids; P.pos = Math.max(0, ids.indexOf(saved.track));
  P.original = null;
  cueTrack(current(), typeof saved.time === "number" ? saved.time : 0);
  trackChanged();
}

/* ---------- library ---------- */
const durationText = secs => {
  const h = Math.floor(secs / 3600), m = Math.floor(secs % 3600 / 60);
  return h ? `${h} h ${m} min` : `${m} min`;
};

/* The songs the list shows: those of the tab (or of the open album or playlist, crate.js), filtered by the search. An album or a
   playlist keeps its own order; the other lists follow the sort chosen. */
function visibleTracks() {
  const q = P.q.trim().toLowerCase();
  const folder = L.open ? "" : (L.folder || "");
  const key = `${P.tracksVer}|${L.tab}|${L.open || ""}|${folder}|${P.sort}|${P.colVer}|${q}`;
  if (P.visCache && P.visCache.key === key && P.visCache.tracks === P.tracks && P.visCache.len === P.tracks.length) {
    return P.visCache.list;
  }
  const sortKey = `${P.tracksVer}|${L.tab}|${L.open || ""}|${folder}|${P.sort}|${P.colVer}`;
  let sorted;
  if (P.baseSortCache && P.baseSortCache.key === sortKey && P.baseSortCache.tracks === P.tracks && P.baseSortCache.len === P.tracks.length) {
    sorted = P.baseSortCache.list;
  } else {
    const base = baseTracks();
    const scoped = folder ? base.filter(t => (t.source_folder || "Burdamix") === folder) : base;
    sorted = [...scoped];
    if (!L.open) {
      const by = {
        artist: (a, b) => (!a.artist - !b.artist) || COLLATOR.compare(a.artist || "", b.artist || "") || COLLATOR.compare(a.title || "", b.title || ""),   // songs without artist go last
        title: (a, b) => COLLATOR.compare(a.title || "", b.title || ""),
        recent: (a, b) => b.added - a.added,
      }[P.sort];
      sorted.sort(by);
    }
    P.baseSortCache = { key: sortKey, tracks: P.tracks, len: P.tracks.length, list: sorted };
  }
  let list;
  if (!q) {
    list = sorted;
  } else {
    list = [];
    for (let i = 0; i < sorted.length; i++) {
      const t = sorted[i];
      const hay = t._search || (t._search = `${t.title} ${t.artist} ${t.album}`.toLowerCase());
      if (hay.includes(q)) list.push(t);
    }
  }
  P.visCache = { key, tracks: P.tracks, len: P.tracks.length, list };
  return list;
}

const ICON_NEXT = '<svg viewBox="0 0 24 24"><path d="M4 6h11M4 12h6M4 18h6"/><path d="M14 11.5v9l7-4.5z" class="fill"/></svg>';
const ICON_HEART = '<svg viewBox="0 0 24 24"><path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z"/></svg>';
const ICON_TAG ='<svg viewBox="0 0 24 24"><path d="M3 12V4h8l9 9-8 8z"/><circle cx="7.5" cy="8.5" r="1"/></svg>';
const ICON_ADD = '<svg viewBox="0 0 24 24"><path d="M4 6h12M4 12h12M4 18h6M18 14v6M15 17h6"/></svg>';

function libRowHTML(t, i, playing, virtualized) {
  return `<div class="lib-row${t.id === playing ? " playing" : ""}" role="listitem" tabindex="0" data-id="${esc(t.id)}"${virtualized ? "" : ` style="--i:${i}"`}>
    <span class="lib-n">${i + 1}</span>
    <span class="lib-cover${t.cover_url ? "" : " ph"}" style="--h:${hueOf(t)}"><span class="initial">${esc(firstGrapheme(t.title, "♪"))}</span>${coverHTML(t)}<i class="q-eq" aria-hidden="true"><b></b><b></b><b></b></i></span>
    <span class="lib-t"><b class="lib-title-row"><span class="lib-title-txt">${esc(t.title)}</span>${t.complete ? "" : '<i class="lib-flag" title="Le faltan etiquetas o la portada" aria-label="Etiquetas incompletas"></i>'}</b><span class="muted small">${esc(t.artist || "Artista desconocido")}</span></span>
    <span class="lib-album muted">${esc(t.album)}</span>
    <span class="lib-act"><button type="button" class="icon-btn" data-act="next" title="Reproducir a continuación" aria-label="Reproducir a continuación">${ICON_NEXT}</button>
      <button type="button" class="icon-btn" data-act="add" title="Añadir a la cola" aria-label="Añadir a la cola">${ICON_ADD}</button>
      <button type="button" class="icon-btn" data-act="tags" title="Completar etiquetas de esta canción" aria-label="Completar etiquetas de esta canción">${ICON_TAG}</button>
      <button type="button" class="icon-btn" data-act="more" title="Más opciones" aria-label="Más opciones" aria-haspopup="menu">${ICON_MORE}</button></span>
    <button type="button" class="icon-btn heart${L.liked.has(t.id) ? " on" : ""}" data-act="like" aria-pressed="${L.liked.has(t.id)}" title="${L.liked.has(t.id) ? "Quitar de Me gusta" : "Me gusta"}" aria-label="Me gusta">${ICON_HEART}</button>
    <span class="lib-dur muted">${t.duration ? fmt(t.duration) : "—"}</span></div>`;
}

function renderSongList() {
  const list = visibleTracks(), box = $("#lib-list"), empty = $("#lib-empty");
  $$("#lib-play-all, #lib-shuffle").forEach(b => b.disabled = !list.length);
  empty.classList.toggle("hidden", !!list.length);
  if (P.libVirtual) { P.libVirtual.destroy(); P.libVirtual = null; }
  if (!list.length) {
    box.innerHTML = "";
    const none = !baseTracks().length;
    const emptyOwn = L.open && (L.byKey.get(L.open) || {}).mine;       // a playlist of yours with nothing in it yet
    empty.innerHTML = emptyOwn
      ? `<div class="panel-ic">${ICON_PLAYLIST}</div><div class="panel-body"><h3>Esta playlist está vacía</h3><p class="muted">Añade canciones desde el menú «⋯» de cualquier canción de tu biblioteca: elige «Añadir a playlist».</p></div>`
      : none
      ? `<div class="panel-ic">${ICONS.search}</div><div class="panel-body"><h3>${L.tab === "likes" ? "Todavía no te gusta ninguna canción" : "Aún no hay canciones en tu biblioteca"}</h3><p class="muted">${L.tab === "likes" ? "Dale al corazón de una canción y aparece aquí; las que bajaste como «Me gusta» de Spotify ya están." : "Aquí aparece todo lo que descargues en tu carpeta de descargas, listo para escuchar."}</p><div class="btn-row"><button class="btn primary" id="lib-go-home" type="button">Descargar canciones</button></div></div>`
      : `<div class="panel-ic">${ICONS.search}</div><div class="panel-body"><h3>Nada coincide con «${esc(P.q)}»</h3><p class="muted">Prueba con otra parte del título, el artista o el álbum.</p></div>`;
    const go = $("#lib-go-home"); if (go) go.onclick = () => show("home");
    return;
  }
  const playing = current() && current().id;
  const virtualized = list.length > 80;
  box.classList.toggle("virtual", virtualized);
  if (typeof window.mountVirtualList === "function") {
    P.libVirtual = window.mountVirtualList({
      scroller: $("#lib-scroll"),
      container: box,
      items: list,
      rowHeight: window.innerWidth <= 760 ? 64 : 62,
      overscan: window.innerWidth <= 760 ? 6 : 12,
      threshold: 80,
      renderRow: (t, i) => libRowHTML(t, i, playing, virtualized),
    });
    return;
  }
  box.innerHTML = list.map((t, i) => libRowHTML(t, i, playing, virtualized)).join("");
}

/* Hands songs of the library to "Completar etiquetas" (tags.js). Writing tags replaces the file, which Windows refuses while
   it is being read, so a song that is loaded in the player is unloaded first; play brings it back where it was. */
function releaseFile(ids) {
  const track = current();
  if (usingNative()) {
    window.NativePlayer.release(ids);
    if (track && ids.includes(track.id)) {
      P.resume = currentTimeSec();
      render();
    }
    return;
  }
  if (!track || !ids.includes(track.id) || !P.decks.length || !deck().el.getAttribute("src")) return;
  P.resume = deck().el.currentTime;
  P.askedAt = Date.now();
  deck().el.pause();
  deck().el.removeAttribute("src");
  deck().el.load();
  render();
}

async function sendToTags(ids) {
  releaseFile(ids);
  const paths = await call("library_paths", ids);
  if (!Array.isArray(paths) || !paths.length) return toast("No encontré ese archivo en tu carpeta de descargas.", true);
  addPaths(paths);
}

function paintLibraryMarks() {
  const id = current() && current().id;
  $$("#lib-list .lib-row").forEach(r => r.classList.toggle("playing", r.dataset.id === id));
  $("#app").classList.toggle("audio-on", isPlaying());
}

function applyLibraryTracks(tracks) {
  P.tracks = tracks || [];
  P.tracksVer++;
  P.visCache = null;
  P.baseSortCache = null;
  const byId = new Map();
  const folderSet = new Set();
  for (let i = 0; i < P.tracks.length; i++) {
    const t = P.tracks[i];
    t._search = `${t.title || ""} ${t.artist || ""} ${t.album || ""}`.toLowerCase();
    byId.set(t.id, t);
    folderSet.add(t.source_folder || "Burdamix");
  }
  P.byId = byId;
  const fSel = $("#lib-folder-filter");
  if (fSel) {
    const folders = [...folderSet].sort((a, b) => a === "Burdamix" ? -1 : b === "Burdamix" ? 1 : COLLATOR.compare(a, b));
    const showFilter = folders.length > 1;
    fSel.classList.toggle("hidden", !showFilter);
    if (!showFilter) L.folder = "";
    fSel.innerHTML = '<option value="">Todas las carpetas</option>' + folders.map(fn => `<option value="${esc(fn)}" title="${esc(fn)}">${esc(typeof folderShort === "function" ? folderShort(fn) : fn)}</option>`).join("");
    fSel.value = folders.includes(L.folder) ? L.folder : "";
    if (L.folder && !folders.includes(L.folder)) L.folder = "";
  }
}

async function loadLibrary(force = true) {
  if (!force && !P.libDirty && P.tracks.length && (Date.now() - P.libLoadedAt) < libFreshMs()) {
    await loadCollections();
    return true;
  }
  if (P.libPromise) {
    if (force) P.libRescanQueued = true;
    const prevOk = await P.libPromise;
    if (force && P.libRescanQueued && !P.libPromise) {
      P.libRescanQueued = false;
      return loadLibrary(true);
    }
    return prevOk;
  }
  const run = (async () => {
    try {
      if (!P.tracks.length) {
        try {
          const quick = await call("library_quick");
          if (quick && !quick.error && Array.isArray(quick.tracks) && quick.tracks.length) {
            applyLibraryTracks(quick.tracks);
            await loadCollections();
            P.ready = true;
            if (typeof S !== "undefined") {
              if (S.view === "library" && typeof renderLibrary === "function") renderLibrary();
              else if (S.view === "start" && typeof window.renderStart === "function") window.renderStart();
            }
          }
        } catch (e) { /* demo or backend without library_quick falls through to library_list */ }
      }
      const r = await call("library_list");
      if (!r || r.error) return false;
      applyLibraryTracks(r.tracks || []);
      P.libLoadedAt = Date.now();
      P.libDirty = false;
      await loadCollections();
      if (typeof S !== "undefined") {
        if (S.view === "start" && typeof window.renderStart === "function") window.renderStart();
        else if (S.view === "library" && typeof renderLibrary === "function") renderLibrary();
      }
      return true;
    } finally {
      P.libPromise = null;
    }
  })();
  P.libPromise = run;
  const ok = await run;
  if (P.libRescanQueued) {
    P.libRescanQueued = false;
    return loadLibrary(true);
  }
  return ok;
}

async function openLibrary() {
  const hadTracks = P.tracks.length > 0;
  const skipRescan = hadTracks && !P.libDirty && (Date.now() - P.libLoadedAt) < libFreshMs();
  if (hadTracks) renderLibrary();
  if (skipRescan) return;
  if (await loadLibrary(true) && !hadTracks && typeof S !== "undefined" && S.view !== "library") renderLibrary();
}

/* ---------- the small menu of a song, the confirmation dialog, and deleting ---------- */
const ICON_MORE = '<svg viewBox="0 0 24 24"><circle cx="5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="19" cy="12" r="1.4"/></svg>';
const ICON_PLAYLIST = '<svg viewBox="0 0 24 24"><path d="M4 6h12M4 12h12M4 18h7M18 14v6M15 17h6"/></svg>';
const ICON_MINUS = '<svg viewBox="0 0 24 24"><path d="M5 12h14"/></svg>';
const ICON_MIX = '<svg viewBox="0 0 24 24"><path d="M4 17h3l3.5-5L7 7H4M14 7h6l-2-2m2 2-2 2M14 17h6l-2 2m2-2-2-2"/></svg>';
const ICON_DUP = '<svg viewBox="0 0 24 24"><rect x="7" y="7" width="12" height="12" rx="2"/><path d="M5 15V5h10"/></svg>';
const ICON_WARN = '<svg viewBox="0 0 24 24"><path d="M12 8v5M12 16.5h.01"/><path d="M10.3 3.9 2.6 17.2A2 2 0 0 0 4.3 20h15.4a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>';
const ICON_TRASH ='<svg viewBox="0 0 24 24"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/></svg>';

function closeMenu() { const menu = $("#ctx"); if (menu) menu.remove(); }

/* A menu of actions at a point of the window: items are { label, icon, danger, run } or { sep: true }. */
function openMenu(x, y, items) {
  closeMenu();
  const menu = document.createElement("div");
  menu.id = "ctx"; menu.className = "ctx"; menu.setAttribute("role", "menu");
  menu.innerHTML = items.map((it, i) => it.sep ? '<i class="ctx-sep"></i>'
    : `<button type="button" role="menuitem" class="ctx-item${it.danger ? " danger" : ""}" data-i="${i}">${it.icon || ""}<span>${esc(it.label)}</span></button>`).join("");
  document.body.append(menu);
  const box = menu.getBoundingClientRect();
  menu.style.left = Math.max(8, Math.min(x, innerWidth - box.width - 8)) + "px";
  menu.style.top = Math.max(8, Math.min(y, innerHeight - box.height - 8)) + "px";
  menu.addEventListener("click", ev => { const b = ev.target.closest(".ctx-item"); if (b) { closeMenu(); items[+b.dataset.i].run(); } });
  menu.addEventListener("keydown", ev => {
    const all = $$(".ctx-item", menu), at = all.indexOf(document.activeElement);
    if (ev.key === "ArrowDown") all[(at + 1) % all.length].focus();
    else if (ev.key === "ArrowUp") all[(at - 1 + all.length) % all.length].focus();
    else if (ev.key === "Escape" || ev.key === "Tab") closeMenu();
    else return;
    ev.preventDefault(); ev.stopPropagation();
  });
  $(".ctx-item", menu).focus();
}
document.addEventListener("click", ev => { if (!ev.target.closest("#ctx") && !ev.target.closest('[data-act="more"]')) closeMenu(); });
addEventListener("resize", closeMenu);
document.addEventListener("scroll", closeMenu, true);

/* What a song can be done from its menu: add it to a playlist of yours (a second menu, with «Nueva playlist…»), take it out of
   the playlist whose page is open, delete it. */
function openSongMenu(x, y, ids) {
  const mine = L.open && (L.byKey.get(L.open) || {}).mine ? L.byKey.get(L.open) : null;
  // On a phone the row's own buttons (next, add, tags) are hidden: everything goes through this menu, so everything is here too
  const items = ids.length === 1
    ? [{ label: "Reproducir a continuación", icon: ICON_NEXT, run: () => enqueue(ids[0], true) }, { label: "Añadir a la cola", icon: ICON_ADD, run: () => enqueue(ids[0], false) },
       { label: "Crear mezcla similar", icon: ICON_MIX, run: () => startSmartMix(ids[0]) },
       { label: "Completar etiquetas…", icon: ICON_TAG, run: () => sendToTags(ids) }, { sep: true }]
    : [{ label: "Añadir a la cola", icon: ICON_ADD, run: () => ids.forEach(id => enqueue(id, false)) }, { sep: true }];
  items.push({ label: "Añadir a playlist…", icon: ICON_PLAYLIST, run: () => openPlaylistMenu(x, y, ids) });
  if (mine) items.push({ label: `Quitar de «${mine.title}»`, icon: ICON_MINUS, run: () => removeFromPlaylist(mine.pid, ids) });
  items.push({ sep: true }, { label: ids.length > 1 ? `Eliminar ${ids.length} canciones…` : "Eliminar de la biblioteca…", icon: ICON_TRASH, danger: true, run: () => deleteTracks(ids) });
  openMenu(x, y, items);
}

/* Resolves true or false: the window's own question box (the system's would look out of place). Escape or a click outside says no.
   With `input` ({ value }) it asks for a text instead: it resolves the text typed, or null when cancelled. */
function confirmDialog({ title, text = "", ok, danger = false, input = null }) {
  if (!$("#dialog").classList.contains("hidden")) return Promise.resolve(input ? null : false);      // one question at a time (a double click)
  return new Promise(resolve => {
    const box = $("#dialog"), yes = $("#dialog-yes"), no = $("#dialog-no"), field = $("#dialog-input");
    $("#dialog-title").textContent = title; $("#dialog-text").textContent = text;
    $("#dialog-text").classList.toggle("hidden", !text);
    yes.textContent = ok; yes.classList.toggle("danger", danger);
    field.classList.toggle("hidden", !input);
    if (input) field.value = input.value || "";
    box.classList.remove("hidden");
    const done = answer => {
      box.classList.add("hidden");
      yes.onclick = no.onclick = box.onclick = field.onkeydown = null;
      document.removeEventListener("keydown", onKey, true);
      resolve(input ? (answer ? field.value.trim() : null) : answer);
    };
    const onKey = ev => { if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); done(false); } };
    document.addEventListener("keydown", onKey, true);
    yes.onclick = () => done(true); no.onclick = () => done(false);
    field.onkeydown = ev => { if (ev.key === "Enter") { ev.preventDefault(); done(true); } };
    box.onclick = ev => { if (ev.target === box) done(false); };
    if (input) { field.focus(); field.select(); } else no.focus();        // the safe answer has the focus
  });
}

/* Songs leave the queue first (the player lets go of their files), then they go to the Recycle Bin. A file that is still being
   read by the audio element is refused by Windows, so a refusal is tried once more a moment later. */
async function deleteTracks(ids) {
  const tracks = ids.map(trackOf).filter(Boolean);
  if (!tracks.length) return;
  const extTracks = tracks.filter(t => t.external);
  if (extTracks.length === tracks.length) {
    return toast("Las canciones de carpetas externas están protegidas. Quita la carpeta en Configuración o bórralas desde tu explorador.", true);
  }
  const extNote = extTracks.length ? ` (${extTracks.length} en carpetas externas no se borrarán)` : "";
  const one = tracks.length === 1;
  // the same song can be kept as another file (in an album and in liked/): only the one chosen goes, and the user is told
  const copies = one ? P.tracks.filter(o => o.id !== tracks[0].id && songKey(o) === songKey(tracks[0]) && tracks[0].artist) : [];
  const copyNote = copies.length ? ` Tiene ${copies.length === 1 ? "otra copia" : copies.length + " copias más"} en tu biblioteca (${[...new Set(copies.map(c => c.group || { liked: "Me gusta", track: "Canciones sueltas" }[c.kind] || "otra carpeta"))].join(", ")}) que no se borra${copies.length === 1 ? "" : "n"}.` : "";
  const ok = await confirmDialog({
    title: one ? "¿Eliminar esta canción?" : `¿Eliminar ${tracks.length} canciones?`,
    text: (onAndroid()
      ? (one ? `«${tracks[0].title}»${tracks[0].artist ? " de " + tracks[0].artist : ""} se mueve a la Papelera de Burdamix (se conserva 30 días en Configuración).${copyNote}` : "Se mueven a la Papelera de Burdamix (30 días).")
      : (one ? `«${tracks[0].title}»${tracks[0].artist ? " de " + tracks[0].artist : ""} se manda a la Papelera de Reciclaje: puedes recuperarla desde allí.${copyNote}`
             : "Se mandan a la Papelera de Reciclaje: puedes recuperarlas desde allí.")) + extNote,
    ok: onAndroid() ? "Eliminar" : "Mandar a la Papelera", danger: true,
  });
  if (!ok) return;
  for (let i = P.queue.length - 1; i >= 0; i--) if (ids.includes(P.queue[i])) removeFromQueue(i);
  releaseFile(ids);
  await wait(700);
  let result = await call("library_delete", ids);
  if (result && result.failed && result.failed.length) {
    await wait(900);
    const again = await call("library_delete", result.failed.map(f => f.id));
    result = { deleted: result.deleted + (again.deleted || 0), failed: again.failed || [] };
  }
  await openLibrary();
  if (!result || result.error) return toast("No pude eliminar la canción.", true);
  if (result.failed.length) toast(`${result.failed[0].error}${result.failed.length > 1 ? ` (y ${result.failed.length - 1} más)` : ""}`, true);
  if (result.deleted) toast(result.deleted === 1 ? "Canción enviada a la Papelera." : `${result.deleted} canciones enviadas a la Papelera.`);
}

function wireLibrary() {
  const list = $("#lib-list");
  const play = id => playList(visibleTracks().map(t => t.id), id);
  list.addEventListener("click", ev => {
    const row = ev.target.closest(".lib-row");
    if (!row) return;
    const act = ev.target.closest("[data-act]");
    if (act && act.dataset.act === "tags") return sendToTags([row.dataset.id]);
    if (act && act.dataset.act === "like") return toggleLike(row.dataset.id, act);
    if (act && act.dataset.act === "more") { const r = act.getBoundingClientRect(); return openSongMenu(r.left, r.bottom + 4, [row.dataset.id]); }
    if (act) return enqueue(row.dataset.id, act.dataset.act === "next", $(".lib-cover", row));
    play(row.dataset.id);
  });
  list.addEventListener("contextmenu", ev => {
    const row = ev.target.closest(".lib-row");
    if (row) { ev.preventDefault(); openSongMenu(ev.clientX, ev.clientY, [row.dataset.id]); }
  });
  list.addEventListener("keydown", ev => {
    const row = ev.target.closest(".lib-row");
    if (row && ev.target === row && ev.key === "Enter") play(row.dataset.id);
  });
  $("#lib-play-all").onclick = () => { const ids = visibleTracks().map(t => t.id); playList(ids, P.shuffle ? ids[Math.floor(Math.random() * ids.length)] : ids[0]); };
  $("#lib-shuffle").onclick = () => { P.shuffle = true; const ids = visibleTracks().map(t => t.id); playList(ids, ids[Math.floor(Math.random() * ids.length)]); render(); };
  let timer = 0;
  $("#lib-q").oninput = ev => { clearTimeout(timer); timer = setTimeout(() => { P.q = ev.target.value; renderLibrary(); }, 120); };
  $("#lib-folder").onclick = async () => { if (!(await call("open_folder"))) toast("No pude abrir la carpeta de descargas.", true); };
  const toolsBtn = $("#lib-tools-btn");
  if (toolsBtn) toolsBtn.onclick = ev => {
    ev.stopPropagation();
    const r = toolsBtn.getBoundingClientRect();
    openMenu(r.right - 220, r.bottom + 6, [
      { label: "Buscar canciones duplicadas…", icon: ICON_DUP, run: () => { if (typeof openDuplicatesModal === "function") openDuplicatesModal(); } },
      { label: "Detector de archivos dañados…", icon: ICON_WARN, run: () => { if (typeof openCorruptModal === "function") openCorruptModal(); } },
    ]);
  };
  dropdown($("#lib-sort"));
  $("#lib-sort").onchange = ev => { P.sort = ev.target.value; renderLibrary(); };
  if ($("#lib-folder-filter")) $("#lib-folder-filter").onchange = ev => { L.folder = ev.target.value || ""; renderLibrary(); };
}

/* A <select> opens the system's list (white, out of tune with the window): this one keeps the real select hidden and
   draws a button and a list of its own that follow the window's look. The select still holds the value and fires `change`. */
function dropdown(select) {
  const box = document.createElement("div");
  box.className = "dd";
  box.innerHTML = `<button type="button" class="dd-btn" aria-haspopup="listbox" aria-expanded="false"><span></span><svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>
    <div class="dd-list hidden" role="listbox"></div>`;
  select.hidden = true;
  select.after(box);
  const btn = $(".dd-btn", box), list = $(".dd-list", box);
  const label = () => { $("span", btn).textContent = select.options[select.selectedIndex].textContent; };
  const close = () => { list.classList.add("hidden"); btn.setAttribute("aria-expanded", "false"); };
  const open = () => {
    list.innerHTML = [...select.options].map(o => `<button type="button" role="option" class="dd-opt" data-v="${esc(o.value)}" aria-selected="${o.value === select.value}">
      <svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>${esc(o.textContent)}</button>`).join("");
    list.classList.remove("hidden"); btn.setAttribute("aria-expanded", "true");
    ($('[aria-selected="true"]', list) || $(".dd-opt", list)).focus();
  };
  btn.onclick = ev => { ev.stopPropagation(); list.classList.contains("hidden") ? open() : close(); };
  list.onclick = ev => {
    const opt = ev.target.closest(".dd-opt");
    if (!opt) return;
    select.value = opt.dataset.v; label(); close(); btn.focus();
    select.dispatchEvent(new Event("change", { bubbles: true }));
  };
  list.onkeydown = ev => {
    const opts = $$(".dd-opt", list), at = opts.indexOf(document.activeElement);
    if (ev.key === "ArrowDown") opts[(at + 1) % opts.length].focus();
    else if (ev.key === "ArrowUp") opts[(at - 1 + opts.length) % opts.length].focus();
    else if (ev.key === "Escape") { close(); btn.focus(); }
    else if (ev.key === "Tab") close();
    else return;
    ev.preventDefault(); ev.stopPropagation();
  };
  document.addEventListener("click", ev => { if (!box.contains(ev.target)) close(); });
  label();
}

/* ---------- keys ---------- */
function wireKeys() {
  document.addEventListener("keydown", ev => {
    if (ev.ctrlKey || ev.metaKey || ev.altKey || !current() || !$("#dialog").classList.contains("hidden")) return;
    const t = ev.target;
    if (t.closest && t.closest("input:not([type=range]), textarea, select, [contenteditable]")) return;
    const onRange = t.type === "range";
    switch (ev.key) {
      case " ": if (t.closest && t.closest("button, a")) return; ev.preventDefault(); toggle(); break;
      case "ArrowRight": if (onRange) return; ev.preventDefault(); ev.shiftKey ? advance(false) : seek(currentTimeSec() + 5); break;
      case "ArrowLeft": if (onRange) return; ev.preventDefault(); ev.shiftKey ? previous() : seek(currentTimeSec() - 5); break;
      case "ArrowUp": if (onRange) return; ev.preventDefault(); setVolume(P.volume + .05); break;
      case "ArrowDown": if (onRange) return; ev.preventDefault(); setVolume(P.volume - .05); break;
      case "m": case "M": P.muted = !P.muted; applyVolume(); paintVolume(); saveSoon(); break;
      case "Escape": closePanels(); break;
    }
  });
  if ("mediaSession" in navigator) {
    const set = (name, fn) => { try { navigator.mediaSession.setActionHandler(name, fn); } catch (e) { /* not supported */ } };
    set("play", () => { if (!isPlaying()) toggle(); }); set("pause", () => { if (isPlaying()) toggle(); });
    set("stop", () => { if (isPlaying()) toggle(); }); set("previoustrack", previous); set("nexttrack", () => advance(false));
    set("seekto", d => seek(d.seekTime));
  }
}

/* ---------- start ---------- */
function wireBar() {
  $("#pl-play").onclick = () => { if (window.haptic) window.haptic("light"); toggle(); };
  $("#pl-like").onclick = () => { const t = current(); if (t) toggleLike(t.id, $("#pl-like")); };
  $("#pl-next").onclick = () => { if (window.haptic) window.haptic("light"); advance(false); };
  $("#pl-prev").onclick = () => { if (window.haptic) window.haptic("light"); previous(); };
  $("#pl-shuffle").onclick = () => { if (window.haptic) window.haptic("light"); setShuffle(!P.shuffle); };
  $("#pl-repeat").onclick = () => { if (window.haptic) window.haptic("light"); cycleRepeat(); };
  $("#pl-queue").onclick = ev => { ev.stopPropagation(); togglePanel("queue"); };
  $("#pl-eq").onclick = ev => { ev.stopPropagation(); togglePanel("eq"); };
  if ($("#pl-devices")) $("#pl-devices").onclick = ev => { ev.stopPropagation(); togglePanel("devices"); };
  if ($("#dev-pair-btn")) $("#dev-pair-btn").onclick = () => openConnectPairDialog();
  if ($("#dev-host-pin")) $("#dev-host-pin").onclick = () => showConnectPinDialog();
  if ($("#remote-pull-back")) $("#remote-pull-back").onclick = () => stopRemoteMode();
  $("#pl-mute").onclick = () => { P.muted = !P.muted; applyVolume(); paintVolume(); saveSoon(); };
  $("#pl-volume").oninput = ev => setVolume(+ev.target.value);
  const bar = $("#pl-progress");
  bar.addEventListener("input", () => { P.dragging = true; paint(); });   // the thumb is the user's until they let go
  bar.addEventListener("change", () => { P.dragging = false; seek(+bar.value); });
  $("#xf").oninput = ev => { P.xf = +ev.target.value; paintCrossfade(); if (usingNative()) window.NativePlayer.setCrossfade(P.xf); saveSoon(); };
  $("#viz-on").onchange = ev => setPulse(ev.target.checked);
  document.addEventListener("click", ev => {
    // the path is taken at the click: a button the panel redraws is already out of the page when this runs
    const inside = ev.composedPath().some(n => n.classList && (n.classList.contains("pl-panel") || n.id === "pl-queue" || n.id === "pl-eq" || n.id === "pl-devices"));
    if (!inside) closePanels();
  });
  document.addEventListener("visibilitychange", () => {
    syncTickTimer();
    if (!document.hidden && isPlaying()) { paint(); loopSpectrum(); }
  });
  addEventListener("pagehide", () => { call("save_player", snapshot()); });
}

const Player = {
  async init() {
    if (P.wired) return;
    P.wired = true;
    try {
      restore(await call("get_player"));
      buildEq(); paintEq(); paintCrossfade(); paintVolume();
      wireBar(); wireQueue(); wireLibrary(); wireCrate(); wireLyrics(); wireSleep(); wireStats(); wireKeys();
      setPulse(P.pulseOn);
      setArm(ARM.rest, 0, true);        // nothing loaded yet: the needle rests clear of the record
      window.__onNativePlayerState = s => {
        const prevId = P.nativeState.id;
        const domPlaying = $("#player").classList.contains("is-playing");
        P.nativeState = { ...P.nativeState, ...s, updatedAt: Date.now() };
        const mappedPos = (Array.isArray(P.nativeQueueMap) && typeof s.pos === "number" && s.pos >= 0 && s.pos < P.nativeQueueMap.length)
          ? P.nativeQueueMap[s.pos]
          : s.pos;
        if (typeof mappedPos === "number" && mappedPos >= 0 && mappedPos < P.queue.length && P.queue[mappedPos] === s.id) {
          P.pos = mappedPos;
        } else if (s.id && P.queue.includes(s.id)) {
          const foundIdx = P.queue.indexOf(s.id);
          if (foundIdx >= 0) P.pos = foundIdx;
        }
        if (s.id && s.id !== prevId) {
          trackChanged();
          maybeReplenishNativeWindow();
        } else if (domPlaying !== !!s.playing) {
          render();
        } else {
          paint();
        }
      };
      if (usingNative()) {
        // Sync live state immediately if playback continued while WebView was closed/recreated
        const live = window.NativePlayer.state();
        if (live && live.has) P.nativeState = { ...P.nativeState, ...live, updatedAt: Date.now() };
      }
      syncTickTimer();
      refreshAudioOutputInfo(true);
      if (navigator.mediaDevices && navigator.mediaDevices.addEventListener) {
        navigator.mediaDevices.addEventListener("devicechange", () => refreshAudioOutputInfo(false));
      }
      startConnectLoops();
      if (await loadLibrary(true)) {
        if (usingNative() && P.nativeState.has && P.nativeState.id && trackOf(P.nativeState.id)) {
          const saved = await call("get_player");
          const ids = saved && Array.isArray(saved.queue) ? saved.queue.filter(id => typeof id === "string" && trackOf(id)) : [];
          P.queue = ids.includes(P.nativeState.id) ? ids : [P.nativeState.id];
          P.pos = Math.max(0, P.queue.indexOf(P.nativeState.id));
          trackChanged();
        } else {
          restoreQueue(await call("get_player"));
        }
      }
      const h = window.BurdamixAndroid;
      if (h && typeof h.consumePermissionsRefresh === "function") {
        let grantedDuringBoot = false;
        try { grantedDuringBoot = !!h.consumePermissionsRefresh(); } catch (e) { /* safe */ }
        if (grantedDuringBoot) await loadLibrary(true);
      }
    } finally {
      P.ready = true;
      if (typeof S !== "undefined") {
        if (S.view === "start" && typeof window.renderStart === "function") window.renderStart();
        else if (S.view === "library" && typeof renderLibrary === "function") renderLibrary();
      }
    }
  },
  open: openLibrary,
  refresh: () => { P.libDirty = true; return loadLibrary(true); },            // for the picker of "Completar etiquetas"
  tracks: () => P.tracks,
  release: releaseFile,
};

/* ---------- Devices / Audio Output Switcher & LAN Connect ---------- */
async function renderDevicesPanel() {
  const localBox = $("#dev-local-list"), lanBox = $("#dev-lan-list");
  if (!localBox || !lanBox) return;
  const h = window.BurdamixAndroid;
  if (h && typeof h.currentAudioOutput === "function") {
    let cur = P.outputDevice;
    try { cur = JSON.parse(h.currentAudioOutput() || "{}") || P.outputDevice; } catch (e) { /* safe */ }
    localBox.innerHTML = `<button type="button" class="dev-item active" id="dev-android-out"><span><b>${esc(cur.label || "Salida del teléfono")}</b><br><small class="muted">Altavoz · Bluetooth · Carro · Cable</small></span><span class="badge ok">Cambiar</span></button>`;
    $("#dev-android-out").onclick = () => {
      if (typeof h.openAudioOutputSwitcher === "function") h.openAudioOutputSwitcher();
    };
  } else if (navigator.mediaDevices && typeof navigator.mediaDevices.enumerateDevices === "function") {
    let outs = [];
    try { outs = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === "audiooutput"); } catch (e) { /* safe */ }
    if (!outs.length) {
      localBox.innerHTML = '<p class="muted small">Altavoces predeterminados del sistema.</p>';
    } else {
      const activeId = P.sinkId || "default";
      localBox.innerHTML = outs.map((d, i) => `<button type="button" class="dev-item${d.deviceId === activeId ? " active" : ""}" data-sink="${esc(d.deviceId)}">
        <span>${esc(d.label || (d.deviceId === "default" ? "Salida predeterminada" : `Salida ${i + 1}`))}</span>${d.deviceId === activeId ? '<span class="badge ok">Activa</span>' : ""}</button>`).join("");
      $$("[data-sink]", localBox).forEach(btn => btn.onclick = async () => {
        const sid = btn.dataset.sink;
        P.sinkId = sid;
        for (const deckObj of P.decks) {
          if (deckObj && deckObj.el && typeof deckObj.el.setSinkId === "function") {
            try { await deckObj.el.setSinkId(sid); } catch (e) { /* unsupported sink */ }
          }
        }
        await refreshAudioOutputInfo(false);
        renderDevicesPanel();
      });
    }
  } else {
    localBox.innerHTML = '<p class="muted small">Salida predeterminada.</p>';
  }

  const st = await call("connect_status");
  if (!st || !st.enabled) {
    lanBox.innerHTML = '<p class="muted small">Control remoto Wi‑Fi desactivado en Ajustes.</p>';
    return;
  }
  const peers = st.peers || [];
  if (!peers.length) {
    lanBox.innerHTML = '<p class="muted small">No veo otro Burdamix abierto en este Wi‑Fi. Abre Burdamix en tu otro dispositivo o usa «Emparejar QR/PIN».</p>';
    return;
  }
  lanBox.innerHTML = peers.map(p => {
    const active = P.remotePeer && P.remotePeer.id === p.id;
    return `<button type="button" class="dev-item${active ? " active" : ""}" data-peer="${esc(p.id)}">
      <span><b>${esc(p.name)}</b> <small class="muted">(${p.platform === "android" ? "Móvil" : "PC"})</small></span>
      <span class="badge ${active ? "ok" : p.paired ? "" : "warn"}">${active ? "Activo" : p.paired ? "Pasar música" : "Emparejar"}</span></button>`;
  }).join("");
  $$("[data-peer]", lanBox).forEach(btn => btn.onclick = () => {
    const peer = peers.find(x => x.id === btn.dataset.peer);
    if (!peer) return;
    if (!peer.paired) return openConnectPairDialog(peer);
    handoffToPeer(peer);
  });
}

async function handoffToPeer(peer) {
  const cur = current();
  const queueItems = P.queue.slice(Math.max(0, P.pos), Math.max(0, P.pos) + 30).map(id => trackOf(id)).filter(Boolean);
  const snap = {
    track: cur,
    queue: queueItems.length ? queueItems : (cur ? [cur] : []),
    queue_index: 0,
    pos: currentTimeSec(),
    playing: isPlaying() || !!cur,
    volume: P.volume,
  };
  const r = await call("connect_handoff", peer.id, snap);
  if (!r || !r.ok) return toast((r && r.error) || "No pude transferir la reproducción.", true);
  if (isPlaying()) toggle();
  P.remotePeer = { id: peer.id, name: peer.name, url: peer.url };
  $("#remote-bar-text").textContent = `Reproduciendo en ${peer.name}`;
  $("#remote-bar").classList.remove("hidden");
  closePanels();
  toast(`Reproduciendo ahora en ${peer.name}.`);
  clearInterval(P.remoteStateTimer);
  P.remoteStateTimer = setInterval(pollRemoteStateOnce, 1500);
}

async function pollRemoteStateOnce() {
  if (!P.remotePeer) return;
  const st = await call("connect_remote_state", P.remotePeer.id);
  if (!st || !st.ok) return;
  const t = st.track;
  if (t && t.title) $("#remote-bar-text").textContent = `${st.playing ? "▶" : "❚❚"} ${t.title} · en ${P.remotePeer.name}`;
}

function stopRemoteMode() {
  if (!P.remotePeer) return;
  clearInterval(P.remoteStateTimer); P.remoteStateTimer = 0;
  P.remotePeer = null;
  $("#remote-bar").classList.add("hidden");
  toast("Reproducción devuelta a este dispositivo.");
}

async function showConnectPinDialog() {
  const dlg = $("#connect-dialog");
  if (!dlg) return;
  const info = await call("connect_begin_pair");
  if (!info || !info.ok) return toast((info && info.error) || "No pude iniciar emparejamiento.", true);
  dlg.innerHTML = `<div class="dialog-card tools-modal-card">
    <h3>Emparejar otro dispositivo</h3>
    <p class="muted small">Escanea este QR desde Burdamix en tu otro dispositivo o escribe su dirección y el PIN de 4 dígitos (válido 2 min):</p>
    <div class="sync-qr-box" style="justify-content:center"><img src="${info.qr_uri}" alt="QR Connect">
      <div><div style="font-size:28px;font-weight:700;letter-spacing:4px">${esc(info.pin)}</div><div class="muted small">${esc(info.url)}</div></div></div>
    <div class="btn-row"><button class="btn primary" id="conn-dlg-close" type="button">Cerrar</button></div>
  </div>`;
  dlg.classList.remove("hidden");
  $("#conn-dlg-close").onclick = () => dlg.classList.add("hidden");
  dlg.onclick = ev => { if (ev.target === dlg) dlg.classList.add("hidden"); };
}

function openConnectPairDialog(peer = null) {
  const dlg = $("#connect-dialog");
  if (!dlg) return;
  dlg.innerHTML = `<div class="dialog-card tools-modal-card">
    <h3>${peer ? `Emparejar con ${esc(peer.name)}` : "Emparejar dispositivo en Wi‑Fi"}</h3>
    <p class="muted small">Introduce el PIN de 4 dígitos o escanea el QR que muestra tu otro Burdamix.</p>
    <input id="conn-url-in" class="dialog-input" type="text" placeholder="http://192.168.x.x:puerto o burdamix-connect://…" value="${esc(peer ? peer.url : "")}">
    <input id="conn-pin-in" class="dialog-input" type="text" maxlength="4" placeholder="PIN de 4 dígitos" style="margin-top:8px">
    <div class="btn-row">
      ${typeof openQrScanner === "function" && typeof canScanQr === "function" && canScanQr() ? '<button class="btn" id="conn-scan-qr" type="button">Escanear QR</button>' : ""}
      <button class="btn" id="conn-dlg-cancel" type="button">Cancelar</button>
      <button class="btn primary" id="conn-dlg-go" type="button">Conectar</button>
    </div>
  </div>`;
  dlg.classList.remove("hidden");
  $("#conn-dlg-cancel").onclick = () => dlg.classList.add("hidden");
  dlg.onclick = ev => { if (ev.target === dlg) dlg.classList.add("hidden"); };
  const sc = $("#conn-scan-qr");
  if (sc) sc.onclick = () => openQrScanner(code => { $("#conn-url-in").value = code; dlg.classList.remove("hidden"); connectNow(code, ""); });
  const connectNow = async (u, pin) => {
    const r = await call("connect_pair", u, pin);
    if (!r || !r.ok) return toast((r && r.error) || "PIN incorrecto o sin respuesta.", true);
    dlg.classList.add("hidden");
    toast(`Emparejado con ${r.peer.name}.`);
    renderDevicesPanel();
  };
  $("#conn-dlg-go").onclick = () => connectNow($("#conn-url-in").value.trim(), $("#conn-pin-in").value.trim());
}

function applyIncomingHandoff(payload) {
  stopRemoteMode();
  const list = Array.isArray(payload.queue) && payload.queue.length ? payload.queue : (payload.track ? [payload.track] : []);
  if (!list.length) return;
  const resolvedIds = [];
  for (const item of list) {
    const local = P.tracks.find(t => norm(t.artist) === norm(item.artist) && norm(t.title) === norm(item.title));
    if (local) {
      resolvedIds.push(local.id);
    } else if (item.stream_url) {
      const synId = "remote:" + (item.id || Math.random().toString(36).slice(2));
      P.seen.set(synId, {
        id: synId, title: item.title || "Remoto", artist: item.artist || "", album: item.album || "",
        duration: item.duration || 0, cover: !!item.cover_url, cover_url: item.cover_url || "", url: item.stream_url,
      });
      resolvedIds.push(synId);
    }
  }
  if (!resolvedIds.length) return;
  const target = resolvedIds[0];
  P.qLimit = QUEUE_PAGE;
  P.original = [...resolvedIds]; P.queue = [...resolvedIds]; P.pos = 0;
  const tr = trackOf(target);
  if (tr && !String(tr.id).startsWith("remote:") && usingNative()) {
    loadNativeWindow(payload.playing !== false, Math.max(0, Math.round((payload.pos || 0) * 1000)));
    trackChanged();
  } else if (tr) {
    startTrack(tr, 0);
    if ((payload.pos || 0) > 1 && P.decks.length) {
      deck().el.addEventListener("loadedmetadata", () => { try { deck().el.currentTime = payload.pos; } catch (e) {} }, { once: true });
    }
  }
  renderQueue();
  toast("Reproducción transferida a este dispositivo.");
}

function startConnectLoops() {
  if (location.search.includes("demo") || P.connectPollTimer) return;
  P.connectPollTimer = setInterval(async () => {
    if (document.hidden) return;
    try {
      const cur = current();
      call("connect_report_state", {
        playing: isPlaying(),
        pos: currentTimeSec(),
        duration: durationSec(),
        volume: P.volume,
        track: cur ? { id: cur.id, title: cur.title, artist: cur.artist, album: cur.album, duration: cur.duration } : null,
        queue_count: P.queue.length,
      });
      const cmds = await call("connect_poll_commands");
      if (!Array.isArray(cmds)) return;
      for (const cmd of cmds) {
        if (cmd.action === "handoff") applyIncomingHandoff(cmd.payload || {});
        else if (cmd.action === "toggle") toggle();
        else if (cmd.action === "play") { if (!isPlaying()) toggle(); }
        else if (cmd.action === "pause") { if (isPlaying()) toggle(); }
        else if (cmd.action === "next") advance(false);
        else if (cmd.action === "prev") previous();
        else if (cmd.action === "seek") seek(Number((cmd.payload || {}).pos || 0));
        else if (cmd.action === "volume") setVolume(Number((cmd.payload || {}).volume ?? 0.8));
      }
    } catch (e) { /* ignore transient network polls */ }
  }, 2000);
}

/* A browser with ?demo has no program side: short generated tones stand in for the songs. */
function demoPlayerApi(art) {
  const demoPlays = [], demoOffsets = {}, demoScales = {}, demoVersions = {};
  const tone = (notes, seconds) => {
    const rate = 22050, n = rate * seconds, data = new DataView(new ArrayBuffer(44 + n * 2));
    const text = (o, s) => [...s].forEach((c, i) => data.setUint8(o + i, c.charCodeAt(0)));
    text(0, "RIFF"); data.setUint32(4, 36 + n * 2, true); text(8, "WAVEfmt "); data.setUint32(16, 16, true); data.setUint16(20, 1, true);
    data.setUint16(22, 1, true); data.setUint32(24, rate, true); data.setUint32(28, rate * 2, true); data.setUint16(32, 2, true); data.setUint16(34, 16, true);
    text(36, "data"); data.setUint32(40, n * 2, true);
    for (let i = 0; i < n; i++) {
      const t = i / rate, note = notes[Math.floor(t * 2) % notes.length], env = Math.min(1, t * 20, (seconds - t) * 20);
      const v = (Math.sin(2 * Math.PI * note * t) * .5 + Math.sin(2 * Math.PI * note * 2 * t) * .2 + Math.sin(2 * Math.PI * note / 2 * t) * .25) * env * .5;
      data.setInt16(44 + i * 2, v * 32767, true);
    }
    return URL.createObjectURL(new Blob([data], { type: "audio/wav" }));
  };
  const scales = [[220, 277, 330, 277], [196, 247, 294, 247], [262, 330, 392, 330], [174, 220, 262, 220], [233, 294, 349, 294], [247, 311, 370, 311]];
  const albums = [["After Hours", "The Weeknd"], ["MICRODOSIS", "Mora"], ["Starboy", "The Weeknd"], ["Cabernet", "Mora"], ["Hunting High and Low", "a-ha"],
    ["Back In Black", "AC/DC"], ["Slippery When Wet", "Bon Jovi"], ["The Wall", "Pink Floyd"], ["RADIO VENEZUELA", "Chino & Nacho"], ["Dream On", "Aerosmith"],
    ["Paranoid", "Black Sabbath"], ["Pa' Mi Gente", "Varios artistas"]];
  const playlists = [["Rock", ["Thunderstruck", "Crazy", "Paranoid", "Hells Bells", "Highway to Hell", "Livin' On A Prayer"]],
    ["Para correr", ["Blinding Lights", "Take On Me", "Eye of the Tiger", "Stronger", "Levitating"]], ["Noche", ["Volando", "Cabernet", "Sin Miedo", "Luna"]]];
  const cover = seed => art(`hsl(${seed * 47 % 360} 55% 36%)`, `hsl(${(seed * 47 + 55) % 360} 65% 60%)`);
  let tracks = null, saved = {}, likes = null;
  const mine = [];                                                       // the user's playlists, in memory
  const mySmart = [];                                                    // …and the smart ones
  let madeLists = 0;
  const collections = async () => {                                      // what the program side answers: liked ids (copies of a liked song count) and playlists
    if (!tracks) tracks = makeTracks();
    if (!likes) likes = new Set(tracks.filter(t => t.kind === "liked").map(t => t.id));
    const identity = t => `${t.artist}|${t.title}`;
    const known = new Set([...likes].map(id => tracks.find(t => t.id === id)).filter(Boolean).map(identity));
    const text = (t, r) => { const h = String(t[r.field] || "").toLowerCase(), w = String(r.value).toLowerCase(); return r.op === "is" ? h === w : r.op === "not_contains" ? !h.includes(w) : h.includes(w); };
    const pick = d => { const rs = d.rules.filter(r => ["artist", "album", "title"].includes(r.field)); return tracks.filter(t => !rs.length || (d.match === "all" ? rs.every(r => text(t, r)) : rs.some(r => text(t, r)))).slice(0, d.limit || 999).map(t => t.id); };
    const builtin = [{ id: "recent", name: "Recién añadidas", match: "all", rules: [{ field: "added_days", op: "lt", value: 30 }], sort: "recent", limit: 50, builtin: true, ids: tracks.slice(0, 9).map(t => t.id) },
      { id: "top", name: "Más escuchadas", match: "all", rules: [{ field: "plays", op: "gt", value: 0 }], sort: "plays", limit: 50, builtin: true, ids: tracks.slice(10, 22).map(t => t.id) },
      { id: "forgotten", name: "Olvidadas", match: "all", rules: [{ field: "added_days", op: "gt", value: 30 }, { field: "last_played_days", op: "gt", value: 90 }], sort: "oldest", limit: 50, builtin: true, ids: tracks.slice(30, 33).map(t => t.id) }];
    return { liked: tracks.filter(t => likes.has(t.id) || known.has(identity(t))).map(t => t.id), playlists: mine.map(p => ({ ...p, ids: [...p.ids] })),
      smart: [...builtin, ...mySmart.map(d => ({ ...d, builtin: false, ids: pick(d) }))] };
  };
  const tones = [], toneFor = i => tones[i] || (tones[i] = tone(scales[i], 24));      // six sounds shared by all the demo songs
  const makeTracks = () => {
    const list = []; let n = 0;
    const add = (title, artist, album, kind, group, number, seed) => {
      list.push({ id: "demo" + n, title, artist, album, duration: 24, cover: true, complete: n % 3 !== 0, number, disc: 1, kind, group,
        added: 5000 - n, url: toneFor(n % 6), cover_url: cover(seed) });
      n++;
    };
    albums.forEach(([album, artist], a) => [1, 2, 3].forEach(k => add(`${album} · pista ${k}`, artist, album, "album", album, k, a + 1)));
    playlists.forEach(([name, songs], p) => songs.forEach((title, k) => add(title, "Varios artistas", "", "playlist", name, k + 1, 20 + p * 5 + k)));
    ["Blinding Lights", "Save Your Tears", "Volando", "Mala Mía", "Sin Miedo"].forEach((title, k) => add(k < 2 ? `After Hours · pista ${k + 1}` : title, k < 2 ? "The Weeknd" : "Mora", "", "liked", "", 0, 40 + k));
    ["Starboy", "Sin título"].forEach((title, k) => add(title, k ? "" : "The Weeknd", "", "track", "", 0, 50 + k));
    return list;
  };
  return {
    library_list: async () => {
      if (!tracks) tracks = makeTracks();
      return { tracks };
    },
    library_delete: async ids => {
      const gone = (tracks || []).filter(t => ids.includes(t.id));
      tracks = (tracks || []).filter(t => !ids.includes(t.id));
      likes.forEach(id => { if (ids.includes(id)) likes.delete(id); });
      mine.forEach(p => { p.ids = p.ids.filter(id => !ids.includes(id)); });
      return { ok: true, deleted: gone.length, failed: [] };
    },
    stats_play: async (id, seconds) => { demoPlays.push({ id, seconds }); return { ok: true }; },
    stats_summary: async period => {
      const n = { week: 7, month: 30, year: 12, all: 12 }[period] || 12, days = period === "week" || period === "month";
      const labels = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"], months = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"];
      const series = Array.from({ length: n }, (_, i) => ({ date: String(i), label: days ? (period === "week" ? labels[i % 7] : String(i + 1)) : months[i % 12], minutes: Math.round((Math.sin(i * 1.7) + 1.2) * 40 * (days ? 1 : 6)) / 1 }));
      const some = (tracks || []).slice(0, 10).map((t, i) => ({ id: t.id, title: t.title, artist: t.artist, album: t.album, plays: 40 - i * 3 + demoPlays.length, seconds: (40 - i * 3) * 190 }));
      const artists = [...new Set(some.map(s => s.artist))].map((a, i) => ({ artist: a, plays: 90 - i * 11, seconds: (90 - i * 11) * 190 }));
      const albums = [...new Set(some.map(s => s.album))].slice(0, 6).map((a, i) => ({ album: a, artist: (some.find(s => s.album === a) || {}).artist, plays: 60 - i * 7, seconds: (60 - i * 7) * 190 }));
      return { period, plays: 214, seconds: 214 * 190, songs: some, artists, albums, series, streak: 5 };
    },
    share_make: async (ids, name, by) => (ids.length && name ? { ok: true, qr: true, tone: "#2f6fe0", dark: "#0b1a45", light: "#eef2fd", qr_uri: "data:image/svg+xml;utf8," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 33 33" shape-rendering="crispEdges"><rect width="33" height="33" fill="#eef2fd"/>' + Array.from({ length: 33 * 33 }, (_, i) => { const x = i % 33, y = Math.floor(i / 33), edge = (x < 11 && y < 11) || (x > 21 && y < 11) || (x < 11 && y > 21); return (edge ? (x % 10 === 4 || y % 10 === 4 || x % 10 < 2 || y % 10 < 2) : ((x * 7 + y * 13 + x * y) % 5 < 2)) ? `<rect x="${x}" y="${y}" width="1" height="1" fill="#0b1a45"/>` : ""; }).join("") + "</svg>"), code: "BURDAMIX1:eJxdjMEKgzAQRH9F9tJL0jQxTSJC8Q8KwWyMSEXEoCj-e2dvPQjDMDPvg8AagyBqPoGv3tL7W0WYgGAXuPLYrt5XRCuoo9S0CNN3aeHs1_oKCwCWwPEgQmaDSQ-bzO0Y3Jkb0yMLPJJvV4qnnYgPoM_OyrLcz-YoL2qa0g1Hdkkd1JHNCm5cYwpU1-XL8vPnu8-vDz-FX0Y", count: ids.length, qr: true } : { ok: false, error: "Ponle un nombre a la playlist antes de compartirla." }),
    share_read: async text => (String(text).includes("BURDAMIX1:") ? { ok: true, name: "Para el gimnasio", by: "Ana", total: 8, ids: (tracks || []).slice(0, 5).map(t => t.id), missing: [["Drake", "One Dance"], ["Dua Lipa", "Levitating"], ["Feid", "Normal"]] } : { ok: false, error: "Eso no parece un código de Burdamix. Empieza por «BURDAMIX1:»." }),
    share_read_picture: async () => ({ ok: false, error: "Esa imagen no es una tarjeta de Burdamix." }),
    share_read_file: async () => ({ ok: false, cancelled: true }),
    share_card_file: async () => ({ ok: true, path: "/cache/share/Noche.png" }),
    share_card_save: async () => ({ ok: true, path: "C:\Users\demo\tarjeta.png" }),
    playlist_export_m3u: async () => ({ ok: true, path: "C:\Users\demo\lista.m3u8" }),
    smart_save: async (def, id) => {
      if (!def.name) return { ok: false, error: "Ponle un nombre de hasta 80 letras." };
      if (id) { const at = mySmart.findIndex(s => s.id === id); mySmart[at] = { ...def, id }; return { ok: true, id }; }
      const made = "s" + (mySmart.length + 1); mySmart.push({ ...def, id: made }); return { ok: true, id: made };
    },
    smart_delete: async id => { const at = mySmart.findIndex(s => s.id === id); if (at < 0) return { ok: false, error: "Esa playlist inteligente no existe." }; mySmart.splice(at, 1); return { ok: true }; },
    lyrics_get: async id => {
      const n = [...String(id)].reduce((a, c) => a + c.charCodeAt(0), 0) % 3;
      if (n === 1) return { ok: false, none: true, error: "No encontré la letra de esta canción." };
      const words = ["Bajo las luces de la ciudad", "el tiempo se detiene un momento", "y tu voz me lleva lejos", "más allá del último tren", "", "dime si todavía me esperas", "que yo vuelvo a casa esta noche", "con el corazón en la mano"];
      if (n === 2) return { ok: true, synced: [], plain: words.join("\n"), manual: false };
      return { ok: true, synced: words.map((l, i) => [i * 3, l]), plain: words.join("\n"), manual: false, offset: demoOffsets[id] || 0, scale: demoScales[id] || 1, version: demoVersions[id] || 0, versions: 2, label: "Demo · 0:24" };
    },
    lyrics_sync: async (id, offset, scale) => { demoOffsets[id] = Math.round(offset * 4) / 4; demoScales[id] = Math.round(scale * 10000) / 10000; return { ok: true, offset: demoOffsets[id], scale: demoScales[id] }; },
    lyrics_version: async (id, index) => { demoVersions[id] = index; return { ok: true, synced: [[0, "Otra versión"], [4, "de la misma letra"], [9, "con otros tiempos"]], plain: "x", manual: false, offset: demoOffsets[id] || 0, scale: demoScales[id] || 1, version: index, versions: 2, label: "Demo 2 · 0:24" }; },
    lyrics_offset: async (id, seconds) => { demoOffsets[id] = Math.max(-30, Math.min(30, seconds)); return { ok: true, offset: demoOffsets[id] }; },
    lyrics_save: async (id, text) => (text.trim() ? { ok: true, synced: [], plain: text, manual: true } : { ok: false, none: true, error: "No encontré la letra de esta canción." }),
    collections_get: collections,
    like_toggle: async id => {
      const t = (tracks || []).find(x => x.id === id);
      if (!t) return { ok: false, error: "Esa canción ya no está en la biblioteca." };
      if ((await collections()).liked.includes(id)) { tracks.filter(x => `${x.artist}|${x.title}` === `${t.artist}|${t.title}`).forEach(x => likes.delete(x.id)); return { ok: true, liked: false }; }
      likes.add(id); return { ok: true, liked: true };
    },
    playlist_create: async (name, ids) => {
      name = String(name || "").trim().replace(/\s+/g, " ");
      if (!name) return { ok: false, error: "Ponle un nombre a la playlist." };
      const id = "mine" + (++madeLists); mine.push({ id, name, ids: (ids || []).filter((x, i, a) => a.indexOf(x) === i) });
      return { ok: true, id };
    },
    playlist_rename: async (pid, name) => { const p = mine.find(x => x.id === pid); name = String(name || "").trim(); if (!p || !name) return { ok: false, error: "Ponle un nombre a la playlist." }; p.name = name; return { ok: true }; },
    playlist_delete: async pid => { const at = mine.findIndex(x => x.id === pid); if (at >= 0) mine.splice(at, 1); return { ok: true }; },
    playlist_add: async (pid, ids) => { const p = mine.find(x => x.id === pid); if (!p) return { ok: false, error: "Esa playlist ya no existe." }; ids.forEach(i => { if (!p.ids.includes(i)) p.ids.push(i); }); return { ok: true }; },
    playlist_remove: async (pid, id) => { const p = mine.find(x => x.id === pid); if (p) p.ids = p.ids.filter(i => i !== id); return { ok: true }; },
    library_paths: async ids => ids.map(id => tracks && tracks.find(t => t.id === id)).filter(Boolean).map(t => `C:/Música/${t.artist ? t.artist + " - " : ""}${t.title}.mp3`),
    track_loudness: async () => ({ ok: true, gain_db: -2.5 }),
    profile_export: async () => ({ ok: true, filename: "burdamix-perfil-demo.json", json: JSON.stringify({ schema: 1, app: "Burdamix", likes: [], playlists: [], smart_playlists: [], stats_events: [], lyrics: {}, settings: {} }) }),
    profile_export_file: async () => ({ ok: true, filename: "burdamix-perfil-demo.json", json: JSON.stringify({ schema: 1, app: "Burdamix", likes: [], playlists: [] }) }),
    profile_import: async () => ({ ok: true, likes_added: 3, playlists_merged: 1, smart_added: 0, stats_added: 12, lyrics_added: 2, unmatched: 0 }),
    profile_import_file: async () => ({ ok: false, cancelled: true }),
    library_duplicates: async () => {
      const some = (tracks || []).slice(0, 2);
      return some.length === 2
        ? { ok: true, total_extra: 1, reclaim_mb: 3.4, groups: [{ label: `${some[0].artist} — ${some[0].title}`, items: [{ ...some[0], size_kb: 3600, keep: true }, { ...some[1], size_kb: 3480, keep: false }] }] }
        : { ok: true, total_extra: 0, reclaim_mb: 0, groups: [] };
    },
    library_resolve_duplicates: async pairs => ({ ok: true, removed: Array.isArray(pairs) ? pairs.length : 0, failed: 0, reclaimed_mb: 3.4 }),
    get_player: async () => saved,
    save_player: async data => { saved = JSON.parse(JSON.stringify(data)); return { ok: true }; },
  };
}
