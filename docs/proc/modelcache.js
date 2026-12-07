// Model download + Cache API storage for DrumExtract's static site. ES module, works in a page or a worker.
//
//   import * as mc from "./modelcache.js?v=6094bb9a31";
//   const m = await mc.loadManifest("models/manifest.json", { modelBase: cfg.modelBase });
//   const s = await mc.status(m);                 // { files:[{name,size,cached}], bytesToDownload, storage }
//   const buf = await mc.getModel(m, "htdemucs.onnx", { onProgress: (done, total) => ... });
//   await mc.evictStale(m);                       // drop old versions and old cache names
//
// manifest.json: { "version": 1, "files": { "<name>": { "size": <bytes>, "sha256": "<hex>" } } }
// Files are fetched from modelBase + name (modelBase relative to the manifest URL, or absolute,
// e.g. "https://huggingface.co/<user>/<repo>/resolve/<commit>/"). The cache key carries the sha256,
// so a changed file is a new key and the old one is removed by evictStale().
// fileBases: { "<name>": "<base>" } overrides modelBase per file (e.g. Demucs from Hugging Face,
// the small models same-origin). Keep all models in one manifest: evictStale() drops what is not in it.

export const CACHE_PREFIX = "drumextract-models-";
export const CACHE_NAME = CACHE_PREFIX + "v1";

export async function loadManifest(manifestUrl, { modelBase, fileBases = {} } = {}) {
  const url = new URL(manifestUrl, globalThis.location.href);
  const r = await fetch(url, { cache: "no-cache" });
  if (!r.ok) throw new Error(`manifest ${url}: HTTP ${r.status}`);
  const j = await r.json();
  const base = new URL(modelBase ?? j.modelBase ?? "./", url);
  const files = {};
  for (const [name, f] of Object.entries(j.files)) {
    if (!/^[0-9a-f]{64}$/.test(f.sha256) || !(f.size > 0)) throw new Error(`manifest entry ${name} needs size and sha256`);
    const src = new URL(name, fileBases[name] ? new URL(fileBases[name], url) : base).href;
    files[name] = { name, size: f.size, sha256: f.sha256, url: src, key: cacheKey(src, f.sha256) };
  }
  return { version: j.version, base: base.href, files };
}

function cacheKey(src, sha256) {
  const u = new URL(src);
  u.searchParams.set("sha256", sha256);
  return u.href;
}

function entry(manifest, name) {
  const e = manifest.files[name];
  if (!e) throw new Error(`model ${name} is not in the manifest`);
  return e;
}

export async function storageInfo() {
  const s = globalThis.navigator && navigator.storage;
  const out = { usage: null, quota: null, persisted: null, cacheApi: typeof caches !== "undefined" };
  if (s && s.estimate) Object.assign(out, await s.estimate().then(({ usage, quota }) => ({ usage, quota })).catch(() => ({})));
  if (s && s.persisted) out.persisted = await s.persisted().catch(() => null);
  return out;
}

// Ask the browser not to evict the cache under storage pressure. Chrome decides silently
// (grants for installed/bookmarked/engaged sites), Firefox shows a prompt: call it from a user gesture.
export async function requestPersist() {
  const s = globalThis.navigator && navigator.storage;
  if (!s || !s.persist) return false;
  return s.persist().catch(() => false);
}

async function openCache() {
  if (typeof caches === "undefined") return null; // e.g. insecure context
  try { return await caches.open(CACHE_NAME); } catch { return null; } // Firefox private mode throws
}

export async function isCached(manifest, name) {
  const e = entry(manifest, name);
  const c = await openCache();
  if (!c) return false;
  return !!(await c.match(e.key));
}

// What the UI shows before the first run: per-file size and whether it is cached, plus storage headroom.
export async function status(manifest, names = Object.keys(manifest.files)) {
  const files = [];
  for (const n of names) {
    const e = entry(manifest, n);
    files.push({ name: n, size: e.size, cached: await isCached(manifest, n) });
  }
  const bytesToDownload = files.filter((f) => !f.cached).reduce((a, f) => a + f.size, 0);
  const storage = await storageInfo();
  const free = storage.quota != null ? storage.quota - storage.usage : null;
  return { files, bytesToDownload, totalBytes: files.reduce((a, f) => a + f.size, 0), storage, fitsInQuota: free == null ? null : free > bytesToDownload * 1.1 };
}

