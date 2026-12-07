// Port of drumextract/grid.py (tempo map, bars, overrides, quantization) to a dependency-free ES module.
// Floating-point operations follow the Python/numpy order so results are bit-identical.
// Bar: {index, start, beats, pickup}. Hit: {t, lane, vel} (hits.json form; vel defaults to 90).
// Cell: {bar, beat, sub, lane, velocity, time, gridTime} (Python Cell, grid_time -> gridTime).

// ---------- Python / numpy semantics ----------
export function roundHalfEven(x) {            // Python round(x) / numpy rint
  const f = Math.floor(x), d = x - f;
  if (d > 0.5) return f + 1;
  if (d < 0.5) return f;
  return f % 2 === 0 ? f : f + 1;
}

// Python f"{x:.{nd}f}": correctly rounded on the exact binary value, exact ties to even
// (JS toFixed rounds ties away from zero). toFixed(100) is exact for |x| < 1e21.
export function pyFormat(x, nd) {
  if (!isFinite(x)) return String(x);
  const [ip, fp] = Math.abs(x).toFixed(100).split('.');
  const head = fp.slice(0, nd), tail = fp.slice(nd);
  let n = BigInt(ip + head);
  const half = '5'.padEnd(tail.length, '0');
  if (tail > half || (tail === half && n % 2n === 1n)) n += 1n;
  let s = n.toString().padStart(nd + 1, '0');
  if (nd) s = s.slice(0, -nd) + '.' + s.slice(-nd);
  return (x < 0 || Object.is(x, -0) ? '-' : '') + s;
}

export function pyRound(x, nd) { return Number(pyFormat(x, nd)); }   // Python round(x, nd) on floats

function median(a) {                          // np.median
  const s = Float64Array.from(a).sort(), n = s.length, h = n >> 1;
  return n % 2 ? s[h] : (s[h - 1] + s[h]) / 2;
}

export function percentile(a, q) {            // np.percentile, method="linear"
  const s = Float64Array.from(a).sort(), n = s.length;
  const v = (n - 1) * (q / 100);
  let lo = Math.floor(v), hi = lo + 1;
  if (v >= n - 1) lo = hi = n - 1;
  if (v < 0) lo = hi = 0;
  const g = v - Math.floor(v), A = s[lo], B = s[hi], d = B - A;
  return g >= 0.5 ? B - d * (1 - g) : A + d * g;
}

function searchsorted(arr, x, right = false) {
  let lo = 0, hi = arr.length;
  while (lo < hi) {
    const m = (lo + hi) >> 1;
    if (right ? arr[m] <= x : arr[m] < x) lo = m + 1; else hi = m;
  }
  return lo;
}

export function interp(x, xp, fp) {           // np.interp for scalar x
  const n = xp.length;
  if (x < xp[0]) return fp[0];
  if (x > xp[n - 1]) return fp[n - 1];
  const j = searchsorted(xp, x, true) - 1;
  if (j === n - 1 || xp[j] === x) return fp[j];
  const slope = (fp[j + 1] - fp[j]) / (xp[j + 1] - xp[j]);
  return slope * (x - xp[j]) + fp[j];
}

const diff = a => Array.from({ length: Math.max(a.length - 1, 0) }, (_, i) => a[i + 1] - a[i]);
const pyMod = (a, b) => ((a % b) + b) % b;

function mostCommon(values) {                 // Counter(values).most_common(1)[0][0]: first max wins
  const c = new Map();
  for (const v of values) c.set(v, (c.get(v) || 0) + 1);
  let best, bn = -1;
  for (const [k, n] of c) if (n > bn) { best = k; bn = n; }
  return best;
}

export function subsPerBeat(resolution, beatUnit = 4) {
  if (resolution % beatUnit) throw new Error(`resolution ${resolution} not divisible by beat unit ${beatUnit}`);
  return Math.floor(resolution / beatUnit);
}

// ---------- tracker output -> anchors ----------
function cleanBeats(beats, minGap = 0.03) {
  const b = [...new Set(beats.map(Number))].sort((x, y) => x - y);
  if (b.length < 2) return b;
  return b.filter((x, i) => i === 0 || b[i] - b[i - 1] >= minGap);
}

function edgeIbi(b, end, n = 4) {
  return median(diff(end ? b.slice(-(n + 1)) : b.slice(0, n + 1)));
}

