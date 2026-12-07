// ADTOF drum transcription in the browser: a JS port of drumextract/transcribe.py.
//
//   import { transcribe } from "./adtof.js?v=3a5c78a4ca";
//   import * as ort from "./ort.wasm.min.mjs";          // onnxruntime-web, self-hosted
//   const hits = await transcribe(mono44k, { ort, modelUrl: "models/adtof_frame_rnn.onnx" });
//   // -> [{t, lane, vel}] sorted by (t, lane), same as Hit.to_json() in the app
//
// Worker-friendly: no DOM, no AudioContext. Pipeline (each step mirrors the Python code):
// peak-normalise to -1 dBFS -> librosa STFT (n_fft 2048, hop 441, np.hanning, center, constant pad)
// -> madmom-style log filterbank (12/oct, 20 Hz-20 kHz, 84 bands) -> log10(1+x) -> ONNX Frame_RNN in
// 60 s chunks with 5 s context -> madmom peak picking per lane -> velocity from lane-band level.
// float32 rounding is emulated with Math.fround where numpy works in float32.
// Model: ADTOF Frame_RNN weights, CC BY-NC-SA 4.0 (non-commercial).

export const SR = 44100, FPS = 100, N_FFT = 2048, HOP = 441;
export const COLS = ["BD", "SD", "TT", "HH", "CY"];             // model output order
export const THRESHOLDS = { BD: 0.22, SD: 0.10, TT: 0.40, HH: 0.22, CY: 0.30 };
export const BANDS = { BD: [30, 150], SD: [150, 4000], TT: [60, 400], HH: [6000, 16000], CY: [4000, 16000] };
const CHUNK = 6000, OV = 500;                                     // 60 s chunks, 5 s context
const f32 = Math.fround;
import { resample } from "./resample.js?v=3a5c78a4ca";

// ---------- audio prep ----------
/** Mean of channels in float32 (librosa.to_mono). */
export function downmix(channels) {
  if (channels.length === 1) return Float32Array.from(channels[0]);
  const n = channels[0].length, out = new Float32Array(n), k = channels.length;
  for (let i = 0; i < n; i++) { let s = 0; for (const c of channels) s = f32(s + c[i]); out[i] = f32(s / k); }
  return out;
}

/** Peak-normalise to -1 dBFS in place (float32 product, as numpy does). */
export function normalize(y) {
  let peak = 0;
  for (let i = 0; i < y.length; i++) { const a = Math.abs(y[i]); if (a > peak) peak = a; }
  if (peak > 1e-6) { const g = f32(10 ** (-1 / 20) / peak); for (let i = 0; i < y.length; i++) y[i] = f32(y[i] * g); }
  return y;
}

export { resample };  // resample.js: windowed sinc; Python uses soxr_hq, so non-44.1 kHz input is close, not bit-identical