export async function sha256Hex(buf) {
  const d = await crypto.subtle.digest("SHA-256", buf);
  return Array.from(new Uint8Array(d), (b) => b.toString(16).padStart(2, "0")).join("");
}

// Returns an ArrayBuffer with the model bytes. From the cache when present, else downloaded with
// progress, verified against the manifest sha256 and stored. Result field `source` on the returned
// info object says which ("cache" | "network"); `stored` says whether it went into the cache.
export async function getModel(manifest, name, { onProgress, signal, priority, verifyCached = false, info = {} } = {}) {
  const e = entry(manifest, name);
  const c = await openCache();
  if (c) {
    const hit = await c.match(e.key);
    if (hit) {
      const buf = await hit.arrayBuffer();
      const ok = buf.byteLength === e.size && (!verifyCached || (await sha256Hex(buf)) === e.sha256);
      if (ok) {
        onProgress && onProgress(e.size, e.size);
        Object.assign(info, { source: "cache", stored: true });
        return buf;
      }
      await c.delete(e.key); // truncated or corrupt: fetch again
    }
  }
  const buf = await download(e, { onProgress, signal, priority });
  const got = await sha256Hex(buf);
  if (got !== e.sha256) throw new Error(`${name}: sha256 mismatch (got ${got}, manifest ${e.sha256})`);
  let stored = false, storeError = null;
  if (c) {
    try {
      await c.put(e.key, new Response(buf, { headers: { "content-type": "application/octet-stream", "content-length": String(e.size), "x-sha256": e.sha256 } }));
      stored = true;
    } catch (err) {
      storeError = err && err.name; // QuotaExceededError: the model still runs, it is just downloaded again next time
    }
  }
  Object.assign(info, { source: "network", stored, storeError });
  return buf;
}

// Streams into one preallocated buffer of manifest size. Content-Length is not used as the total:
// GitHub Pages gzips .onnx/.wasm, so Content-Length is the compressed size while the stream
// yields decompressed bytes.
async function download(e, { onProgress, signal, priority }) {
  const r = await fetch(e.url, { signal, cache: "no-store", credentials: "omit", mode: "cors", ...(priority ? { priority } : {}) });
  if (!r.ok) throw new Error(`${e.name}: HTTP ${r.status} from ${e.url}`);
  const out = new Uint8Array(e.size);
  let done = 0;
  if (!r.body) {
    const b = new Uint8Array(await r.arrayBuffer());
    if (b.byteLength !== e.size) throw new Error(`${e.name}: got ${b.byteLength} bytes, manifest says ${e.size}`);
    out.set(b);
    onProgress && onProgress(e.size, e.size);
    return out.buffer;
  }
  const reader = r.body.getReader();
  let last = 0;
  for (;;) {
    const { done: end, value } = await reader.read();
    if (end) break;
    if (done + value.byteLength > e.size) { reader.cancel(); throw new Error(`${e.name}: more bytes than the manifest size ${e.size}`); }
    out.set(value, done);
    done += value.byteLength;
    const now = Date.now();
    if (onProgress && (now - last > 100 || done === e.size)) { last = now; onProgress(done, e.size); }
  }
  if (done !== e.size) throw new Error(`${e.name}: got ${done} bytes, manifest says ${e.size}`);
  return out.buffer;
}

// Deletes cache entries that are not in the current manifest and caches with an older name.
export async function evictStale(manifest) {
  if (typeof caches === "undefined") return { deletedEntries: 0, deletedCaches: [] };
  const deletedCaches = [];
  for (const n of await caches.keys()) {
    if (n.startsWith(CACHE_PREFIX) && n !== CACHE_NAME) { await caches.delete(n); deletedCaches.push(n); }
  }
  const c = await openCache();
  let deletedEntries = 0;
  if (c) {
    const keep = new Set(Object.values(manifest.files).map((e) => e.key));
    for (const req of await c.keys()) if (!keep.has(req.url)) { await c.delete(req); deletedEntries++; }
  }
  return { deletedEntries, deletedCaches };
}

export async function clearAll() {
  if (typeof caches === "undefined") return;
  for (const n of await caches.keys()) if (n.startsWith(CACHE_PREFIX)) await caches.delete(n);
}

export function formatBytes(n) {
  return n >= 1e9 ? (n / 1e9).toFixed(2) + " GB" : n >= 1e6 ? (n / 1e6).toFixed(1) + " MB" : n >= 1e3 ? (n / 1e3).toFixed(0) + " kB" : n + " B";
}
