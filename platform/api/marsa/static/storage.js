/* Project Marsa storage script (HD-04 / FR-31..33), from the P1 spike.
 *
 * Served per request at <app>/t/<ticket>/_marsa/storage.js, with this
 * viewer's data already inside it, so the app's first read is instant and no
 * synchronous XHR is needed. It runs before any of the app's own scripts.
 *
 *  - window.localStorage   -> app store (shared or per-viewer, set by owner)
 *  - window.sessionStorage -> per-tab store on the platform (HD-12, S-8): kept for
 *                            this tab, survives a reload, ends with the session
 *  - document.cookie       -> page memory (the sandbox makes it throw)
 *  - indexedDB, showOpenFilePicker/showSaveFilePicker/showDirectoryPicker
 *                          -> hidden, so apps take their own fallbacks
 *  - window.marsa.store    -> platform storage API for new apps (FR-27)
 *
 * Read-only viewers: writes stay in page memory, no error, first refused write
 * is logged once.
 */
(function () {
  "use strict";
  var BOOT = __MARSA_BOOT__;
  var diag = { installed: {}, errors: [], replaceState: null, flushes: 0, refusedLogged: false };

  var ticket = BOOT.ticket;
  function apiBase() { return BOOT.appBase + "t/" + ticket + "/_marsa/api/"; }

  /* ---------- backing maps ---------- */
  var local = new Map();
  Object.keys(BOOT.data).forEach(function (k) { local.set(k, BOOT.data[k]); });
  var session = new Map();
  Object.keys(BOOT.session || {}).forEach(function (k) { session.set(k, BOOT.session[k]); });
  var cookies = new Map();

  function bytesOf(map) {
    var n = 0;
    map.forEach(function (v, k) { n += k.length + (typeof v === "string" ? v.length : JSON.stringify(v).length); });
    return n * 2; // UTF-16, as browsers count it
  }
  function quotaError() {
    try { return new DOMException("The quota has been exceeded.", "QuotaExceededError"); }
    catch (e) { var x = new Error("QuotaExceededError"); x.name = "QuotaExceededError"; return x; }
  }

  /* ---------- write queue (background, batched) ---------- */
  var queue = [];
  var timer = null;
  function enqueue(op) {
    if (!BOOT.canWrite) { logRefusedOnce(); return; }
    queue.push(op);
    if (!timer) timer = setTimeout(flush, 250);
  }
  // sessionStorage writes belong to this viewer's tab, so read-only viewers keep them too.
  function enqueueSession(op) {
    op.area = "session";
    queue.push(op);
    if (!timer) timer = setTimeout(flush, 250);
  }
  function post(path, body, keepalive) {
    // text/plain keeps this a "simple" CORS request: no preflight needed
    // (sandboxed pages send Origin: null; the API trusts the ticket only).
    return fetch(apiBase() + path, {
      method: "POST", body: JSON.stringify(body), keepalive: !!keepalive,
      headers: { "Content-Type": "text/plain" }, credentials: "omit", mode: "cors"
    }).then(function (r) {
      var nt = r.headers.get("X-Marsa-Ticket");
      if (nt) rotate(nt);
      return r.json().then(function (j) { if (!r.ok) throw j; return j; });
    });
  }
  function flush(keepalive) {
    clearTimeout(timer); timer = null;
    if (!queue.length) return Promise.resolve();
    var ops = queue; queue = [];
    if (!BOOT.canWrite) ops = ops.filter(function (o) { return o.area === "session"; });
    if (!ops.length) return Promise.resolve();
    diag.flushes++;
    return post("batch", { ops: ops }, keepalive).catch(function (e) {
      diag.errors.push("flush: " + JSON.stringify(e && (e.detail || e.message) || e));
      if (e && e.detail === "read only") {
        // The owner took write access away while the app was open: from now on this viewer only reads.
        BOOT.canWrite = false; queue = queue.concat(ops).filter(function (o) { return o.area === "session"; });
        return;
      }
      if (!keepalive) { queue = ops.concat(queue); }
    });
  }
  var refusedSent = false;
  function logRefusedOnce() {
    if (refusedSent) return; refusedSent = true; diag.refusedLogged = true;
    post("log", { event: "write_refused" }, true).catch(function () {});
  }
  addEventListener("pagehide", function () { flush(true); });
  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "hidden") flush(true); });

  /* ---------- ticket rotation (idle renewal) ---------- */
  function rotate(nt) {
    if (nt === ticket) return;
    var old = ticket; ticket = nt;
    // Keep the page URL on the fresh ticket so a later reload or lazy file load uses it.
    try {
      history.replaceState(history.state, "", location.href.replace("/t/" + old + "/", "/t/" + nt + "/"));
      // Some engines accept the call but leave the URL as it was; record what really happened.
      diag.replaceState = location.pathname.indexOf("/t/" + nt + "/") >= 0 ? "ok" : "ignored (URL unchanged)";
      diag.rotations = (diag.rotations || 0) + 1;
    } catch (e) { diag.replaceState = "failed: " + e.name; }
  }
  var lastRenew = Date.now();
  function maybeRenew() {
    if (Date.now() - lastRenew < BOOT.renewAfterMs) return;
    lastRenew = Date.now();
    post("renew", {}).catch(function () {});
  }
  ["pointerdown", "keydown"].forEach(function (t) { addEventListener(t, maybeRenew, { capture: true, passive: true }); });

  /* ---------- printing ---------- */
  // The app runs in a frame of the platform page: print the whole app, not the visible part of the frame.
  addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && String(e.key).toLowerCase() === "p") { e.preventDefault(); window.print(); }
  });

  /* ---------- Storage-compatible objects ---------- */
  function asString(v) { return v === null || v === undefined ? null : (typeof v === "string" ? v : JSON.stringify(v)); }
  function makeStorage(map, persist, quota) {
    var proto = (typeof Storage !== "undefined") ? Storage.prototype : Object.prototype;
    var target = Object.create(proto);
    var methods = {
      getItem: function (k) { k = String(k); return map.has(k) ? asString(map.get(k)) : null; },
      setItem: function (k, v) {
        k = String(k); v = String(v);
        var prev = map.get(k); map.set(k, v);
        if (quota && bytesOf(map) > quota) { if (prev === undefined) map.delete(k); else map.set(k, prev); throw quotaError(); }
        if (persist) persist({ op: "set", k: k, v: v });
      },
      removeItem: function (k) { k = String(k); if (map.delete(k) && persist) persist({ op: "remove", k: k }); },
      clear: function () { map.clear(); if (persist) persist({ op: "clear" }); },
      key: function (i) { var ks = Array.from(map.keys()); return i >= 0 && i < ks.length ? ks[i] : null; }
    };
    Object.keys(methods).forEach(function (m) {
      Object.defineProperty(target, m, { value: methods[m], configurable: true, writable: true, enumerable: false });
    });
    Object.defineProperty(target, "length", { get: function () { return map.size; }, configurable: true, enumerable: false });
    return new Proxy(target, {
      get: function (t, p) {
        if (typeof p === "symbol" || p in t) return Reflect.get(t, p);
        return map.has(p) ? asString(map.get(p)) : undefined;
      },
      set: function (t, p, v) {
        if (typeof p === "symbol" || Object.prototype.hasOwnProperty.call(methods, p) || p === "length") return true;
        methods.setItem(p, v); return true;
      },
      deleteProperty: function (t, p) { if (typeof p !== "symbol") methods.removeItem(p); return true; },
      has: function (t, p) { return p in t || map.has(p); },
      ownKeys: function () { return Array.from(map.keys()); },
      getOwnPropertyDescriptor: function (t, p) {
        if (typeof p === "string" && map.has(p)) return { value: asString(map.get(p)), writable: true, enumerable: true, configurable: true };
        return undefined;
      }
    });
  }

  function install(obj, name, value) {
    try {
      Object.defineProperty(obj, name, { configurable: true, enumerable: true, get: function () { return value; }, set: function () {} });
      var ok = obj[name] === value;
      diag.installed[name] = ok ? "ok" : "not applied";
      return ok;
    } catch (e) { diag.installed[name] = "failed: " + e.name; return false; }
  }
  function hide(obj, name) {
    if (!(name in obj)) { diag.installed[name] = "absent"; return; }
    try { delete obj[name]; } catch (e) {}
    if (name in obj && obj[name] !== undefined) install(obj, name, undefined);
    diag.installed[name] = (obj[name] === undefined) ? ("hidden" + ((name in obj) ? " (still 'in')" : "")) : "visible";
  }

  var localStore = makeStorage(local, enqueue, BOOT.quotaBytes);
  install(window, "localStorage", localStore);
  install(window, "sessionStorage", makeStorage(session, enqueueSession, BOOT.quotaBytes));

  // document.cookie throws SecurityError in an opaque-origin page; keep it in memory instead.
  try {
    Object.defineProperty(document, "cookie", {
      configurable: true,
      get: function () { var a = []; cookies.forEach(function (v, k) { a.push(k + "=" + v); }); return a.join("; "); },
      set: function (s) {
        var kv = String(s).split(";")[0]; var i = kv.indexOf("=");
        if (i > 0) cookies.set(kv.slice(0, i).trim(), kv.slice(i + 1).trim());
      }
    });
    diag.installed.cookie = "ok";
  } catch (e) { diag.installed.cookie = "failed: " + e.name; }

  ["indexedDB", "showOpenFilePicker", "showSaveFilePicker", "showDirectoryPicker"].forEach(function (n) { hide(window, n); });

  /* ---------- clipboard ---------- */
  // The async Clipboard API works in Safari but is refused in an opaque-origin
  // page by Chromium (NotAllowedError). Fall back to the older copy command,
  // which still works on a user click.
  function legacyCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = String(text);
    ta.setAttribute("readonly", "");
    ta.style.cssText = "position:fixed;top:0;left:0;opacity:0;pointer-events:none";
    (document.body || document.documentElement).appendChild(ta);
    var sel = document.getSelection(), prev = sel && sel.rangeCount ? sel.getRangeAt(0) : null;
    ta.select(); ta.setSelectionRange(0, ta.value.length);
    var ok = false;
    try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove();
    if (prev && sel) { sel.removeAllRanges(); sel.addRange(prev); }
    return ok;
  }
  try {
    var clip = navigator.clipboard;
    var nativeWrite = clip && clip.writeText ? clip.writeText.bind(clip) : null;
    var writeText = function (text) {
      // Native first (works in Safari); the copy command if the browser refuses it.
      var fallback = function (err) {
        if (legacyCopy(text)) { diag.clipboard = "legacy"; return; }
        throw err || new DOMException("Copy failed", "NotAllowedError");
      };
      if (!nativeWrite) { try { fallback(); return Promise.resolve(); } catch (e) { return Promise.reject(e); } }
      return nativeWrite(text).then(function () { diag.clipboard = "native"; }, fallback);
    };
    if (clip) Object.defineProperty(clip, "writeText", { configurable: true, writable: true, value: writeText });
    else install(navigator, "clipboard", { writeText: writeText });
    diag.installed.clipboard = "ok";
  } catch (e) { diag.installed.clipboard = "failed: " + e.name; }

  /* ---------- platform storage API (FR-27) ---------- */
  function parse(v) { if (typeof v !== "string") return v; try { return JSON.parse(v); } catch (e) { return v; } }
  window.marsa = Object.freeze({
    user: BOOT.user, canWrite: BOOT.canWrite, scope: BOOT.scope,
    store: Object.freeze({
      get: function (k) { return Promise.resolve(local.has(k) ? parse(local.get(k)) : null); },
      set: function (k, v) { local.set(String(k), JSON.stringify(v)); enqueue({ op: "set", k: String(k), v: JSON.stringify(v) }); return flush(); },
      remove: function (k) { local.delete(String(k)); enqueue({ op: "remove", k: String(k) }); return flush(); },
      list: function (prefix) { prefix = prefix || ""; return Promise.resolve(Array.from(local.keys()).filter(function (k) { return k.indexOf(prefix) === 0; })); },
      flush: function () { return flush(); }
    }),
    _diag: diag
  });
})();
