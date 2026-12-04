/* The Android side of window.pywebview. Inside the Android app the page is shown by a WebView that exposes `BurdamixAndroid`
   (methods() and call(), see MainActivity). This file builds the same `window.pywebview.api` the desktop window has, so app.js
   does not know the difference: each function returns a promise that the program answers later through __burdamixReply.
   Without `BurdamixAndroid` (desktop window, a browser, ?demo) it does nothing. Loaded before app.js. */
(function () {
  if (typeof window === "undefined" || !window.BurdamixAndroid) return;
  // mobile.css hides what has no meaning on a phone immediately, even before methods() responds.
  if (window.document && window.document.documentElement) window.document.documentElement.classList.add("android");
  const host = window.BurdamixAndroid;
  const waiting = new Map();
  let last = 0;

  window.__burdamixReply = function (id, envelope) {
    const entry = waiting.get(String(id));
    if (!entry) return;
    waiting.delete(String(id));
    const answer = JSON.parse(envelope);
    if (answer.ok) return entry.resolve(answer.value);
    const error = new Error(answer.error.message);
    error.name = answer.error.name;
    entry.reject(error);
  };

  let ready = false, bootTimer = 0;

  const showBootError = error => {
    if (typeof clearTimeout === "function") clearTimeout(bootTimer);
    if (ready) return;
    if (typeof console !== "undefined" && typeof console.error === "function") console.error("BurdamixAndroid init failed:", error);
    if (typeof document === "undefined") return;
    const mount = () => {
      if (ready || document.getElementById("android-boot-error")) return;
      const splash = document.getElementById("splash");
      if (splash) splash.classList.add("gone");
      const box = document.createElement("div");
      box.id = "android-boot-error";
      box.style.cssText = "position:fixed;inset:0;z-index:999;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;padding:24px;text-align:center;background:#0a0d0b;color:#eef2ee;font-family:system-ui,sans-serif;";
      const title = document.createElement("b");
      title.style.fontSize = "18px";
      title.textContent = "No pude iniciar el motor de Burdamix";
      const detail = document.createElement("p");
      detail.style.cssText = "margin:0;max-width:340px;font-size:14px;opacity:.78;word-break:break-word;";
      detail.textContent = (error && error.message) ? String(error.message).slice(0, 220) : "Error interno al arrancar Python.";
      const retry = document.createElement("button");
      retry.type = "button";
      retry.textContent = "Reintentar";
      retry.style.cssText = "padding:12px 22px;border-radius:999px;border:0;background:var(--accent,#b5ef4a);color:#0a0d0b;font-weight:700;font-size:15px;";
      retry.onclick = () => location.reload();
      box.append(title, detail, retry);
      document.body.append(box);
    };
    if (document.body) mount();
    else if (typeof document.addEventListener === "function") document.addEventListener("DOMContentLoaded", mount, { once: true });
  };

  const finishBridge = methodNames => {
    if (ready) return;
    ready = true;
    if (typeof clearTimeout === "function") clearTimeout(bootTimer);
    if (typeof document !== "undefined") {
      const oldErr = document.getElementById("android-boot-error");
      if (oldErr) oldErr.remove();
    }
    const api = {};
    for (const name of (Array.isArray(methodNames) ? methodNames : [])) {
      api[name] = (...args) => new Promise((resolve, reject) => {
        const id = String(++last);
        waiting.set(id, { resolve, reject });
        try { host.call(id, name, JSON.stringify(args)); }
        catch (error) { waiting.delete(id); reject(error); }
      });
    }
    window.pywebview = { platform: "android", api };
    window.dispatchEvent(new Event("pywebviewready"));
  };

  window.__burdamixBridgeReady = methodsJson => {
    try { finishBridge(JSON.parse(methodsJson)); }
    catch (error) { showBootError(error); }
  };
  window.__burdamixBridgeError = msg => showBootError(new Error(msg || "Error interno al arrancar Python."));

  if (typeof host.initBridge === "function") {
    if (typeof setTimeout === "function") {
      bootTimer = setTimeout(() => {
        if (!ready) showBootError(new Error("El motor de Python tardó demasiado en iniciar."));
      }, 95000);
    }
    try {
      host.initBridge();
    } catch (error) {
      showBootError(error);
    }
  } else {
    try {
      finishBridge(JSON.parse(host.methods()));
    } catch (error) {
      showBootError(error);
    }
  }

  window.__burdamixShortcut = function (name) {
    const run = () => {
      if (typeof show !== "function" || typeof P === "undefined") {
        setTimeout(run, 180);
        return;
      }
      if (name === "search") {
        show("home");
        const inp = document.getElementById("link");
        if (inp) inp.focus();
      } else if (name === "library") {
        show("library");
      } else if (name === "liked_shuffle") {
        show("library");
        const go = () => {
          if (typeof L !== "undefined" && typeof playList === "function") {
            const ids = (P.tracks || []).filter(t => L.liked.has(t.id)).map(t => t.id);
            if (ids.length) { P.shuffle = true; playList(ids, ids[Math.floor(Math.random() * ids.length)]); return; }
          }
          setTimeout(go, 220);
        };
        go();
      } else if (name === "resume") {
        show("library");
        const go = () => {
          if (typeof toggle === "function" && typeof isPlaying === "function" && P.tracks && P.tracks.length) {
            if (!isPlaying()) toggle();
            return;
          }
          setTimeout(go, 220);
        };
        go();
      }
    };
    run();
  };
})();
