// Cross-origin isolation status for the page or a worker. ES module, no dependencies.
//   import { isolation } from "./isolation.js?v=95184f40de";
//   const { isolated, threads, reason } = isolation();
//   ort.env.wasm.numThreads = threads;
// threads follows onnxruntime-web's own default (min(4, ceil(cores/2))) unless maxThreads is given.

export function isolation({ maxThreads } = {}) {
  const g = globalThis;
  const cores = (g.navigator && g.navigator.hardwareConcurrency) || 1;
  const sab = typeof g.SharedArrayBuffer === "function";
  const isolated = g.crossOriginIsolated === true && sab;
  const cap = maxThreads ?? Math.min(4, Math.ceil(cores / 2));
  const threads = isolated ? Math.max(1, Math.min(cap, cores)) : 1;
  let reason = "isolated";
  if (!isolated) {
    const q = g.location ? new URLSearchParams(g.location.search) : null;
    if (q && q.has("nocoi")) reason = "disabled by ?nocoi";
    else if (g.isSecureContext === false) reason = "not a secure context (needs https or localhost)";
    else if (g.document && !(g.navigator && g.navigator.serviceWorker)) reason = "service workers unavailable (private mode or blocked)";
    else if (g.document && !g.navigator.serviceWorker.controller) reason = "isolation service worker not active yet";
    else reason = "page is not cross-origin isolated";
  }
  return { isolated, threads, cores, reason };
}

// Resolves once the page is controlled by the isolation service worker, or false after timeoutMs.
// Use it to avoid starting heavy work on the first visit, where coi-serviceworker reloads the page.
export function waitForIsolation(timeoutMs = 3000) {
  const g = globalThis;
  if (g.crossOriginIsolated) return Promise.resolve(true);
  if (!g.navigator || !g.navigator.serviceWorker || !g.isSecureContext) return Promise.resolve(false);
  if (new URLSearchParams(g.location.search).has("nocoi")) return Promise.resolve(false);
  return new Promise((resolve) => setTimeout(() => resolve(g.crossOriginIsolated === true), timeoutMs));
}