function extend(b, t0, t1) {
  const pre = [], post = [];
  let ibi = edgeIbi(b, false), t = b[0] - ibi;
  while (b[0] > t0 && t > t0 - ibi) { pre.push(t); t -= ibi; }
  ibi = edgeIbi(b, true); t = b[b.length - 1] + ibi;
  while (b[b.length - 1] < t1 && t < t1 + ibi) { post.push(t); t += ibi; }
  return [[...pre.reverse(), ...b, ...post], pre.length];
}

function barLengths(idx, meter) {
  const gaps = diff(idx), out = [];
  for (let i = 0; i < gaps.length; i++) {
    let g = gaps[i];
    if (g % meter && i + 1 < gaps.length && (g + gaps[i + 1]) % meter === 0) { g += gaps[i + 1]; i++; }
    if (g % meter === 0) for (let k = 0; k < g / meter; k++) out.push(meter);
    else if (g > meter) { for (let k = 0; k < Math.floor(g / meter); k++) out.push(meter); out.push(g % meter); }
    else out.push(g);
  }
  return out;
}

export function inferDownbeatPhase(beats, meter, kicks = [], snares = [], tol = 0.07) {
  const b = beats;
  if (b.length === 0 || (kicks.length === 0 && snares.length === 0)) return 0;
  const beatIndex = ts => {
    const out = [];
    for (const t of ts) {
      let j = Math.min(Math.max(searchsorted(b, t), 1), b.length - 1);
      if (Math.abs(b[j - 1] - t) < Math.abs(b[j] - t)) j -= 1;
      if (Math.abs(b[j] - t) <= tol) out.push(j);
    }
    return out;
  };
  const k = beatIndex(kicks), s = beatIndex(snares);
  const cnt = (arr, p) => arr.reduce((n, j) => n + (j % meter === p ? 1 : 0), 0);
  let best = 0, bestSc = -Infinity;
  for (let p = 0; p < meter; p++) {
    let sc = cnt(k, p) - cnt(s, p);
    if (meter === 4) sc += 0.5 * cnt(s, (p + 1) % meter) + 0.5 * cnt(s, (p + 3) % meter);
    if (sc > bestSc) { best = p; bestSc = sc; }
  }
  return best;
}

function makeBars(lengths, pmin, pmax, meter) {
  const bars = [];
  let pos = 0;
  for (const n of lengths) { bars.push({ index: bars.length, start: pos, beats: n, pickup: false }); pos += n; }
  while (pos <= pmax) { bars.push({ index: bars.length, start: pos, beats: meter, pickup: false }); pos += meter; }
  const pre = [];
  pos = 0;
  while (pos > pmin) { pos -= meter; pre.push(pos); }
  pre.reverse();
  return [...pre.map((s, i) => ({ index: i - pre.length, start: s, beats: meter, pickup: i === 0 && s < pmin })), ...bars];
}

// ---------- TempoMap ----------
export class TempoMap {
  constructor(times, positions, bars, source = '') {
    this.times = Array.from(times, Number);
    this.positions = Array.from(positions, Number);
    const ok = this.times.length >= 2 && this.times.every((t, i) => i === 0 || t > this.times[i - 1])
      && this.positions.every((p, i) => i === 0 || p > this.positions[i - 1]);
    if (!ok) throw new Error('need >= 2 strictly increasing anchors');
    this.bars = bars.map(b => ({ ...b }));
    this._barStarts = this.bars.map(b => b.start);
    this.source = source;
  }

  static fromBeats(beats, downbeats = null, { meter = null, duration = null, kicks = [], snares = [], source = 'auto' } = {}) {
    const b = cleanBeats(beats);
    if (b.length < 2) return TempoMap.constant(120.0, 0.0, meter || 4, duration || 1.0, source + ':no-beats');
    let idx = [];
    if (downbeats && downbeats.length) {
      const ibis = diff(b);
      for (const d of downbeats) {
        let j = 0;
        for (let i = 1; i < b.length; i++) if (Math.abs(b[i] - d) < Math.abs(b[j] - d)) j = i;
        const ibi = ibis[Math.min(j, b.length - 2)];
        if (Math.abs(b[j] - d) <= 0.35 * ibi && (!idx.length || j > idx[idx.length - 1])) idx.push(j);
      }
    }
    if (meter == null) {
      const gaps = diff(idx).filter(g => g >= 2 && g <= 7);
      meter = gaps.length ? mostCommon(gaps) : 4;
    }
    if (idx.length === 0) {
      idx = [inferDownbeatPhase(b, meter, kicks, snares)];
      source += (kicks.length || snares.length) ? ':phase-inferred' : ':phase-default';
    }
    const lengths = idx.length > 1 ? barLengths(idx, meter) : [];
    const t1 = duration != null ? duration : b[b.length - 1];
    const [ext, npre] = extend(b, 0.0, t1);
    const first = idx[0] + npre;
    const positions = ext.map((_, i) => i - first);
    const pAt0 = ext[0] <= 0 ? interp(0.0, ext, positions) : positions[0];
    return new TempoMap(ext, positions, makeBars(lengths, pAt0, positions[positions.length - 1], meter), source);
  }

