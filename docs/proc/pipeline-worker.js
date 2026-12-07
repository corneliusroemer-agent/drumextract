// Module worker: the whole in-browser pipeline for one song.
//   Demucs (WebGPU, else WASM) -> ADTOF on the drum stem (WASM) -> beats (JS fallback) -> tempo map + grids.
//
// in : {cmd:'run', left, right (Float32Array, 44.1 kHz), backend:'auto'|'webgpu'|'wasm', numThreads?,
//       manifestUrl, modelBase?, fileBases?, ortUrl}
// out: {type:'progress', stage, frac, info?}
//      {type:'stage', stage, ms}                       a stage finished
//      {type:'result', drums:[L,R], no_drums:[L,R], hits, analysis, grids, backend, numThreads, isolated, timings}
//      {type:'error', message}
import * as mc from './modelcache.js?v=6094bb9a31';
import { separate } from './demucs.js?v=6094bb9a31';
import { transcribe, downmix } from './adtof.js?v=6094bb9a31';
import { track } from './beats.js?v=6094bb9a31';
import { TempoMap } from './grid.js?v=6094bb9a31';
import { gridFrom, RESOLUTIONS } from './export.js?v=6094bb9a31';

export const DEMUCS = 'htdemucs_2s_w16.onnx', ADTOF = 'adtof_frame_rnn.onnx';
let ort = null, manifest = null;
const sessions = {};          // demucs: {session, backend}, adtof: {bytes}
const post = (m, t) => postMessage(m, t || []);

async function loadOrt(ortUrl, numThreads) {
  if (!ort) {
    const m = await import(ortUrl);
    ort = m.default && m.default.InferenceSession ? m.default : m;
    ort.env.wasm.wasmPaths = new URL('./', ortUrl).href;
    ort.env.wasm.simd = true;
  }
  const iso = self.crossOriginIsolated === true && typeof SharedArrayBuffer === 'function';
  ort.env.wasm.numThreads = iso ? (numThreads || Math.min(navigator.hardwareConcurrency || 4, 8)) : 1;
  return ort;
}

async function webgpuOK() {
  try {
    const a = self.navigator.gpu && await navigator.gpu.requestAdapter();
    return !!a && !(a.info?.isFallbackAdapter || a.isFallbackAdapter);
  } catch { return false; }
}

async function demucsSession(want, tune = {}) {
  const c = sessions.demucs;
  if (c && (want === 'auto' || c.backend === want)) return c;
  const info = {};
  const bytes = await mc.getModel(manifest, DEMUCS, {
    info, onProgress: (done, total) => post({ type: 'progress', stage: 'download', frac: done / total, info: { done, total } }),
  });
  post({ type: 'progress', stage: 'download', frac: 1, info: { source: info.source || 'network', total: bytes.byteLength } });
  const eps = [];
  if (want === 'webgpu' || (want === 'auto' && await webgpuOK())) eps.push('webgpu');
  if (want !== 'webgpu') eps.push('wasm');
  let lastErr;
  for (const ep of eps) {
    post({ type: 'progress', stage: 'init', frac: 0, info: { backend: ep } });
    try {
      // tune (tests): gpuCache = storageBufferCacheMode for WebGPU; memArena/memPattern for the WASM EP
      const epOpt = ep === 'webgpu' && tune.gpuCache ? { name: ep, storageBufferCacheMode: tune.gpuCache } : ep;
      const opts = { executionProviders: [epOpt], graphOptimizationLevel: 'all' };
      if (tune.memArena != null) opts.enableCpuMemArena = tune.memArena;
      if (tune.memPattern != null) opts.enableMemPattern = tune.memPattern;
      const session = await ort.InferenceSession.create(new Uint8Array(bytes), opts);
      sessions.demucs = { session, backend: ep, cacheSource: info.source };
      return sessions.demucs;
    } catch (e) { lastErr = e; console.warn(`Demucs on ${ep} failed`, e); }
  }
  throw lastErr;
}

async function run(msg) {
  const T = {}, tAll = performance.now();
  let t = performance.now();
  const lap = (stage) => { const now = performance.now(); T[stage] = Math.round(now - t); post({ type: 'stage', stage, ms: T[stage] }); t = now; };
  await loadOrt(msg.ortUrl, msg.numThreads);
  if (!manifest) manifest = await mc.loadManifest(msg.manifestUrl, { modelBase: msg.modelBase, fileBases: msg.fileBases || {} });
  mc.evictStale(manifest).catch(() => {});
  const want = msg.backend || 'auto';
  const { session, backend } = await demucsSession(want, msg.tune || {});
  post({ type: 'progress', stage: 'init', frac: 1, info: { backend, numThreads: ort.env.wasm.numThreads } });
  lap('model');

  const { left, right } = msg;
  const duration = left.length / 44100;
  const segMs = [];
  const { drums, no_drums } = await separate(ort, session, left, right, {
    onProgress: (f, ms) => { segMs.push(Math.round(ms)); post({ type: 'progress', stage: 'separate', frac: f }); },
  });
  T.segMs = segMs;
  lap('separate');

  if (!sessions.adtof) sessions.adtof = { bytes: new Uint8Array(await mc.getModel(manifest, ADTOF)) };
  const hits = await transcribe(downmix(drums), {
    ort, modelUrl: sessions.adtof.bytes,
    onProgress: (st, f) => post({ type: 'progress', stage: 'transcribe', frac: st === 'stft' ? 0.2 * f : 0.2 + 0.8 * f }),
  });
  lap('transcribe');

  post({ type: 'progress', stage: 'beats', frac: 0 });
  const bt = await track(downmix([left, right]), 44100, { hits });
  const round4 = (x) => Math.round(x * 1e4) / 1e4;
  const beats = bt.beats.map(round4), downbeats = bt.downbeats.map(round4);
  const tm = TempoMap.fromBeats(beats, downbeats.length ? downbeats : null, {
    duration, kicks: hits.filter((h) => h.lane === 'BD').map((h) => h.t), snares: hits.filter((h) => h.lane === 'SD').map((h) => h.t),
    source: bt.source,
  });
  const first = tm.bars.find((b) => b.index === 0) || tm.bars[0];
  const analysis = {
    beat_tracker: bt.source, beats, downbeats, tempo_map: tm.toJSON(), bpm: Math.round(tm.medianBpm() * 100) / 100,
    origin: round4(tm.time(first.start)), duration: Math.round(duration * 100) / 100, transcriber: 'ADTOF Frame_RNN (onnxruntime-web)',
  };
  const grids = {};
  for (const r of RESOLUTIONS) grids[r] = gridFrom(analysis, { resolution: r });
  lap('beats');

  T.total = Math.round(performance.now() - tAll);
  return {
    type: 'result', drums, no_drums, hits, analysis, grids, backend, numThreads: ort.env.wasm.numThreads,
    isolated: self.crossOriginIsolated === true, timings: T, cacheSource: sessions.demucs.cacheSource,
  };
}

self.onmessage = async (e) => {
  const msg = e.data;
  try {
    if (msg.cmd === 'run') {
      const r = await run(msg);
      post(r, [...r.drums, ...r.no_drums].map((a) => a.buffer));
    } else if (msg.cmd === 'status') {
      if (!manifest) manifest = await mc.loadManifest(msg.manifestUrl, { modelBase: msg.modelBase, fileBases: msg.fileBases || {} });
      post({ type: 'status', ...(await mc.status(manifest)) });
    }
  } catch (err) {
    post({ type: 'error', message: String((err && err.stack) || err) });
  }
};
