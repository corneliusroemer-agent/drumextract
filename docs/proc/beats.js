// Beat and downbeat tracking in the browser.
//
//   import { track } from "./beats.js?v=4533feb8bc";
//   const { beats, downbeats, source } = await track(mono, 44100, { ort, modelUrl: "models/beat_this_small0.onnx" });
//   const fb = await track(mono, 44100, { hits });       // no model: JS fallback (onset autocorrelation + DP),
//                                                         // downbeat phase from kick/snare hits if given
//
// With a model: beat_this (CPJKU, MIT) exported to ONNX, input log-mel (22.05 kHz, n_fft 1024, hop 441 = 50 fps,
// 128 slaney mels 30 Hz-11 kHz, magnitude normalised by the window's frame length, log1p(1000 x)), chunks of
// 1500 frames with 6-frame borders (keep_first), then beat_this's "minimal" postprocessor (max-pool 7, logit > 0,
// adjacent peaks merged, downbeats snapped to beats). Mirrors beat_this.inference.File2Beats(dbn=False).
// Worker-friendly: no DOM, no AudioContext.
import { resample } from "./resample.js?v=4533feb8bc";

const SR = 22050, N_FFT = 1024, HOP = 441, N_MELS = 128, FPS = 50, CHUNK = 1500, BORDER = 6;
const f32 = Math.fround;

// ---------- front end ----------
function fftTables(n) {
  const rev = new Uint32Array(n), bits = Math.log2(n);
  for (let i = 0; i < n; i++) { let r = 0; for (let b = 0; b < bits; b++) r |= ((i >> b) & 1) << (bits - 1 - b); rev[i] = r; }
  const cos = new Float64Array(n / 2), sin = new Float64Array(n / 2);
  for (let k = 0; k < n / 2; k++) { cos[k] = Math.cos(2 * Math.PI * k / n); sin[k] = -Math.sin(2 * Math.PI * k / n); }
  return { n, rev, cos, sin };
}
function fft(re, im, T) {
  const { n, rev, cos, sin } = T;
  for (let i = 0; i < n; i++) { const j = rev[i]; if (j > i) { let t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; } }
  for (let size = 2; size <= n; size <<= 1) {
    const h = size >> 1, step = n / size;
    for (let s = 0; s < n; s += size) for (let k = 0; k < h; k++) {
      const wr = cos[k * step], wi = sin[k * step], a = s + k, b = a + h;
      const xr = re[b] * wr - im[b] * wi, xi = re[b] * wi + im[b] * wr;
      re[b] = re[a] - xr; im[b] = im[a] - xi; re[a] += xr; im[a] += xi;
    }
  }
}

/** torchaudio.functional.melscale_fbanks(513, 30, 11000, 128, 22050, norm=None, mel_scale="slaney") as sparse rows. */
export function melFilterbank() {
  const fsp = 200 / 3, minLogHz = 1000, minLogMel = minLogHz / fsp, logstep = Math.log(6.4) / 27;
  const hz2mel = (f) => (f >= minLogHz ? minLogMel + Math.log(f / minLogHz) / logstep : f / fsp);
  const mel2hz = (m) => (m >= minLogMel ? minLogHz * Math.exp(logstep * (m - minLogMel)) : fsp * m);
  const nf = N_FFT / 2 + 1, all = Array.from({ length: nf }, (_, i) => f32((SR >> 1) * i / (nf - 1)));
  const m0 = hz2mel(30), m1 = hz2mel(11000);
  const fp = Array.from({ length: N_MELS + 2 }, (_, i) => f32(mel2hz(f32(m0 + (m1 - m0) * i / (N_MELS + 1)))));
  const rows = [];
  for (let m = 0; m < N_MELS; m++) {
    const w = new Float32Array(nf);
    let lo = nf, hi = -1;
    for (let k = 0; k < nf; k++) {
      const down = f32(-f32(fp[m] - all[k]) / f32(fp[m + 1] - fp[m])), up = f32(f32(fp[m + 2] - all[k]) / f32(fp[m + 2] - fp[m + 1]));
      const v = Math.max(0, Math.min(down, up));
      if (v > 0) { w[k] = v; lo = Math.min(lo, k); hi = k; }
    }
    rows.push(hi < 0 ? { start: 0, w: new Float32Array(0) } : { start: lo, w: w.slice(lo, hi + 1) });
  }
  return rows;
}

