/* The Android side of the player: Media3 ExoPlayer native service + notification/lock screen controls.
   Without `BurdamixAndroid` (desktop window, a browser, ?demo) this file does nothing. */
(() => {
  const host = window.BurdamixAndroid;
  if (!host || typeof host.media !== "function") return;
  let last = "";

  const state = () => {
    const t = typeof current === "function" ? current() : null;
    if (!t) return { has: false };
    const playing = typeof isPlaying === "function" ? isPlaying() : false;
    const posSec = typeof currentTimeSec === "function" ? currentTimeSec() : (P.decks.length ? deck().el.currentTime : 0);
    const durSec = typeof durationSec === "function" ? durationSec() : (t.duration || 0);
    return {
      has: true, title: t.title || "", artist: t.artist || "", album: t.album || "", cover: t.cover_url || "",
      playing: playing, position: Math.round((posSec || 0) * 1000), duration: Math.round((durSec || 0) * 1000), shuffle: !!P.shuffle,
    };
  };

  // Legacy notification sync fallback (also verified by test_android_static.py)
  window.__nativeMedia = () => {
    if (window.NativePlayer) return;   // Media3 service manages notification and lock screen directly
    let s;
    try { s = state(); } catch (e) { return; }
    const key = JSON.stringify({ ...s, position: Math.round(s.position / 1500) });
    if (key === last) return;
    last = key;
    try { host.media(JSON.stringify(s)); } catch (e) { /* notification is secondary */ }
  };

  // Notification/headset fallback when Media3 actions pass back to WebView
  window.__burdamixMedia = action => {
    if (!current()) return;
    if (action === "play") { if (!isPlaying()) toggle(); }
    else if (action === "pause") { if (isPlaying()) toggle(); }
    else if (action === "toggle") toggle();
    else if (action === "next") advance(false);
    else if (action === "previous") previous();
    else if (action === "shuffle") setShuffle(!P.shuffle);
    else if (action.startsWith("seek:")) { const ms = Number(action.slice(5)); if (isFinite(ms)) seek(ms / 1000); }
  };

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
})();