// ---------- STFT ----------
let _fft = null;
function fftTables(n) {
  const rev = new Uint32Array(n), bits = Math.log2(n);
  for (let i = 0; i < n; i++) { let r = 0; for (let b = 0; b < bits; b++) r |= ((i >> b) & 1) << (bits - 1 - b); rev[i] = r; }
  const cos = new Float64Array(n / 2), sin = new Float64Array(n / 2);
  for (let k = 0; k < n / 2; k++) { cos[k] = Math.cos(2 * Math.PI * k / n); sin[k] = -Math.sin(2 * Math.PI * k / n); }
  return { n, rev, cos, sin };
}
function fft(re, im, T) {                       // in-place radix-2, float64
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
/** np.hanning(N).astype(float32) */
export function hanning(n) {
  const w = new Float32Array(n);
  for (let i = 0; i < n; i++) w[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (n - 1));
  return w;
}

/** |STFT| as in AudioProcessor.compute_stft: Float32Array frames x 1024 (frame-major). */
export function stftMag(y) {
  _fft ??= fftTables(N_FFT);
  const win = hanning(N_FFT), half = N_FFT / 2, nb = half;
  const frames = 1 + Math.floor(y.length / HOP);
  const mag = new Float32Array(frames * nb), re = new Float64Array(N_FFT), im = new Float64Array(N_FFT);
  for (let t = 0; t < frames; t++) {
    const off = t * HOP - half;
    for (let i = 0; i < N_FFT; i++) { const j = off + i; re[i] = j >= 0 && j < y.length ? f32(win[i] * y[j]) : 0; im[i] = 0; }
    fft(re, im, _fft);
    for (let k = 0; k < nb; k++) mag[t * nb + k] = f32(Math.hypot(f32(re[k]), f32(im[k])));
  }
  return { mag, frames, nb };
}

// ---------- filterbank ----------
let _fb = null;
/** AudioProcessor._setup_filterbank -> [{start, w: Float32Array}] sparse rows (84 filters). */
export function filterbank() {
  if (_fb) return _fb;
  const freqs = [], factor = 2.0 ** (1.0 / 12);
  for (let f = 20.0; f <= 20000.0 * (1.0 + 1e-12); f *= factor) freqs.push(f);
  const val = 1.0 / (N_FFT * (1 / SR)), nb = N_FFT / 2;
  const fftf = Array.from({ length: nb }, (_, k) => k * val);
  const bins = [];
  for (const f of freqs) {
    let best = 0, bd = Infinity;
    for (let k = 0; k < nb; k++) { const d = Math.abs(fftf[k] - f); if (d < bd) { bd = d; best = k; } }
    if (!bins.length || best > bins[bins.length - 1]) bins.push(best);
  }
  const rows = [];
  for (let i = 0; i < bins.length - 2; i++) {
    const l = bins[i], c = bins[i + 1], r = bins[i + 2], row = new Float32Array(nb);
    if (r - l < 2) { row[l] = 1; }
    else {
      for (let b = l; b < c; b++) row[b] = (b - l) / (c - l);
      row[c] = 1;
      for (let b = c + 1; b < Math.min(r, nb); b++) row[b] = (r - b) / (r - c);
    }
    let s = 0; for (let b = 0; b < nb; b++) s = f32(s + row[b]);
    if (s === 0) s = 1;
    let lo = nb, hi = -1;
    for (let b = 0; b < nb; b++) if (row[b]) { row[b] = f32(row[b] / s); lo = Math.min(lo, b); hi = b; }
    rows.push({ start: lo, w: row.slice(lo, hi + 1) });
  }
  return (_fb = rows);
}

/** filterbank @ mag, log10(1 + x) -> Float32Array frames x 84 (frame-major, the model's layout). */
export function logSpec({ mag, frames, nb }) {
  const fb = filterbank(), nf = fb.length, out = new Float32Array(frames * nf);
  for (let t = 0; t < frames; t++) {
    const m = t * nb;
    for (let i = 0; i < nf; i++) {
      const { start, w } = fb[i];
      let s = 0;
      for (let k = 0; k < w.length; k++) s += w[k] * mag[m + start + k];
      out[t * nf + i] = f32(Math.log10(f32(1 + f32(s))));
    }
  }
  return { spec: out, frames, nbands: nf };
}

// ---------- model ----------
const _sessions = new Map();
async function session(ort, modelUrl, opts) {
  const key = modelUrl instanceof ArrayBuffer || ArrayBuffer.isView(modelUrl) ? modelUrl : String(modelUrl);
  if (!_sessions.has(key)) {
    let src = modelUrl;
    if (typeof modelUrl === "string") src = new Uint8Array(await (await fetch(modelUrl)).arrayBuffer());
    _sessions.set(key, ort.InferenceSession.create(src, { executionProviders: ["wasm"], ...opts }));
  }
  return _sessions.get(key);
}

/** spec (frames x 84) -> activations Float32Array frames x 5, chunked like transcribe.activations. */
export async function activations({ spec, frames, nbands }, { ort, modelUrl, sessionOptions, onProgress } = {}) {
  const s = await session(ort, modelUrl, sessionOptions);
  const out = new Float32Array(frames * 5);
  for (let start = 0; start < frames; start += CHUNK) {
    const a = Math.max(0, start - OV), b = Math.min(frames, start + CHUNK + OV), n = b - a;
    const x = new ort.Tensor("float32", spec.subarray(a * nbands, b * nbands), [1, n, nbands, 1]);
    const res = await s.run({ spec: x });
    const act = res.act.data, keep = Math.min(CHUNK, frames - start);
    out.set(act.subarray((start - a) * 5, (start - a + keep) * 5), start * 5);
    x.dispose?.(); res.act.dispose?.();
    onProgress?.(Math.min(1, (start + keep) / frames));
  }
  return out;
}

// ---------- peak picking ----------
/** scipy.ndimage.uniform_filter1d(x, 12, mode="constant", origin=4) -> float32 (scipy's running sum). */
function uniformFilter(x, size = 12, origin = 4) {
  const n = x.length, size1 = (size >> 1) + origin, out = new Float32Array(n);
  const at = (i) => (i >= 0 && i < n ? x[i] : 0);
  let tmp = 0;
  for (let l = 0; l < size; l++) tmp += at(l - size1);
  tmp /= size; out[0] = tmp;
  for (let i = 1; i < n; i++) { tmp += (at(i - size1 + size - 1) - at(i - size1 - 1)) / size; out[i] = tmp; }
  return out;
}
/** madmom peak picking as in transcribe._peaks: frame indices. */
export function peaks(act, thr) {
  const n = act.length, avg = uniformFilter(act), det = new Float32Array(n), t32 = f32(thr);
  for (let i = 0; i < n; i++) det[i] = act[i] >= f32(avg[i] + t32) ? act[i] : 0;
  const keep = [];
  for (let i = 0; i < n; i++) {
    if (!det[i]) continue;
    let m = 0;                                                     // maximum_filter1d(4), window [i-2, i+1], cval 0
    for (let j = i - 2; j <= i + 1; j++) m = Math.max(m, j >= 0 && j < n ? det[j] : 0);
    if (det[i] === m && (!keep.length || i - keep[keep.length - 1] > 2)) keep.push(i);
  }
  return keep;
}

// ---------- velocities ----------
const roundHalfEven = (x) => { const r = Math.round(x); return Math.abs(x % 1) === 0.5 && r % 2 ? r - 1 : r; };
function percentile(a, q) {                                         // numpy linear
  const s = Float64Array.from(a).sort(), vi = (s.length - 1) * (q / 100), lo = Math.floor(vi), g = vi - lo;
  const hi = Math.min(lo + 1, s.length - 1), d = s[hi] - s[lo];
  return g >= 0.5 ? s[hi] - d * (1 - g) : s[lo] + d * g;
}
/** transcribe._velocities: lane-band level at the onset (max over 4 frames) in dB re the lane's 95th
 *  percentile -> 112 + 2.5 dB, clipped 30..127. */
export function velocities({ mag, frames, nb }, idx, lane) {
  if (!idx.length) return [];
  const [lo, hi] = BANDS[lane], val = 1.0 / (N_FFT * (1 / SR));
  const bins = []; for (let k = 0; k < nb; k++) { const f = k * val; if (f >= lo && f < hi) bins.push(k); }
  const lvl = new Float32Array(idx.length);
  idx.forEach((k0, j) => {
    let m = -Infinity;
    for (let k = k0; k < Math.min(k0 + 4, frames); k++) {
      let s = 0; for (const b of bins) s = f32(s + mag[k * nb + b]);
      if (s > m) m = s;
    }
    lvl[j] = f32(m + f32(1e-9));
  });
  const p = percentile(lvl, 95);
  return Array.from(lvl, (v) => Math.min(127, Math.max(30, roundHalfEven(112 + 2.5 * f32(20 * Math.log10(f32(v / p)))))));
}

// ---------- top level ----------
/** mono Float32Array at 44.1 kHz -> [{t, lane, vel}] sorted by (t, lane).
 *  opts: {ort, modelUrl (URL string or model bytes), sr = 44100, thresholds, sessionOptions, onProgress(stage, frac)} */
export async function transcribe(mono, opts = {}) {
  const { sr = SR, thresholds = {}, onProgress } = opts;
  if (!mono.length) return [];
  const y = normalize(Float32Array.from(sr === SR ? mono : resample(mono, sr, SR)));
  onProgress?.("stft", 0);
  const S = stftMag(y);
  const L = logSpec(S);
  onProgress?.("stft", 1);
  const act = await activations(L, { ...opts, onProgress: (f) => onProgress?.("model", f) });
  return hitsFromActivations(S, act, { ...THRESHOLDS, ...thresholds });
}

/** Peak picking + velocities from activations (frames x 5) and the STFT magnitude. */
export function hitsFromActivations(S, act, thr = THRESHOLDS) {
  const hits = [], n = S.frames;
  COLS.forEach((lane, c) => {
    const a = new Float32Array(n); for (let t = 0; t < n; t++) a[t] = act[t * 5 + c];
    const idx = peaks(a, thr[lane]), vel = velocities(S, idx, lane);
    idx.forEach((k, j) => hits.push({ t: Math.round(k / FPS * 1000) / 1000, lane, vel: vel[j] }));
  });
  return hits.sort((a, b) => a.t - b.t || (a.lane < b.lane ? -1 : a.lane > b.lane ? 1 : 0));
}