  static constant(bpm, firstDownbeat, meter, duration, source = 'manual') {
    const ibi = 60.0 / bpm;
    const nPre = Math.ceil(firstDownbeat / ibi) + 1;
    const nPost = Math.ceil(Math.max(duration - firstDownbeat, 0) / ibi) + 2;
    const pos = [];
    for (let p = -nPre; p < nPost; p++) pos.push(p);
    const times = pos.map(p => firstDownbeat + p * ibi);
    return new TempoMap(times, pos, makeBars([], -firstDownbeat / ibi, pos[pos.length - 1], meter), source);
  }

  static fromJSON(d) {
    return new TempoMap(d.anchors.map(a => Number(a[0])), d.anchors.map(a => Math.trunc(a[1])),
      d.bars.map(([i, s, n, pu]) => ({ index: i, start: s, beats: n, pickup: !!pu })), d.source ?? '');
  }

  toJSON() {
    return {
      source: this.source,
      anchors: this.times.map((t, i) => [pyRound(t, 4), Math.trunc(this.positions[i])]),
      bars: this.bars.map(b => [b.index, b.start, b.beats, !!b.pickup]),
    };
  }

  _extIbi(end) {
    const t = this.times, p = this.positions, i = end ? t.length - 2 : 0;
    return (t[i + 1] - t[i]) / (p[i + 1] - p[i]);
  }

  position(t) {
    const T = this.times, P = this.positions;
    if (t < T[0]) return P[0] + (t - T[0]) / this._extIbi(false);
    if (t > T[T.length - 1]) return P[P.length - 1] + (t - T[T.length - 1]) / this._extIbi(true);
    return interp(t, T, P);
  }

  time(p) {
    const T = this.times, P = this.positions;
    if (p < P[0]) return T[0] + (p - P[0]) * this._extIbi(false);
    if (p > P[P.length - 1]) return T[T.length - 1] + (p - P[P.length - 1]) * this._extIbi(true);
    return interp(p, P, T);
  }

  barOf(p) {
    p = Math.floor(p + 1e-9);
    const first = this.bars[0], last = this.bars[this.bars.length - 1];
    if (p < first.start) {
      const k = Math.ceil((first.start - p) / first.beats);
      return { index: first.index - k, start: first.start - k * first.beats, beats: first.beats, pickup: false };
    }
    if (p >= last.start + last.beats) {
      const k = Math.floor((p - last.start) / last.beats);
      return { index: last.index + k, start: last.start + k * last.beats, beats: last.beats, pickup: false };
    }
    return this.bars[searchsorted(this._barStarts, p, true) - 1];
  }

  toBBS(t, subs) {
    const q = roundHalfEven(this.position(t) * subs) / subs;
    const bar = this.barOf(q), rel = q - bar.start, beat = Math.floor(rel + 1e-9);
    return [bar.index, beat, roundHalfEven((rel - beat) * subs)];
  }

  fromBBS(bar, beat, sub, subs) {
    const b = this.bars.find(x => x.index === bar);
    let start;
    if (!b) {
      const last = bar > this.bars[this.bars.length - 1].index ? this.bars[this.bars.length - 1] : this.bars[0];
      start = last.start + (bar - last.index) * last.beats;
    } else start = b.start;
    return this.time(start + beat + sub / subs);
  }

  bpmAt(t) {
    const p = this.position(t);
    return 60.0 / (this.time(Math.floor(p) + 1) - this.time(Math.floor(p)));
  }

  medianBpm() {
    const T = this.times, P = this.positions;
    return 60.0 / median(diff(T).map((d, i) => d / (P[i + 1] - P[i])));
  }

  gridLines(subs, t0 = 0.0, t1 = null) {
    if (t1 == null) t1 = this.times[this.times.length - 1];
    const p0 = Math.ceil(this.position(t0) * subs), p1 = Math.floor(this.position(t1) * subs);
    const starts = new Set(this.bars.map(b => Math.trunc(b.start)));
    const out = [];
    for (let k = p0; k <= p1; k++) {
      const p = k / subs;
      out.push([this.time(p), k % subs ? 2 : (starts.has(Math.trunc(p)) ? 0 : 1)]);
    }
    return out;
  }