/** mono at 22.05 kHz -> {spect: Float32Array frames x 128, frames} (beat_this LogMelSpect). */
export function logMel(y) {
  const T = fftTables(N_FFT), half = N_FFT / 2, nf = half + 1, fb = melFilterbank();
  const win = new Float32Array(N_FFT);
  let wsum = 0;
  for (let i = 0; i < N_FFT; i++) { win[i] = f32(0.5 - 0.5 * Math.cos(2 * Math.PI * i / N_FFT)); wsum += win[i] * win[i]; }
  const norm = Math.sqrt(wsum), n = y.length, frames = 1 + Math.floor(n / HOP);
  const refl = (j) => { while (j < 0 || j >= n) j = j < 0 ? -j : 2 * (n - 1) - j; return j; };  // torch reflect pad
  const spect = new Float32Array(frames * N_MELS), re = new Float64Array(N_FFT), im = new Float64Array(N_FFT), mag = new Float64Array(nf);
  for (let t = 0; t < frames; t++) {
    const off = t * HOP - half;
    for (let i = 0; i < N_FFT; i++) { re[i] = win[i] * y[refl(off + i)]; im[i] = 0; }
    fft(re, im, T);
    for (let k = 0; k < nf; k++) mag[k] = Math.hypot(re[k], im[k]) / norm;
    for (let m = 0; m < N_MELS; m++) {
      const { start, w } = fb[m];
      let s = 0; for (let k = 0; k < w.length; k++) s += w[k] * mag[start + k];
      spect[t * N_MELS + m] = Math.log1p(1000 * s);
    }
  }
  return { spect, frames };
}

// ---------- beat_this model ----------
const _sessions = new Map();
async function session(ort, modelUrl, opts) {
  if (!_sessions.has(modelUrl)) {
    const src = typeof modelUrl === "string" ? new Uint8Array(await (await fetch(modelUrl)).arrayBuffer()) : modelUrl;
    _sessions.set(modelUrl, ort.InferenceSession.create(src, { executionProviders: ["wasm"], ...opts }));
  }
  return _sessions.get(modelUrl);
}

/** split_predict_aggregate(chunk 1500, border 6, keep_first) -> {beat, downbeat} logits per frame. */
export async function logits({ spect, frames }, { ort, modelUrl, sessionOptions, onProgress }) {
  const s = await session(ort, modelUrl, sessionOptions), step = CHUNK - 2 * BORDER;
  const starts = [];
  for (let st = -BORDER; st < frames - BORDER; st += step) starts.push(st);
  if (frames > step) starts[starts.length - 1] = frames - (CHUNK - BORDER);
  const beat = new Float32Array(frames).fill(-1000), down = new Float32Array(frames).fill(-1000);
  const written = new Uint8Array(frames);
  for (let c = 0; c < starts.length; c++) {                         // keep_first: earlier chunks win
    const st = starts[c], a = Math.max(st, 0), b = Math.min(st + CHUNK, frames);
    const padL = Math.max(0, -st), padR = Math.max(0, Math.min(BORDER, st + CHUNK - frames)), L = padL + (b - a) + padR;
    const x = new Float32Array(L * N_MELS);
    x.set(spect.subarray(a * N_MELS, b * N_MELS), padL * N_MELS);
    const out = await s.run({ spect: new ort.Tensor("float32", x, [1, L, N_MELS]) });
    for (let j = BORDER; j < L - BORDER; j++) {
      const i = st + j;
      if (i >= 0 && i < frames && !written[i]) { beat[i] = out.beat.data[j]; down[i] = out.downbeat.data[j]; written[i] = 1; }
    }
    onProgress?.((c + 1) / starts.length);
  }
  return { beat, downbeat: down };
}

function peakFrames(l) {                                              // max_pool1d(7, 1, 3) == x and x > 0
  const n = l.length, out = [];
  for (let i = 0; i < n; i++) {
    if (!(l[i] > 0)) continue;
    let m = -Infinity; for (let j = Math.max(0, i - 3); j <= Math.min(n - 1, i + 3); j++) m = Math.max(m, l[j]);
    if (l[i] === m) out.push(i);
  }
  return out;
}
function dedupe(p, width = 1) {                                        // beat_this deduplicate_peaks
  if (!p.length) return [];
  const res = []; let cur = p[0], c = 1;
  for (let i = 1; i < p.length; i++) {
    if (p[i] - cur <= width) { c += 1; cur += (p[i] - cur) / c; } else { res.push(cur); cur = p[i]; c = 1; }
  }
  res.push(cur);
  return res;
}
/** beat_this Postprocessor("minimal"). */
export function postprocess({ beat, downbeat }) {
  const bt = dedupe(peakFrames(beat)).map((f) => f / FPS);
  let db = dedupe(peakFrames(downbeat)).map((f) => f / FPS);
  if (bt.length) db = db.map((d) => { let bi = 0; for (let i = 1; i < bt.length; i++) if (Math.abs(bt[i] - d) < Math.abs(bt[bi] - d)) bi = i; return bt[bi]; });
  db = [...new Set(db)].sort((a, b) => a - b);
  return { beats: bt, downbeats: db };
}

