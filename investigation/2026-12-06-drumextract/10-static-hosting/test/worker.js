// Module worker: imports ORT with a relative URL, takes the model from modelcache, runs it.
import { isolation } from "./isolation.js";
import * as mc from "./modelcache.js";

self.onmessage = async (ev) => {
  const { build = "wasm", threads: forced, runs = 5, explicitPaths = false } = ev.data;
  try {
    const ort = await import(build === "webgpu" ? "./vendor/ort/ort.webgpu.min.mjs" : "./vendor/ort/ort.wasm.min.mjs");
    const iso = isolation();
    ort.env.wasm.numThreads = forced ?? iso.threads;
    // Default (unset) resolves the .mjs/.wasm next to the ort module itself; explicit form for docs/vendor/ort/:
    if (explicitPaths) ort.env.wasm.wasmPaths = new URL("./vendor/ort/", import.meta.url).href;
    const m = await mc.loadManifest("./models/manifest.json");
    const info = {};
    const buf = await mc.getModel(m, "matmul.onnx", { info, onProgress: (done, total) => self.postMessage({ type: "progress", done, total }) });
    const t0 = performance.now();
    const s = await ort.InferenceSession.create(buf, { executionProviders: ["wasm"] });
    const tCreate = performance.now() - t0;
    const x = new ort.Tensor("float32", Float32Array.from({ length: 256 * 1024 }, (_, i) => Math.sin(i)), [256, 1024]);
    await s.run({ X: x }); // warm-up
    const t1 = performance.now();
    let y;
    for (let i = 0; i < runs; i++) y = await s.run({ X: x });
    const msPerRun = (performance.now() - t1) / runs;
    self.postMessage({
      type: "done", build, iso, numThreads: ort.env.wasm.numThreads, workerIsolated: self.crossOriginIsolated,
      createMs: Math.round(tCreate), msPerRun: Math.round(msPerRun * 10) / 10, y0: y.Y.data.reduce((a, v) => a + v, 0), modelSource: info.source,
    });
  } catch (e) {
    self.postMessage({ type: "error", message: String(e && e.stack || e) });
  }
};