  midiEvents(ppq = 480) {                       // [startTimeS, [[tick, usPerBeat]], [[tick, num, den]]]
    const T = this.times, P = this.positions, p0 = this.bars[0].start;
    const tempos = [];
    for (let i = 0; i < T.length - 1; i++) {
      if (P[i + 1] <= p0) continue;
      const us = 1e6 * (T[i + 1] - T[i]) / (P[i + 1] - P[i]);
      const tick = !tempos.length ? 0 : roundHalfEven((P[i] - p0) * ppq);
      if (!tempos.length || roundHalfEven(us) !== tempos[tempos.length - 1][1]) tempos.push([tick, roundHalfEven(us)]);
    }
    const sigs = [];
    for (const b of this.bars) {
      if (!sigs.length || sigs[sigs.length - 1][1] !== b.beats) sigs.push([Math.trunc((b.start - p0) * ppq), b.beats, 4]);
    }
    return [this.time(p0), tempos, sigs];
  }
}

function dominantMeter(tm) { return mostCommon(tm.bars.filter(b => !b.pickup).map(b => b.beats)); }

// Settings layer: {bpm, first_downbeat, tempo_factor, meter, phase, nudge} (Python key names).
export function applyOverrides(tm, ov, duration = null) {
  ov = ov || {};
  const dur = duration != null ? duration : tm.times[tm.times.length - 1];
  const meter = Math.trunc(ov.meter || dominantMeter(tm));
  if (ov.bpm) tm = TempoMap.constant(Number(ov.bpm), Number(ov.first_downbeat ?? 0.0), meter, dur);
  let times = tm.times, pos = tm.positions;
  const f = ov.tempo_factor ?? 1;
  if (f == 2) {
    const t2 = [], p2 = [];
    for (let i = 0; i < times.length - 1; i++) { t2.push(times[i], (times[i] + times[i + 1]) / 2); p2.push(2 * pos[i], 2 * pos[i] + 1); }
    t2.push(times[times.length - 1]); p2.push(2 * pos[pos.length - 1]);
    times = t2; pos = p2;
  } else if (f == 0.5) {
    const keep = pos.map(p => pyMod(p, 2) === 0);
    times = times.filter((_, i) => keep[i]); pos = pos.filter((_, i) => keep[i]).map(p => Math.floor(p / 2));
  } else if (f != 1) throw new Error('tempo_factor must be 0.5, 1 or 2');
  if (f != 1 || ov.meter) {
    const pAt0 = times[0] <= 0 ? interp(0.0, times, pos) : pos[0];
    tm = new TempoMap(times, pos, makeBars([], pAt0, pos[pos.length - 1], meter), tm.source + '+ov');
  }
  const k = Math.trunc(ov.phase || 0);
  if (k) {
    const lengths = tm.bars.filter(b => b.index >= 0).map(b => b.beats);
    tm = new TempoMap(tm.times, tm.positions.map(p => p - k),
      makeBars(lengths, Math.max(tm.position(0.0), tm.positions[0]) - k, tm.positions[tm.positions.length - 1] - k, meter),
      tm.source + `+phase${k}`);
  }
  if (ov.nudge) tm = new TempoMap(tm.times.map(t => t + Number(ov.nudge)), tm.positions, tm.bars, tm.source + '+nudge');
  return tm;
}

// hits: [{t, lane, vel}] -> Cells sorted by (gridTime, lane); same-lane hits in one cell merge.
export function quantizeHits(hits, tm, subs, maxErrorSubs = 0.5) {
  const cells = new Map();
  for (const h of hits) {
    const t = Number(h.t), lane = h.lane, vel = Math.trunc(h.vel ?? 90);
    const p = tm.position(t) * subs, q = roundHalfEven(p);
    if (Math.abs(p - q) > maxErrorSubs + 1e-9) continue;
    const qp = q / subs, bar = tm.barOf(qp), rel = qp - bar.start;
    let beat = Math.floor(rel + 1e-9), sub = roundHalfEven((rel - beat) * subs);
    if (sub === subs) { beat += 1; sub = 0; }
    const key = `${bar.index},${beat},${sub},${lane}`;
    let c = { bar: bar.index, beat, sub, lane, velocity: vel, time: t, gridTime: tm.time(qp) };
    const o = cells.get(key);
    if (o) c = { ...c, velocity: Math.max(o.velocity, c.velocity), time: Math.min(o.time, c.time), gridTime: o.gridTime };
    cells.set(key, c);
  }
  return [...cells.values()].sort((a, b) => a.gridTime - b.gridTime || (a.lane < b.lane ? -1 : a.lane > b.lane ? 1 : 0));
}
