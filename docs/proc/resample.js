// Band-limited resampler (Kaiser-windowed sinc, polyphase table with linear interpolation).
// Stands in for soxr (Python side: librosa soxr_hq, beat_this soxr default HQ); close but not bit-identical.
const TABLES = new Map();
function i0(v) { let s = 1, t = 1; for (let k = 1; k < 40; k++) { t *= (v / (2 * k)) ** 2; s += t; } return s; }

/** x: Float32Array at srIn -> Float32Array at srOut (length floor(n * srOut / srIn)). */
export function resample(x, srIn, srOut) {
  if (srIn === srOut) return x;
  const ratio = srOut / srIn, cut = Math.min(1, ratio) * 0.96, zc = 32, beta = 9;
  const half = Math.ceil(zc / cut), P = 256;                         // taps each side, phases per sample
  const key = `${cut}`;
  let tab = TABLES.get(key);
  if (!tab) {
    tab = new Float64Array(half * P + 2);
    const ib = i0(beta);
    for (let j = 0; j < tab.length; j++) {
      const d = j / P, r = d / half;
      tab[j] = r >= 1 ? 0 : cut * (d === 0 ? 1 : Math.sin(Math.PI * cut * d) / (Math.PI * cut * d)) * i0(beta * Math.sqrt(1 - r * r)) / ib;
    }
    TABLES.set(key, tab);
  }
  const k = (d) => { const a = Math.abs(d) * P, i = Math.floor(a), f = a - i; return tab[i] + f * (tab[i + 1] - tab[i]); };
  const n = Math.floor(x.length * ratio), out = new Float32Array(n);
  for (let j = 0; j < n; j++) {
    const c = j / ratio, lo = Math.max(0, Math.ceil(c - half)), hi = Math.min(x.length - 1, Math.floor(c + half));
    let s = 0;
    for (let i = lo; i <= hi; i++) s += x[i] * k(i - c);
    out[j] = s;
  }
  return out;
}
