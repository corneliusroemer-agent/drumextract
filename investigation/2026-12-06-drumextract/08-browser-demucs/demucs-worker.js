// Module Web Worker: htdemucs two-stem (drums / no_drums) separation with onnxruntime-web.
// Equals `python -m demucs -n htdemucs --two-stems drums --shifts 0 --overlap 0.25` (float output,
// before the CLI's 16-bit writer).
//
// new Worker(new URL('./demucs-worker.js', import.meta.url), {type: 'module'})
// in : {cmd:'separate', left, right, sampleRate:44100, modelUrl | model(ArrayBuffer),
//       backend:'auto'|'webgpu'|'wasm', ortUrl?, wasmPaths?, numThreads?, overlap?}
// out: {type:'progress', stage:'model'|'separate', frac}
//      {type:'result', drums:[L,R], no_drums:[L,R], backend, ms, msModel, numThreads}  (Float32Arrays, transferred)
//      {type:'error', message}
// no_drums = bass + other + vocals (as demucs/separate.py writes it), not mix - drums.
import { SEG, NBINS, NFRAMES, specCaC, ispecCaC, trackStats, plan, WEIGHT, readSegment } from './demucs-dsp.js';

let ort = null;
let cached = { key: null, session: null, backend: null };

async function loadOrt(ortUrl, wasmPaths, numThreads) {
  if (!ort) {
    ort = await import(ortUrl || new URL('./ort/ort.webgpu.min.mjs', import.meta.url).href);
    ort = ort.default && ort.default.InferenceSession ? ort.default : ort;
  }
  if (wasmPaths) ort.env.wasm.wasmPaths = wasmPaths;
  const iso = self.crossOriginIsolated === true;
  ort.env.wasm.numThreads = numThreads || (iso ? Math.min(navigator.hardwareConcurrency || 4, 8) : 1);
  ort.env.wasm.simd = true;
  return ort;
}

async function hasWebGPU() {
  try { return !!(self.navigator.gpu && await navigator.gpu.requestAdapter()); } catch { return false; }
}

async function fetchModel(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`model fetch ${r.status} ${url}`);
  const total = +r.headers.get('content-length') || 0;
  if (!r.body || !total) return new Uint8Array(await r.arrayBuffer());
  const reader = r.body.getReader();
  const buf = new Uint8Array(total);
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf.set(value, got); got += value.length;
    postMessage({ type: 'progress', stage: 'model', frac: got / total });
  }
  return got === total ? buf : buf.subarray(0, got);
}

async function getSession(msg) {
  const want = msg.backend || 'auto';
  const key = `${msg.modelUrl || 'buffer'}|${want}`;
  if (cached.key === key) return cached;
  const bytes = msg.model ? new Uint8Array(msg.model) : await fetchModel(msg.modelUrl);
  const tryEPs = [];
  if (want === 'webgpu' || (want === 'auto' && await hasWebGPU())) tryEPs.push('webgpu');
  if (want !== 'webgpu') tryEPs.push('wasm');
  let lastErr;
  for (const ep of tryEPs) {
    try {
      const session = await ort.InferenceSession.create(bytes, {
        executionProviders: [ep],
        graphOptimizationLevel: 'all',
      });
      cached = { key, session, backend: ep };
      return cached;
    } catch (e) { lastErr = e; }
  }
  throw lastErr;
}

async function separate(msg) {
  const t0 = performance.now();
  const { left, right } = msg;
  if ((msg.sampleRate || 44100) !== 44100) throw new Error('resample to 44100 Hz first');
  await loadOrt(msg.ortUrl, msg.wasmPaths, msg.numThreads);
  const { session, backend } = await getSession(msg);
  const tModel = performance.now();

  const L = left.length;
  const { mean, std } = trackStats(left, right);
  const chunks = plan(L, msg.overlap ?? 0.25);
  const out = [0, 1].map(() => [new Float32Array(L), new Float32Array(L)]); // [stem][ch]
  const sumW = new Float32Array(L);
  const seg = [new Float32Array(SEG), new Float32Array(SEG)];
  const mixBuf = new Float32Array(2 * SEG);
  const specBuf = new Float32Array(4 * NBINS * NFRAMES);
  const acc = [new Float64Array(SEG), new Float64Array(SEG)];

  for (let ci = 0; ci < chunks.length; ci++) {
    const { offset, clen, start, trim } = chunks[ci];
    readSegment(left, right, start, mean, std, seg);
    mixBuf.set(seg[0], 0); mixBuf.set(seg[1], SEG);
    specCaC(seg, specBuf);
    const res = await session.run({
      mix: new ort.Tensor('float32', mixBuf, [1, 2, SEG]),
      spec: new ort.Tensor('float32', specBuf, [1, 4, NBINS, NFRAMES]),
    });
    const specOut = await res.spec_out.getData();
    const waveOut = await res.wave_out.getData(); // (1, 2 stems, 2 ch, SEG)
    for (let s = 0; s < 2; s++) {
      ispecCaC(specOut, s, acc);
      for (let c = 0; c < 2; c++) {
        const o = out[s][c], a = acc[c], wo = (s * 2 + c) * SEG;
        for (let n = 0; n < clen; n++) o[offset + n] += WEIGHT[n] * (a[trim + n] + waveOut[wo + trim + n]);
      }
    }
    for (let n = 0; n < clen; n++) sumW[offset + n] += WEIGHT[n];
    res.spec_out.dispose?.(); res.wave_out.dispose?.();
    postMessage({ type: 'progress', stage: 'separate', frac: (ci + 1) / chunks.length });
  }
  // undo track normalisation; no_drums is the sum of 3 sources, each de-normalised (3 * mean)
  for (let s = 0; s < 2; s++) {
    const m = s === 0 ? mean : 3 * mean;
    for (let c = 0; c < 2; c++) {
      const o = out[s][c];
      for (let i = 0; i < L; i++) o[i] = (o[i] / sumW[i]) * std + m;
    }
  }
  const t1 = performance.now();
  return {
    type: 'result', drums: out[0], no_drums: out[1], backend,
    ms: t1 - t0, msModel: tModel - t0, numThreads: ort.env.wasm.numThreads,
    crossOriginIsolated: self.crossOriginIsolated === true,
  };
}

self.onmessage = async (e) => {
  const msg = e.data;
  if (msg.cmd !== 'separate') return;
  try {
    const r = await separate(msg);
    postMessage(r, [...r.drums, ...r.no_drums].map((a) => a.buffer));
  } catch (err) {
    postMessage({ type: 'error', message: String(err && err.stack || err) });
  }
};
