// STFT / iSTFT and segmenting that reproduce demucs 4.0.1 (htdemucs) bit-for-bit up to float rounding.
// References: demucs/spec.py, HTDemucs._spec/_ispec/_magnitude/_mask (htdemucs.py), demucs/apply.py
// (apply_model, split=True, shifts=0) and demucs/separate.py (track normalisation, two-stem sum).
// Pure ES module, no dependencies; runs in a Worker and in node.

export const SR = 44100;
export const SEG = 343980;           // int(7.8 * 44100)
export const NFFT = 4096;
export const HOP = 1024;
export const NBINS = 2048;           // nfft/2, Nyquist dropped
export const NFRAMES = 336;          // ceil(SEG / HOP)
const PAD = (HOP / 2) * 3;           // 1536

// ---- radix-2 complex FFT, size 4096, double precision ----
const N = NFFT;
const LOG2N = 12;
const COS = new Float64Array(N / 2), SIN = new Float64Array(N / 2);
for (let i = 0; i < N / 2; i++) { COS[i] = Math.cos(2 * Math.PI * i / N); SIN[i] = Math.sin(2 * Math.PI * i / N); }
const REV = new Uint16Array(N);
for (let i = 0; i < N; i++) { let r = 0; for (let b = 0; b < LOG2N; b++) r |= ((i >> b) & 1) << (LOG2N - 1 - b); REV[i] = r; }
// torch.hann_window(4096) (periodic)
export const WIN = new Float64Array(N);
for (let i = 0; i < N; i++) WIN[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / N);