// ---------- fallback: onset autocorrelation tempo + dynamic-programming beats ----------
/** Onset strength from the log-mel: positive spectral flux summed over bands, minus a 1 s moving mean. */
function onsetEnvelope({ spect, frames }) {
  const o = new Float64Array(frames);
  for (let t = 1; t < frames; t++) {
    let s = 0;
    for (let m = 0; m < N_MELS; m++) { const d = spect[t * N_MELS + m] - spect[(t - 1) * N_MELS + m]; if (d > 0) s += d; }
    o[t] = s;
  }
  const W = FPS, out = new Float64Array(frames);
  let acc = 0;
  for (let t = 0; t < frames; t++) {
    acc += o[t]; if (t >= W) acc -= o[t - W];
    out[t] = Math.max(0, o[t] - acc / Math.min(t + 1, W));
  }
  let sd = 0; for (const v of out) sd += v * v; sd = Math.sqrt(sd / frames) || 1;
  return out.map((v) => v / sd);
}
/** Tempo period in frames: autocorrelation weighted by a log-normal prior around 120 BPM (as librosa). */
function tempoPeriod(o, { bpmPrior = 120, minBpm = 50, maxBpm = 220 } = {}) {
  const lo = Math.floor(60 * FPS / maxBpm), hi = Math.ceil(60 * FPS / minBpm);
  let best = lo, bv = -Infinity;
  const ac = new Float64Array(hi + 2);
  for (let lag = lo - 1; lag <= hi + 1; lag++) { let s = 0; for (let t = lag; t < o.length; t++) s += o[t] * o[t - lag]; ac[lag] = s / (o.length - lag); }
  for (let lag = lo; lag <= hi; lag++) {
    const bpm = 60 * FPS / lag, w = Math.exp(-0.5 * (Math.log2(bpm / bpmPrior)) ** 2);
    if (ac[lag] * w > bv) { bv = ac[lag] * w; best = lag; }
  }
  const a = ac[best - 1], b = ac[best], c = ac[best + 1], den = a - 2 * b + c;  // parabolic refinement
  return den < 0 ? best + 0.5 * (a - c) / den : best;
}
/** Ellis (2007) dynamic programming beat tracker, tightness 100. Returns beat frames. */
function dpBeats(o, period, tight = 100) {
  const n = o.length, score = new Float64Array(n), back = new Int32Array(n).fill(-1);
  for (let t = 0; t < n; t++) {
    let bv = 0, bi = -1;
    for (let p = Math.max(0, Math.round(t - 2 * period)); p <= t - Math.round(period / 2); p++) {
      const v = score[p] - tight * Math.log((t - p) / period) ** 2;
      if (bi < 0 || v > bv) { bv = v; bi = p; }
    }
    score[t] = o[t] + (bi >= 0 ? bv : 0); back[t] = bi;
  }
  // last beat: highest score in the final period among local maxima
  let end = n - 1, ev = -Infinity;
  for (let t = Math.max(0, Math.floor(n - period)); t < n; t++) if (score[t] > ev) { ev = score[t]; end = t; }
  const beats = [];
  for (let t = end; t >= 0; t = back[t]) beats.push(t);
  beats.reverse();
  const thr = 0.5 * Math.sqrt(beats.reduce((s, b) => s + o[b] ** 2, 0) / Math.max(1, beats.length));
  let a = 0, z = beats.length;                                        // trim weak leading/trailing beats
  while (a < z && o[beats[a]] < thr) a++;
  while (z > a && o[beats[z - 1]] < thr) z--;
  return beats.slice(a, z);
}
/** Bar phase from drum hits (grid.infer_downbeat_phase rule): kick on 1 +1, snare on 1 -1, snare on 2/4 +0.5. */
export function downbeatsFromHits(beats, hits, meter = 4, tol = 0.07) {
  if (!beats.length || !hits?.length) return [];
  const idx = (t) => { let j = 0; for (let i = 1; i < beats.length; i++) if (Math.abs(beats[i] - t) < Math.abs(beats[j] - t)) j = i; return Math.abs(beats[j] - t) <= tol ? j : -1; };
  const sc = new Array(meter).fill(0);
  for (const h of hits) {
    if (h.lane !== "BD" && h.lane !== "SD") continue;
    const j = idx(h.t); if (j < 0) continue;
    for (let p = 0; p < meter; p++) {
      if (j % meter === p) sc[p] += h.lane === "BD" ? 1 : -1;
      if (h.lane === "SD" && meter === 4 && (j % 4 === (p + 1) % 4 || j % 4 === (p + 3) % 4)) sc[p] += 0.5;
    }
  }
  const p = sc.indexOf(Math.max(...sc));
  return beats.filter((_, i) => i % meter === p);
}
export function fallbackTrack(spec, { hits, bpmPrior } = {}) {
  const o = onsetEnvelope(spec), period = tempoPeriod(o, { bpmPrior });
  const beats = dpBeats(o, period).map((f) => f / FPS);
  return { beats, downbeats: downbeatsFromHits(beats, hits), bpm: 60 * FPS / period };
}

// ---------- top level ----------
/** mono Float32Array at sr -> {beats, downbeats, source}. opts: {ort, modelUrl} for beat_this; {hits} for the
 *  fallback's bar phase (the grid can also infer it: TempoMap.fromBeats(beats, [], {kicks, snares})). */
export async function track(mono, sr, opts = {}) {
  const y = sr === SR ? mono : resample(mono, sr, SR);
  const spec = logMel(y);
  if (opts.ort && opts.modelUrl) {
    const r = postprocess(await logits(spec, opts));
    return { ...r, source: "beat_this (onnx)" };
  }
  const r = fallbackTrack(spec, opts);
  return { beats: r.beats, downbeats: r.downbeats, source: "js fallback (autocorrelation + DP)" };
}
