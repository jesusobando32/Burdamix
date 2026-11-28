/* The Android side of window.pywebview. Inside the Android app the page is shown by a WebView that exposes `BurdamixAndroid`
   (methods() and call(), see MainActivity). This file builds the same `window.pywebview.api` the desktop window has, so app.js
   does not know the difference: each function returns a promise that the program answers later through __burdamixReply.
   Without `BurdamixAndroid` (desktop window, a browser, ?demo) it does nothing. Loaded before app.js. */
(function () {
  if (typeof window === "undefined" || !window.BurdamixAndroid) return;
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

  const api = {};
  for (const name of JSON.parse(host.methods())) {
    api[name] = (...args) => new Promise((resolve, reject) => {
      const id = String(++last);
      waiting.set(id, { resolve, reject });
      try { host.call(id, name, JSON.stringify(args)); }
      catch (error) { waiting.delete(id); reject(error); }
    });
  }
  // mobile.css hides what has no meaning on a phone (opening or choosing folders, picking files from disk).
  if (window.document && window.document.documentElement) window.document.documentElement.classList.add("android");
  window.pywebview = { platform: "android", api };
  window.dispatchEvent(new Event("pywebviewready"));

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