// in-place FFT on (re, im); sign -1 forward, +1 inverse (unscaled)
function fft(re, im, sign) {
  for (let i = 0; i < N; i++) {
    const j = REV[i];
    if (j > i) { let t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
  }
  for (let size = 2; size <= N; size <<= 1) {
    const half = size >> 1, step = N / size;
    for (let start = 0; start < N; start += size) {
      for (let k = 0, t = 0; k < half; k++, t += step) {
        const wr = COS[t], wi = sign * SIN[t];
        const a = start + k, b = a + half;
        const xr = re[b] * wr - im[b] * wi, xi = re[b] * wi + im[b] * wr;
        re[b] = re[a] - xr; im[b] = im[a] - xi;
        re[a] += xr; im[a] += xi;
      }
    }
  }
}

// reflect index (torch 'reflect', no edge repeat), valid while |pad| < length
function reflect(i, L) {
  if (i < 0) return -i;
  if (i >= L) return 2 * (L - 1) - i;
  return i;
}

/**
 * CaC spectrogram of one 7.8 s segment, laid out as the model input `spec` (1, 4, 2048, 336):
 * channels [L.re, L.im, R.re, R.im].
 * @param {Float32Array[]} chans two Float32Array(SEG)
 * @param {Float32Array} [out] Float32Array(4*2048*336)
 */
export function specCaC(chans, out) {
  out = out || new Float32Array(4 * NBINS * NFRAMES);
  const re = new Float64Array(N), im = new Float64Array(N);
  const scale = 1 / Math.sqrt(N); // normalized=True
  const plane = NBINS * NFRAMES;
  for (let c = 0; c < 2; c++) {
    const x = chans[c];
    const oRe = (2 * c) * plane, oIm = (2 * c + 1) * plane;
    for (let t = 0; t < NFRAMES; t++) {
      const start = t * HOP - PAD; // frame t covers original samples [start, start + NFFT)
      for (let n = 0; n < N; n++) { re[n] = x[reflect(start + n, SEG)] * WIN[n]; im[n] = 0; }
      fft(re, im, -1);
      for (let k = 0; k < NBINS; k++) {
        out[oRe + k * NFRAMES + t] = re[k] * scale;
        out[oIm + k * NFRAMES + t] = im[k] * scale;
      }
    }
  }
  return out;
}

// window-square envelope of the 340-frame OLA used by _ispec (constant, computed once)
const OLA_FRAMES = NFRAMES + 4;
const ENV_OFF = NFFT / 2 + PAD; // 3584: OLA index of original sample 0
const ENV = (() => {
  const total = NFFT + HOP * (OLA_FRAMES - 1);
  const env = new Float64Array(total);
  for (let f = 0; f < OLA_FRAMES; f++) for (let n = 0; n < N; n++) env[f * HOP + n] += WIN[n] * WIN[n];
  const inv = new Float64Array(SEG);
  for (let s = 0; s < SEG; s++) inv[s] = 1 / env[ENV_OFF + s];
  return inv;
})();

/**
 * iSTFT of one source's CaC model output for both channels, added into `dst` (2 x Float32Array(SEG)).
 * @param {Float32Array} specOut data of spec_out (1, S, 4, 2048, 336)
 * @param {number} src source index in spec_out
 * @param {Float64Array[]} acc two Float64Array(SEG) accumulators (overwritten)
 */
export function ispecCaC(specOut, src, acc) {
  const re = new Float64Array(N), im = new Float64Array(N);
  const plane = NBINS * NFRAMES;
  const scale = Math.sqrt(N) / N; // normalized=True undo * irfft 1/N
  for (let c = 0; c < 2; c++) {
    const a = acc[c];
    a.fill(0);
    const oRe = (src * 4 + 2 * c) * plane, oIm = (src * 4 + 2 * c + 1) * plane;
    for (let t = 0; t < NFRAMES; t++) {
      // Hermitian spectrum; Im of DC ignored by irfft, Nyquist bin is zero-padded by _ispec
      re[0] = specOut[oRe + t]; im[0] = 0;
      for (let k = 1; k < NBINS; k++) {
        const r = specOut[oRe + k * NFRAMES + t], i = specOut[oIm + k * NFRAMES + t];
        re[k] = r; im[k] = i; re[N - k] = r; im[N - k] = -i;
      }
      re[NBINS] = 0; im[NBINS] = 0;
      fft(re, im, +1);
      // OLA frame f = t + 2 starts at OLA index f*HOP; original sample s = OLA index - ENV_OFF
      const s0 = (t + 2) * HOP - ENV_OFF;
      const nStart = Math.max(0, -s0), nEnd = Math.min(N, SEG - s0);
      for (let n = nStart; n < nEnd; n++) a[s0 + n] += re[n] * scale * WIN[n];
    }
    for (let s = 0; s < SEG; s++) a[s] *= ENV[s];
  }
}

/** demucs/separate.py normalisation: ref = mono mix; returns {mean, std} (unbiased std). */
export function trackStats(left, right) {
  const L = left.length;
  let sum = 0;
  for (let i = 0; i < L; i++) sum += (left[i] + right[i]) / 2;
  const mean = sum / L;
  let ss = 0;
  for (let i = 0; i < L; i++) { const d = (left[i] + right[i]) / 2 - mean; ss += d * d; }
  return { mean, std: Math.sqrt(ss / (L - 1)) };
}

/** Chunk plan of apply_model(split=True, overlap) for a track of `length` samples. */
export function plan(length, overlap = 0.25) {
  const stride = Math.trunc((1 - overlap) * SEG);
  const chunks = [];
  for (let offset = 0; offset < length; offset += stride) {
    const clen = Math.min(SEG, length - offset);
    const delta = SEG - clen;
    chunks.push({ offset, clen, start: offset - Math.floor(delta / 2), trim: Math.floor(delta / 2) });
  }
  return chunks;
}

// triangular transition weight, transition_power = 1
export const WEIGHT = (() => {
  const w = new Float32Array(SEG), h = SEG >> 1;
  for (let i = 0; i < h; i++) w[i] = (i + 1) / h;
  for (let i = h; i < SEG; i++) w[i] = (SEG - i) / h; // SEG - SEG//2 == h for even SEG
  return w;
})();

/** Fill seg (2 x Float32Array(SEG)) with the normalised track window [start, start+SEG), zero outside. */
export function readSegment(left, right, start, mean, std, seg) {
  const L = left.length;
  for (let c = 0; c < 2; c++) {
    const x = c ? right : left, d = seg[c];
    for (let n = 0; n < SEG; n++) {
      const i = start + n;
      d[n] = i >= 0 && i < L ? (x[i] - mean) / std : 0;
    }
  }
}
