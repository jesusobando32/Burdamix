/* The Android side of the player and background work: native Media3 ExoPlayer playback service,
   notifications/lock-screen controls, and KeepAliveService for downloads and tag jobs.
   Without `BurdamixAndroid` (desktop window, browser, ?demo) this file does nothing. */
(() => {
  const host = window.BurdamixAndroid;
  if (!host) return;
  const has = name => { try { return typeof host[name] === "function" || !!host[name]; } catch (e) { return false; } };

  /* ---------- notification permission & legacy sync fallback ---------- */
  let last = "", asked = false;

  const state = () => {
    const t = typeof current === "function" ? current() : null;
    if (!t) return { has: false };
    const playing = typeof isPlaying === "function" ? isPlaying() : false;
    const posSec = typeof currentTimeSec === "function" ? currentTimeSec() : (P.decks.length ? deck().el.currentTime : 0);
    const durSec = typeof durationSec === "function" ? durationSec() : (t.duration || 0);
    const el = P.decks.length ? deck().el : null;
    return {
      has: true, title: t.title || "", artist: t.artist || "", album: t.album || "", cover: t.cover_url || "",
      playing: playing, position: Math.round((posSec || 0) * 1000), duration: Math.round((durSec || 0) * 1000), shuffle: !!P.shuffle,
      userPaused: !playing && (!!(el && el.ended) || Date.now() - (P.askedAt || 0) < 2000),
    };
  };

  // Android 13+ hides notifications until the user allows them; explain once with a shortcut to settings.
  const checkNotifications = () => {
    if (asked || !has("notificationsEnabled")) return;
    asked = true;
    try {
      if (!host.notificationsEnabled()) {
        toast("Las notificaciones están desactivadas, así que no verás los controles de la música fuera de la app.", true,
          has("openNotificationSettings") ? { label: "Activar", run: () => host.openNotificationSettings() } : null);
      }
    } catch (e) { /* convenience check */ }
  };

  window.__nativeMedia = () => {
    if (window.NativePlayer) {
      if (typeof isPlaying === "function" && isPlaying()) checkNotifications();
      return;   // Media3 service manages notification and lock screen directly
    }
    if (!has("media")) return;
    let s;
    try { s = state(); } catch (e) { return; }
    if (s.has && s.playing) checkNotifications();
    const key = JSON.stringify({ ...s, position: Math.round(s.position / 1500) });
    if (key === last) return;
    last = key;
    try { host.media(JSON.stringify(s)); } catch (e) { /* notification is secondary */ }
  };

  window.__burdamixMedia = action => {
    if (action === "like") {
      if (typeof refreshCollections === "function") refreshCollections();
      return;
    }
    if (!current()) return;
    if (action === "play") { if (!isPlaying()) toggle(); }
    else if (action === "pause") { if (isPlaying()) toggle(); }
    else if (action === "toggle") toggle();
    else if (action === "next") advance(false);
    else if (action === "previous") previous();
    else if (action === "shuffle") setShuffle(!P.shuffle);
    else if (action.startsWith("seek:")) { const ms = Number(action.slice(5)); if (isFinite(ms)) seek(ms / 1000); }
  };

  window.__burdamixSharedText = text => {
    const clean = String(text || "").trim();
    if (!clean) return;
    const input = document.getElementById("link");
    if (typeof show === "function") show("home");
    if (input) {
      input.value = clean;
      input.dispatchEvent(new Event("input", { bubbles: true }));
      if (typeof submitLink === "function") submitLink();
    }
  };

  /* ---------- native Media3 player bridge ---------- */
  if (typeof host.nativePlayerAvailable === "function" && host.nativePlayerAvailable()) {
    const cmd = (name, payload) => {
      try { host.nativePlayerCommand(name, payload ? JSON.stringify(payload) : "{}"); } catch (e) { /* safe */ }
    };
    window.NativePlayer = {
      loadQueue: (ids, startIndex, autoPlay, startPosMs, shuffle, repeat) =>
        host.nativePlayerLoadQueue(JSON.stringify(ids || []), startIndex | 0, !!autoPlay, Math.max(0, Math.round(startPosMs || 0)), !!shuffle, String(repeat || "off")),
      updateOrder: (ids, newPos) => host.nativePlayerUpdateOrder(JSON.stringify(ids || []), newPos | 0),
      play: () => cmd("play"),
      pause: () => cmd("pause"),
      toggle: () => cmd("toggle"),
      next: () => cmd("next"),
      previous: () => cmd("previous"),
      jump: (index, fade) => cmd("jump", { index: index | 0, fade: fade | 0 }),
      seek: seconds => cmd("seek", { positionMs: Math.max(0, Math.round((seconds || 0) * 1000)) }),
      setRepeat: mode => cmd("repeat", { mode }),
      setShuffle: enabled => cmd("shuffle", { enabled: !!enabled }),
      setLiked: liked => cmd("liked", { liked: !!liked }),
      setNormalization: (on, gainDb) => cmd("normalize", { on: !!on, gainDb: Number(gainDb) || 0 }),
      setVolume: (volume, muted, fade) => cmd("volume", { volume: +volume, muted: !!muted, fade: fade === undefined ? 1 : +fade }),
      setCrossfade: seconds => cmd("crossfade", { seconds: seconds | 0 }),
      setEqualizer: (on, bands) => cmd("eq", { on: !!on, bands: Array.isArray(bands) ? bands : [] }),
      release: ids => cmd("release", { ids: Array.isArray(ids) ? ids : [] }),
      state: () => { try { return JSON.parse(host.nativePlayerState() || "{}"); } catch (e) { return { has: false }; } },
      diagnostics: () => { try { return JSON.parse(host.nativePlayerDiagnostics() || "{}"); } catch (e) { return {}; } },
    };

    window.__burdamixNativeState = raw => {
      try {
        const parsed = typeof raw === "string" ? JSON.parse(raw) : raw;
        if (parsed && typeof window.__onNativePlayerState === "function") {
          window.__onNativePlayerState(parsed);
        }
      } catch (e) { /* ignore malformed push */ }
    };
  }

  /* ---------- KeepAliveService while downloading or completing tags ---------- */
  if (has("keepAlive")) {
    let keeping = "", keepTimer = 0;
    const syncKeepAlive = () => {
      clearTimeout(keepTimer);
      let text = "", busy = false;
      try {
        if (typeof S !== "undefined" && S.running) {
          busy = true;
          const k = typeof counts === "function" ? counts() : null;
          text = k && k.ok ? `Descargando canciones… ${k.ok} listas` : "Descargando canciones…";
        } else if (typeof T !== "undefined" && (T.running || T.applying)) {
          busy = true;
          text = "Completando etiquetas…";
        }
      } catch (e) {
        if (typeof S !== "undefined" && S.running) { busy = true; text = "Descargando canciones…"; }
      }
      if (text !== keeping) {
        keeping = text;
        try { host.keepAlive(!!text, text); } catch (e) { /* keep-alive is best-effort */ }
      }
      keepTimer = setTimeout(syncKeepAlive, busy ? 1500 : 8000);
    };
    window.__syncKeepAlive = syncKeepAlive;
    document.addEventListener("visibilitychange", syncKeepAlive);
    syncKeepAlive();
  }
})();
