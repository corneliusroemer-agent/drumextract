// DrumExtract browser player. Plain ES module, no dependencies, no build step.
//
// Modules (each usable on its own):
//   AudioEngine  one AudioContext clock; one AudioBuffer per stem; play/pause/seek/rate/loop; per-track dB + mute
//   Synth        lookahead scheduler that plays the hit list through short synthesized drum voices
//   Waveform     min/max peaks (from a decoded AudioBuffer, or from server JSON of the same shape)
//   Score        editable lane grid (rows = BD/SD/HH/TT/CY, columns = grid cells) with highlight + waveform
//   createPlayer glue: controls, mixer, rAF loop, save-on-edit
//
// Data in:  { stems: {drums, no_drums, mix} urls or AudioBuffers, hits: [{t, lane, vel}], cells: [{t, bar, beat, sub}] }
// The clock: position(ctxTime) = anchor.pos + (ctxTime - anchor.ctx) * rate. Every consumer (sources,
// synth, highlight) derives from that one mapping, so nothing can drift; seek, rate changes and loop wraps
// just add an anchor (a restart of every source at one context time).

export const LANES = ['CY', 'HH', 'TT', 'SD', 'BD'];   // display order, top to bottom
export const LANE_NAMES = { CY: 'Cymbal', HH: 'Hi-hat', TT: 'Toms', SD: 'Snare', BD: 'Kick' };
export const dbToGain = db => (db <= -60 ? 0 : Math.pow(10, db / 20));
const START_DELAY = 0.03;
const MASTER_DB_DEFAULT = -6, MASTER_DB_KEY = 'drumextract-master-db';  // s; lets every source of a (re)start be scheduled for the same render quantum
// Time-stretcher for speeds other than 1x in 'keep' pitch mode (Signalsmith Stretch, MIT; patched, see THIRD_PARTY.md)
const STRETCH_URL = new URL('./vendor/signalsmith-stretch/SignalsmithStretch.mjs', import.meta.url).href;

function lowerBound(arr, x, key = v => v) {
  let lo = 0, hi = arr.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (key(arr[m]) < x) lo = m + 1; else hi = m; }
  return lo;
}
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));

async function fetchWithProgress(url, onBytes) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`${url}: HTTP ${resp.status}`);
  const total = Number(resp.headers.get('Content-Length')) || 0;
  if (!resp.body || !onBytes) return resp.arrayBuffer();
  const reader = resp.body.getReader(), chunks = [];
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value); got += value.length; onBytes(got, total);
  }
  const out = new Uint8Array(got);
  let o = 0; for (const c of chunks) { out.set(c, o); o += c.length; }
  return out.buffer;
}

// ---------------------------------------------------------------- AudioEngine
export class AudioEngine {
  constructor({ ctx, sampleRate } = {}) {
    this.ctx = ctx || new AudioContext(sampleRate ? { latencyHint: 'interactive', sampleRate } : { latencyHint: 'interactive' });
    // signal chain: tracks -> master (sum) -> volume (user's master volume) -> limiter -> speakers.
    // Stems, backing, original and synth can add up past 0 dBFS; the limiter catches that instead of clipping.
    this.master = new GainNode(this.ctx);
    this.volume = new GainNode(this.ctx, { gain: dbToGain(MASTER_DB_DEFAULT) });
    this.volumeDb = MASTER_DB_DEFAULT;
    this.limiter = new DynamicsCompressorNode(this.ctx, { threshold: -3, knee: 0, ratio: 20, attack: 0.001, release: 0.1 });
    this.master.connect(this.volume).connect(this.limiter).connect(this.ctx.destination);
    this.tracks = new Map();     // id -> {id, gain, buffer, srcs, db, muted, loading}
    this.duration = 0;
    this.rate = 1;
    this.playing = false;
    this._pos = 0;               // position while paused
    // While playing: anchors [{ctx, pos, rate, wrap?}] sorted by ctx. Each one is a sample-accurate restart of
    // every source (play, seek, rate change, loop wrap); between two anchors the clock runs linearly.
    this._anchors = [];
    this.loop = null;            // {a, b} in seconds, or null
    this.loopLookahead = 0.25; this.hiddenLoopLookahead = 1.5;   // s; wraps are scheduled this far ahead
    this._loopTimer = null;
    this._listeners = new Set();
    // Pitch at speeds other than 1x. 'keep': each buffer track plays through its own time-stretcher node, driven
    // by the same anchors as the sources (the node maps context time to buffer position itself and compensates its
    // own latency); 'tape': AudioBufferSourceNode playbackRate, pitch follows speed. At 1x both play the sources.
    this.pitchMode = 'keep';
    this.stretchError = null;    // set when the stretcher cannot load; 'keep' then plays like 'tape'
    this.stretchBlockMs = { drums: 60 };   // per track id; shorter blocks keep drum hits tighter (default 120 ms)
    this.stretchOffset = 0.001;  // s; the stretched output lags the schedule by this much (measured), so it is scheduled early
  }

  on(fn) { this._listeners.add(fn); return () => this._listeners.delete(fn); }
  _emit(type, detail) { for (const fn of this._listeners) fn(type, detail); }

  // --- clock
  _anchorAt(ctxTime) {
    const A = this._anchors;
    let i = A.length - 1;
    while (i > 0 && A[i].ctx > ctxTime) i--;
    return A[i];
  }
  positionAt(ctxTime) {
    if (!this.playing) return this._pos;
    const a = this._anchorAt(ctxTime);
    return a.pos + Math.max(0, ctxTime - a.ctx) * a.rate;
  }
  get position() { return this.positionAt(this.ctx.currentTime); }
  // the clock as linear pieces covering context times [c0, c1): [{ctx0, ctx1, anchor}] (for scheduling)
  segments(c0, c1) {
    const out = [], A = this._anchors;
    if (!this.playing) return out;
    for (let i = 0; i < A.length; i++) {
      const s = Math.max(c0, A[i].ctx), e = Math.min(c1, i + 1 < A.length ? A[i + 1].ctx : Infinity);
      if (e > s) out.push({ ctx0: s, ctx1: e, anchor: A[i] });
    }
    return out;
  }
  // position the listener hears now (ctx.currentTime runs ahead of the speaker by the output latency)
  audiblePosition() {
    if (!this.playing) return this._pos;
    let t = this.ctx.currentTime;
    const ts = this.ctx.getOutputTimestamp ? this.ctx.getOutputTimestamp() : null;
    if (ts && ts.contextTime > 0) t = ts.contextTime + (performance.now() - ts.performanceTime) / 1000;
    return clamp(this.positionAt(Math.min(t, this.ctx.currentTime)), 0, this.duration);
  }

  // --- tracks
  addBus(id, db = 0, muted = false) {
    if (this.tracks.has(id)) return this.tracks.get(id);
    const t = { id, gain: new GainNode(this.ctx, { gain: 0 }), buffer: null, srcs: [], st: null, db, muted, loading: null };
    t.gain.connect(this.master);
    this.tracks.set(id, t);
    this._applyGain(t, true);
    return t;
  }
  // stems: [{id, url | buffer (AudioBuffer), db, muted}]; resolves when all are decoded. Safe to call while playing:
  // a track that arrives late starts in sync at the current position.
  load(stems, onProgress) {
    return Promise.all(stems.map(s => {
      const t = this.addBus(s.id, s.db ?? 0, s.muted ?? false);
      if (t.buffer || t.loading) return t.loading;
      t.loading = (async () => {
        if (s.buffer) t.buffer = s.buffer;   // already decoded (in-browser processing)
        else t.buffer = await this.ctx.decodeAudioData(await fetchWithProgress(s.url, onProgress && ((got, total) => onProgress(s.id, got, total))));
        this.duration = Math.max(this.duration, t.buffer.duration);
        if (this.playing) this._joinTrack(t);
        if (this._wantStretch(this.rate) || [...this.tracks.values()].some(u => u.st)) this._ensureStretch();
        else if (this.pitchMode === 'keep') this._stretchModule();   // fetch and compile ahead of the first speed change
        this._emit('loaded', s.id);
      })();
      return t.loading;
    }));
  }
  setMasterVolume(db) {
    this.volumeDb = clamp(db, -60, 6);
    this.volume.gain.setTargetAtTime(dbToGain(this.volumeDb), this.ctx.currentTime, 0.01);
    this._emit('volume', this.volumeDb);
  }
  setVolume(id, db) { const t = this.tracks.get(id); t.db = db; this._applyGain(t); this._emit('mix', id); }
  setMute(id, muted) { const t = this.tracks.get(id); t.muted = muted; this._applyGain(t); this._emit('mix', id); }
  _applyGain(t, now = false) {
    const g = t.muted ? 0 : dbToGain(t.db);
    if (now) t.gain.gain.value = g;
    else t.gain.gain.setTargetAtTime(g, this.ctx.currentTime, 0.01);  // 10 ms smoothing, no zipper clicks
  }

  // --- sources
  _startSrc(t, when, pos, rate) {
    if (!t.buffer || pos >= t.buffer.duration) return;
    const src = new AudioBufferSourceNode(this.ctx, { buffer: t.buffer, playbackRate: rate });
    src.connect(t.gain);
    src.startAt = when; src.stopAt = Infinity;
    src.onended = () => { src.disconnect(); const i = t.srcs.indexOf(src); if (i >= 0) t.srcs.splice(i, 1); };
    src.start(when, pos);
    t.srcs.push(src);
  }
  // end t's sources at `when` (never later than an end already scheduled); ones that would start at or after it never play
  _stopTrack(t, when) {
    for (const s of t.srcs) {
      if (when >= s.stopAt) continue;
      s.stopAt = when;
      try { s.stop(s.startAt >= when ? 0 : when); } catch (e) { /* already stopped */ }
    }
    if (t.st?.node) t.st.node.schedule({ active: false, output: when, outputTime: when });
  }
  // play t from anchor a: through its stretcher (scheduled on the node's own clock map), or as a source
  _startTrack(t, a) {
    if (t.st?.node && this._wantStretch(a.rate)) {
      const out = a.ctx - this.stretchOffset;
      t.st.node.schedule({ active: !!t.buffer && a.pos < t.buffer.duration, input: a.pos, rate: a.rate, output: out, outputTime: out });
    } else this._startSrc(t, a.ctx, a.pos, a.rate);
  }
  // restart every source at anchor.ctx from anchor.pos at anchor.rate; anchors at or after it are superseded
  _restartAt(anchor) {
    const now = this.ctx.currentTime;
    const A = this._anchors.filter(a => a.ctx < anchor.ctx);
    while (A.length > 1 && A[1].ctx <= now) A.shift();   // pieces entirely in the past
    A.push(anchor);
    this._anchors = A;
    for (const t of this.tracks.values()) { this._stopTrack(t, anchor.ctx); this._startTrack(t, anchor); }
    this._emit('reanchor', { when: anchor.ctx });
  }
  // a track decoded (or its stretcher ready) while playing: start it in sync now, and at every restart already scheduled
  _joinTrack(t) {
    const when = this.ctx.currentTime + START_DELAY;
    this._stopTrack(t, when);
    this._startTrack(t, { ctx: when, pos: this.positionAt(when), rate: this._anchorAt(when).rate });
    for (const a of this._anchors) if (a.ctx > when) { this._stopTrack(t, a.ctx); this._startTrack(t, a); }
  }

  // --- pitch mode and time-stretching
  _wantStretch(rate) { return this.pitchMode === 'keep' && rate !== 1 && !this.stretchError; }
  setPitchMode(mode) {
    mode = mode === 'tape' ? 'tape' : 'keep';
    if (mode === this.pitchMode) return;
    this.pitchMode = mode;
    if (this._wantStretch(this.rate)) this._ensureStretch();
    if (this.playing && this.rate !== 1) {   // seamless switch at the clock's position
      const when = this.ctx.currentTime + START_DELAY;
      this._restartAt({ ctx: when, pos: this.positionAt(when), rate: this.rate });
      this._tickLoop();
    }
    this._emit('pitchmode', mode);
  }
  _stretchModule() {
    this._stretchImport ??= import(STRETCH_URL).then(m => m.default).catch(e => this._stretchFailed(e));
    return this._stretchImport;
  }
  _stretchFailed(e) {
    if (this.stretchError) return null;
    this.stretchError = String(e?.message || e);
    console.warn('time-stretcher unavailable, speed changes pitch:', this.stretchError);
    this._emit('stretcherror', this.stretchError);
    return null;
  }
  // one stretcher node per loaded buffer track, created on first need (each holds a copy of its track's samples);
  // a track keeps playing as a source until its node is ready, then switches over in sync
  _ensureStretch() {
    for (const t of this.tracks.values()) {
      if (!t.buffer || t.st) continue;
      t.st = { node: null };
      this._makeStretch(t).catch(e => { t.st = null; this._stretchFailed(e); });
    }
  }
  async _makeStretch(t) {
    const create = await this._stretchModule();
    if (!create) { t.st = null; return; }
    const b = t.buffer, node = await create(this.ctx, { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [Math.min(2, b.numberOfChannels)] });
    const ms = this.stretchBlockMs[t.id];
    if (ms) await node.configure({ blockMs: ms, intervalMs: ms / 4 });
    const chans = [];
    for (let c = 0; c < Math.min(2, b.numberOfChannels); c++) chans.push(b.getChannelData(c).slice());
    await node.addBuffers(chans, chans.map(x => x.buffer));   // transferred, not copied again
    node.connect(t.gain);
    t.st.node = node;
    if (this.playing && this._anchors.some(x => this._wantStretch(x.rate))) this._joinTrack(t);
  }

  // --- transport
  async play() {
    if (this.playing) return;
    const resumed = this.ctx.resume();   // called synchronously inside the user's gesture (iOS needs that)
    await resumed;
    if (this.playing) return;
    if (this._pos >= this.duration - 0.01) this._pos = this.loop ? this.loop.a : 0;
    this.playing = true;
    this._anchors = [];
    this._restartAt({ ctx: this.ctx.currentTime + START_DELAY, pos: this._pos, rate: this.rate });
    this._syncLoopTimer();
    this._emit('play');
  }
  pause() {
    if (!this.playing) return;
    const pos = clamp(this.position, 0, this.duration);
    const now = this.ctx.currentTime;
    for (const t of this.tracks.values()) this._stopTrack(t, now);
    this.playing = false;
    this._anchors = [];
    this._pos = pos;
    this._syncLoopTimer();
    this._emit('pause');
  }
  toggle() { return this.playing ? this.pause() : this.play(); }
  seek(pos) {
    pos = clamp(pos, 0, this.duration);
    if (this.playing) {
      this._restartAt({ ctx: this.ctx.currentTime + START_DELAY, pos, rate: this.rate });
      this._tickLoop();
    } else {
      this._pos = pos;
    }
    this._emit('seek', pos);
  }
  // Rate change = restart every source at the exact position the clock reaches at `when`, at the new
  // rate. Sample-accurate (AudioParam automation of playbackRate would only be quantum-accurate).
  // In 'keep' pitch mode the buffer tracks play through time-stretchers instead (see _startTrack).
  setRate(rate) {
    if (rate === this.rate) return;
    if (this._wantStretch(rate)) this._ensureStretch();
    if (this.playing) {
      const when = this.ctx.currentTime + START_DELAY;
      const pos = this.positionAt(when);
      this.rate = rate;
      this._restartAt({ ctx: when, pos, rate });
      this._tickLoop();
    } else {
      this.rate = rate;
    }
    this._emit('rate', rate);
  }

  // --- loop: {a, b} in seconds (the whole song: {a: 0, b: duration}), or null. At b every source restarts at a,
  // scheduled ahead on the audio clock, so the wrap is sample-accurate and gapless. Started outside [a, b), playback
  // runs to the end of the song and then wraps to a.
  setLoop(range) {
    const r = range && { a: clamp(range.a, 0, this.duration), b: clamp(range.b, 0, this.duration) };
    this.loop = r && r.b - r.a >= 0.05 ? r : null;
    if (this.playing) {
      const when = this.ctx.currentTime + START_DELAY;
      // a wrap of the previous loop that has not happened yet: replace it by a seamless restart
      if (this._anchors.some(a => a.wrap && a.ctx >= when)) this._restartAt({ ctx: when, pos: this.positionAt(when), rate: this.rate });
      this._tickLoop();
    }
    this._syncLoopTimer();
    this._emit('loop', this.loop);
  }
  _syncLoopTimer() {
    const want = this.playing && this.loop;
    if (want && !this._loopTimer) this._loopTimer = setInterval(() => this._tickLoop(), 25);
    else if (!want && this._loopTimer) { clearInterval(this._loopTimer); this._loopTimer = null; }
  }
  _tickLoop() {
    if (!this.playing || !this.loop) return;
    const { a, b } = this.loop, now = this.ctx.currentTime;
    const ahead = (typeof document !== 'undefined' && document.hidden) ? this.hiddenLoopLookahead : this.loopLookahead;
    for (let guard = 0; guard < 64; guard++) {
      const last = this._anchors[this._anchors.length - 1];
      const end = last.pos < b - 1e-6 ? b : this.duration;
      let when = last.ctx + Math.max(0, end - last.pos) / last.rate;
      if (when > now + ahead) break;
      if (when < now + 0.005) when = now + START_DELAY;   // timer stalled past the loop end: wrap as soon as possible
      this._restartAt({ ctx: when, pos: a, rate: last.rate, wrap: true });
      this._emit('wrap', { when });
    }
  }
  // call from the UI loop; stops at the end of the longest track (unless looping)
  checkEnded() {
    if (this.playing && !this.loop && this.duration && this.position >= this.duration) {
      this.pause();
      this._pos = this.duration;
      this._emit('ended');
    }
  }
}

// ---------------------------------------------------------------- Synth
let _noise = new WeakMap();
function noiseBuffer(ctx) {
  if (!_noise.has(ctx)) {
    const b = new AudioBuffer({ length: ctx.sampleRate, sampleRate: ctx.sampleRate, numberOfChannels: 1 });
    const x = b.getChannelData(0);
    for (let i = 0; i < x.length; i++) x[i] = Math.random() * 2 - 1;
    _noise.set(ctx, b);
  }
  return _noise.get(ctx);
}
function env(ctx, out, t, peak, decay, attack = 0.001) {
  const g = new GainNode(ctx, { gain: 0 });
  g.gain.setValueAtTime(0, t);
  g.gain.linearRampToValueAtTime(peak, t + attack);
  g.gain.exponentialRampToValueAtTime(0.0005, t + attack + decay);
  g.connect(out);
  return g;
}
function noise(ctx, t, dur) {
  const s = new AudioBufferSourceNode(ctx, { buffer: noiseBuffer(ctx) });
  s.start(t, Math.random() * 0.5); s.stop(t + dur);
  return s;
}
function osc(ctx, type, t, dur, f0, f1, fTime) {
  const o = new OscillatorNode(ctx, { type, frequency: f0 });
  if (f1) { o.frequency.setValueAtTime(f0, t); o.frequency.exponentialRampToValueAtTime(f1, t + fTime); }
  o.start(t); o.stop(t + dur);
  return o;
}
// Each voice works on any BaseAudioContext (so the same code can pre-render into an OfflineAudioContext).
// Returns the source nodes so a scheduled voice can be cancelled.
export const VOICES = {
  BD(ctx, out, t, v) { const o = osc(ctx, 'sine', t, 0.4, 160, 45, 0.1); o.connect(env(ctx, out, t, v, 0.35)); return [o]; },
  SD(ctx, out, t, v) {
    const n = noise(ctx, t, 0.25), o = osc(ctx, 'triangle', t, 0.15, 190);
    n.connect(new BiquadFilterNode(ctx, { type: 'bandpass', frequency: 1800, Q: 0.7 })).connect(env(ctx, out, t, v * 0.9, 0.17));
    o.connect(env(ctx, out, t, v * 0.5, 0.08));
    return [n, o];
  },
  HH(ctx, out, t, v) {
    const n = noise(ctx, t, 0.08);
    n.connect(new BiquadFilterNode(ctx, { type: 'highpass', frequency: 7000 })).connect(env(ctx, out, t, v * 0.6, 0.045));
    return [n];
  },
  TT(ctx, out, t, v) { const o = osc(ctx, 'sine', t, 0.35, 200, 110, 0.2); o.connect(env(ctx, out, t, v * 0.8, 0.3)); return [o]; },
  CY(ctx, out, t, v) {
    const n = noise(ctx, t, 1.0);
    n.connect(new BiquadFilterNode(ctx, { type: 'highpass', frequency: 5000 })).connect(env(ctx, out, t, v * 0.45, 0.9, 0.002));
    return [n];
  },
};

export class Synth {
  // Plays hits through engine bus `busId`. Works in windows of context time: for each linear piece of the
  // engine clock in the window (engine.segments), the hits inside it are scheduled on that piece's mapping,
  // so they stay in sync with the stems at any rate and across loop wraps (voices keep their pitch).
  constructor(engine, { busId = 'synth', db = -6, muted = false, lookahead = 0.2, hiddenLookahead = 1.5, interval = 25 } = {}) {
    this.engine = engine;
    this.ctx = engine.ctx;
    this.out = engine.addBus(busId, db, muted).gain;
    this.lookahead = lookahead; this.hiddenLookahead = hiddenLookahead;
    this.hits = [];
    this._until = 0;         // context time up to which hits are scheduled
    this._voices = [];       // {start, end, nodes}
    this.log = null;         // set to [] to record {t, lane, when} (tests)
    engine.on((type, d) => {
      if (type === 'play' || type === 'seek' || type === 'pause') this._reset();
      else if (type === 'reanchor') this._rewind(d.when);   // rate change, loop wrap: the clock changes at d.when
    });
    this._timer = setInterval(() => this._schedule(), interval);
  }
  setHits(hits) { this.hits = hits.slice().sort((a, b) => a.t - b.t); this._reset(); }
  destroy() { clearInterval(this._timer); this._cancel(); }
  // stop voices that start at or after `from` (all by default)
  _cancel(from = -Infinity) {
    const keep = [];
    for (const v of this._voices) {
      if (v.start < from) { keep.push(v); continue; }
      for (const n of v.nodes) { try { n.stop(); } catch (e) { /* ok */ } }
    }
    this._voices = keep;
  }
  _reset() { this._cancel(); this._until = this.ctx.currentTime; this._schedule(); }
  _rewind(when) { this._cancel(when); this._until = Math.min(this._until, when); this._schedule(); }
  _schedule() {
    const e = this.engine;
    if (!e.playing) return;
    const now = this.ctx.currentTime;
    this._voices = this._voices.filter(v => v.end > now);
    // background tabs clamp timers to >= 1 s, so look further ahead when hidden
    const ahead = (typeof document !== 'undefined' && document.hidden) ? this.hiddenLookahead : this.lookahead;
    const c0 = Math.max(this._until, now - 0.01), c1 = now + ahead;   // older than 10 ms (timer stalled): dropped, not flammed
    if (c1 <= c0) return;
    for (const { ctx0, ctx1, anchor: a } of e.segments(c0, c1)) {
      const p0 = a.pos + (ctx0 - a.ctx) * a.rate, p1 = a.pos + (ctx1 - a.ctx) * a.rate;
      for (let i = lowerBound(this.hits, p0, h => h.t); i < this.hits.length && this.hits[i].t < p1; i++) {
        const h = this.hits[i], voice = VOICES[h.lane];
        if (!voice) continue;
        const when = a.ctx + (h.t - a.pos) / a.rate;
        const nodes = voice(this.ctx, this.out, Math.max(when, now), clamp((h.vel ?? 100) / 127, 0.05, 1));
        this._voices.push({ start: when, end: when + 1.2, nodes });
        if (this.log) this.log.push({ t: h.t, lane: h.lane, when });
      }
    }
    this._until = c1;
  }
}

// Offline alternative: render the whole hit list into one AudioBuffer (then play it as a normal stem).
// Rendered in short segments: Chromium processes every connected node on every render quantum, started
// or not, so one OfflineAudioContext holding all voices of a song is quadratic-ish and very slow.
export async function renderHits(hits, duration, sampleRate = 44100, segment = 4) {
  const tail = 1.2, n = Math.ceil((duration + tail) * sampleRate);
  const out = new AudioBuffer({ length: n, sampleRate, numberOfChannels: 1 });
  const y = out.getChannelData(0);
  for (let s0 = 0; s0 < duration; s0 += segment) {
    const hs = hits.filter(h => h.t >= s0 && h.t < s0 + segment);
    if (!hs.length) continue;
    const ctx = new OfflineAudioContext({ numberOfChannels: 1, length: Math.ceil((segment + tail) * sampleRate), sampleRate });
    for (const h of hs) VOICES[h.lane]?.(ctx, ctx.destination, h.t - s0, clamp((h.vel ?? 100) / 127, 0.05, 1));
    const x = (await ctx.startRendering()).getChannelData(0), o = Math.round(s0 * sampleRate);
    for (let i = 0, e = Math.min(x.length, n - o); i < e; i++) y[o + i] += x[i];
  }
  return out;
}

// ---------------------------------------------------------------- Waveform
export class Waveform {
  constructor({ pps, min, max }) { this.pps = pps; this.min = min; this.max = max; }
  // pps = peaks per second; 200 => 5 ms resolution, 60k pairs for 5 min
  static fromAudioBuffer(buf, pps = 200) {
    const per = Math.max(1, Math.round(buf.sampleRate / pps)), n = Math.ceil(buf.length / per);
    const mn = new Float32Array(n), mx = new Float32Array(n);
    const chans = [];
    for (let c = 0; c < buf.numberOfChannels; c++) chans.push(buf.getChannelData(c));
    for (let p = 0; p < n; p++) {
      let lo = 0, hi = 0;
      const e = Math.min(buf.length, (p + 1) * per);
      for (const x of chans) for (let i = p * per; i < e; i++) { const v = x[i]; if (v < lo) lo = v; else if (v > hi) hi = v; }
      mn[p] = lo; mx[p] = hi;
    }
    return new Waveform({ pps: buf.sampleRate / per, min: mn, max: mx });
  }
  static fromJSON(j) { return new Waveform({ pps: j.pps, min: Float32Array.from(j.min), max: Float32Array.from(j.max) }); }
  // filled SVG path between x0..x1 px; tOf(x) maps pixel -> seconds (piecewise linear for tempo maps)
  pathD(x0, x1, tOf, yMid, half) {
    const top = [], bot = [];
    const n = this.min.length;
    let peak = 1e-6;
    const cols = [];
    for (let x = x0; x < x1; x++) {
      const a = Math.max(0, Math.floor(tOf(x) * this.pps)), b = Math.min(n, Math.max(a + 1, Math.ceil(tOf(x + 1) * this.pps)));
      let lo = 0, hi = 0;
      for (let i = a; i < b; i++) { if (this.min[i] < lo) lo = this.min[i]; if (this.max[i] > hi) hi = this.max[i]; }
      cols.push([x, lo, hi]);
    }
    for (const [, lo, hi] of cols) peak = Math.max(peak, hi, -lo);
    const s = half / Math.max(peak, 0.25);   // mild per-row normalisation, quiet rows stay quiet
    for (const [x, lo, hi] of cols) { top.push(`${x},${(yMid - hi * s).toFixed(1)}`); bot.push(`${x},${(yMid - lo * s).toFixed(1)}`); }
    return top.length ? `M${top.join('L')}L${bot.reverse().join('L')}Z` : '';
  }
}

// ---------------------------------------------------------------- Score
const SVGNS = 'http://www.w3.org/2000/svg';
function el(parent, tag, attrs = {}, text) {
  const e = document.createElementNS(SVGNS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text !== undefined) e.textContent = text;
  if (parent) parent.appendChild(e);
  return e;
}

export class Score {
  // container: a scrollable element. onEdit(hits, change) fires after a toggle; onSeek(t) on header/waveform click.
  // barsPerRow 'auto': as many bars (up to maxBarsPerRow) as fit with cells at least minCellW px wide; on a touch
  // screen cells and lanes are sized as tap targets. The score re-renders when the container width changes.
  constructor(container, { barsPerRow = 'auto', maxBarsPerRow = 4, minCellW, laneH, waveH = 40, labelW, lanes = LANES, onEdit, onSeek } = {}) {
    const coarse = typeof matchMedia !== 'undefined' && matchMedia('(pointer: coarse)').matches;
    minCellW ??= coarse ? 21 : 8; laneH ??= coarse ? 26 : 19; labelW ??= coarse ? 36 : 66;
    Object.assign(this, { container, barsPerRow, maxBarsPerRow, minCellW, laneH, waveH, labelW, lanes, onEdit, onSeek });
    this.headH = coarse ? 32 : 16;    // bar-number strip; on touch tall enough for the loop handles' 32 px targets
    this.handleW = coarse ? 32 : 14;  // hit width of a loop-edge handle
    this.cells = []; this.hits = []; this.waveform = null;
    this.follow = true;
    this._cur = -2; this._curRow = -1;
    container.classList.add('dx-score');
    container.addEventListener('click', e => {   // the click that ends a drag / long-press selection is not a seek
      if (this._selEnd && performance.now() - this._selEnd < 400) { this._selEnd = 0; return; }
      this._selEnd = 0;
      this._click(e);
    });
    this.loopBars = null;   // [first, last] bar numbers of the selected loop range, or null
    this._initLoopSelect();
    if (typeof ResizeObserver !== 'undefined') {
      let pending = 0;
      this._ro = new ResizeObserver(() => {
        if (pending || !this.rows?.length || Math.abs(this._width() - this.W) < 2) return;
        pending = requestAnimationFrame(() => { pending = 0; if (Math.abs(this._width() - this.W) >= 2) this.render(); });
      });
      this._ro.observe(container);
    }
  }
  // displayed bar number: the first complete bar is 1; a pickup before it has none
  barLabel(bar) { return bar < (this.bar1 ?? 0) ? '' : String(bar - (this.bar1 ?? 0) + 1); }
  _width() { return Math.max(200, this.container.clientWidth - 4); }
  destroy() { this._ro?.disconnect(); }
  setWaveform(w) { this.waveform = w; this.render(); }
  setGrid(cells) { this.cells = cells.slice().sort((a, b) => a.t - b.t); this.render(); }
  setHits(hits) { this.hits = hits.slice(); this._assign(); this._drawAllHits(); }

  // nearest cell for every hit; cellMap: cell index -> {lane: hit}
  _assign() {
    const T = this.cells.map(c => c.t);
    this.cellMap = new Map();
    for (const h of this.hits) {
      let i = lowerBound(T, h.t);
      if (i === T.length || (i > 0 && h.t - T[i - 1] < T[i] - h.t)) i--;
      if (i < 0) continue;
      if (!this.cellMap.has(i)) this.cellMap.set(i, {});
      this.cellMap.get(i)[h.lane] = h;
    }
  }
  render() {
    const t0 = performance.now();
    this.container.replaceChildren();
    this.rows = [];
    this._cur = -2; this._curRow = -1;
    if (!this.cells.length) return;
    const W = this._width();
    this.W = W;
    const head = this.headH, gridH = this.lanes.length * this.laneH;
    this.head = head; this.gridH = gridH;
    const H = head + gridH + this.waveH + 6;
    // group cells into bars, bars into rows
    const bars = [];
    this.cells.forEach((c, i) => {
      if (!bars.length || c.bar !== this.cells[bars[bars.length - 1][0]].bar) bars.push([]);
      bars[bars.length - 1].push(i);
    });
    // Cells sit at their (beat, sub) slot with a full bar's cell width. The first and last bar are
    // usually cut by the song's start/end: they keep the cell width of a complete bar instead of
    // stretching their few cells over the whole bar (lead-in before the first beat, the tail).
    const subs = this.cells.reduce((m, c) => Math.max(m, c.sub + 1), 1);
    const full = bars.find(cs => this.cells[cs[0]].beat === 0 && this.cells[cs[0]].sub === 0);
    this.bar1 = full ? this.cells[full[0]].bar : this.cells[0].bar;
    const counts = new Map();
    for (const cs of bars.slice(1, -1)) counts.set(cs.length, (counts.get(cs.length) || 0) + 1);
    const nominal = counts.size ? [...counts].sort((a, b) => b[1] - a[1] || b[0] - a[0])[0][0] : 4 * subs;
    const slotsOf = (cs, bi) => (bi === 0 || bi === bars.length - 1) ? Math.max(cs.length, nominal) : cs.length;
    const bpr = this.barsPerRow === 'auto' ? clamp(Math.floor((W - this.labelW) / (nominal * this.minCellW)), 1, this.maxBarsPerRow) : this.barsPerRow;
    this.bpr = bpr;
    const barW = (W - this.labelW) / bpr;
    this.cellX = new Float64Array(this.cells.length); this.cellW = new Float64Array(this.cells.length);
    this.cellRow = new Int32Array(this.cells.length);
    for (let b0 = 0; b0 < bars.length; b0 += bpr) {
      const r = this.rows.length;
      const svg = el(null, 'svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, class: 'dx-row', 'data-row': r });
      const rowBars = bars.slice(b0, b0 + bpr);
      const idx = rowBars.flat();
      // grid geometry
      rowBars.forEach((cellsOfBar, j) => {
        const bi = b0 + j, n = slotsOf(cellsOfBar, bi), w = barW / n;
        const first = this.cells[cellsOfBar[0]];
        const off = bi === 0 ? Math.max(0, Math.min(n - cellsOfBar.length, first.beat * subs + first.sub)) : 0;   // lead-in: right-aligned
        cellsOfBar.forEach((ci, k) => { this.cellX[ci] = this.labelW + j * barW + (off + k) * w; this.cellW[ci] = w; this.cellRow[ci] = r; });
      });
      el(svg, 'rect', { x: this.labelW, y: head, width: rowBars.length * barW, height: gridH, class: 'dx-bg' });
      const loopG = el(svg, 'g', { class: 'dx-loop' });
      rowBars.forEach((cellsOfBar, j) => {   // part of a cut bar outside the song: shaded
        const x0 = this.labelW + j * barW, xa = this.cellX[cellsOfBar[0]], ci = cellsOfBar[cellsOfBar.length - 1], xb = this.cellX[ci] + this.cellW[ci];
        if (xa - x0 > 1) el(svg, 'rect', { x: x0, y: head, width: xa - x0, height: gridH, class: 'dx-out' });
        if (x0 + barW - xb > 1) el(svg, 'rect', { x: xb, y: head, width: x0 + barW - xb, height: gridH, class: 'dx-out' });
      });
      const hl = el(svg, 'rect', { x: -100, y: head, width: 0, height: gridH + this.waveH + 4, class: 'dx-hl' });
      let d = '', dBeat = '', dBar = '';
      for (const ci of idx) {
        const x = this.cellX[ci].toFixed(1), c = this.cells[ci];
        if (c.beat === 0 && c.sub === 0) dBar += `M${x} ${head - 4}V${head + gridH}`;
        else if (c.sub === 0) dBeat += `M${x} ${head}V${head + gridH}`;
        else d += `M${x} ${head}V${head + gridH}`;
      }
      const xEnd = this.labelW + rowBars.length * barW;
      rowBars.forEach((_, j) => { dBar += `M${(this.labelW + j * barW).toFixed(1)} ${head - 4}V${head + gridH}`; });
      dBar += `M${xEnd.toFixed(1)} ${head - 4}V${head + gridH}`;
      for (let l = 0; l <= this.lanes.length; l++) d += `M${this.labelW} ${head + l * this.laneH}H${xEnd.toFixed(1)}`;
      el(svg, 'path', { d, class: 'dx-grid' }); el(svg, 'path', { d: dBeat, class: 'dx-beat' }); el(svg, 'path', { d: dBar, class: 'dx-bar' });
      const longNames = this.labelW >= 60;
      this.lanes.forEach((lane, l) => {
        const yc = head + l * this.laneH + this.laneH / 2;
        el(svg, 'circle', { cx: 6, cy: yc, r: 3.5, class: `dx-dot dx-dot-${lane}` });
        el(svg, 'text', { x: 14, y: yc + 4, class: 'dx-lane' }, longNames ? LANE_NAMES[lane] : lane);
      });
      rowBars.forEach((cellsOfBar, j) => el(svg, 'text', { x: this.labelW + j * barW + 3, y: head - 5, class: 'dx-barno' }, this.barLabel(this.cells[cellsOfBar[0]].bar)));
      // waveform under the grid, on the same time->x mapping as the cells
      const wave = el(svg, 'path', { class: 'dx-wave' });
      const hitsG = el(svg, 'g', { class: 'dx-hits' });
      const ph = el(svg, 'line', { x1: -10, x2: -10, y1: head - 4, y2: H - 2, class: 'dx-playhead' });
      const handleG = el(svg, 'g', { class: 'dx-handles' });   // on top: the loop-edge handles take pointer events first
      this.container.appendChild(svg);
      const rbars = rowBars.map((cellsOfBar, j) => ({ bar: this.cells[cellsOfBar[0]].bar, x0: this.labelW + j * barW, x1: this.labelW + (j + 1) * barW }));
      this.rows.push({ svg, idx, hl, ph, wave, hitsG, loopG, handleG, bars: rbars, x0: this.labelW, x1: xEnd, gi: b0, barW });
    }
    this.barNums = bars.map(cs => this.cells[cs[0]].bar);
    this._drawWaves();
    this._drawLoop();
    this._assign();
    this._drawAllHits();
    this.renderMs = performance.now() - t0;
  }
  // ---- loop range. Set by dragging across the bar numbers (mouse), shift-click, long-press + drag (touch), or by
  // dragging the handles on the range's edges. Every drag works across rows: the bar under the pointer comes from the
  // rows' geometry, not from the element under it, and the score scrolls when the pointer nears the top or bottom edge.
  _barAt(row, x) { for (const b of row.bars) if (x >= b.x0 && x < b.x1) return b.bar; return null; }
  _inHeader(e) {
    const svg = e.target.closest?.('svg.dx-row');
    if (!svg) return null;
    const row = this.rows[Number(svg.dataset.row)], box = svg.getBoundingClientRect(), x = e.clientX - box.left, y = e.clientY - box.top;
    return y < this.head && x >= row.x0 && x < row.x1 ? this._barAt(row, x) : null;
  }
  // the row nearest to a client y (a point between two rows belongs to the closer one), and x within it
  _rowAt(cx, cy) {
    let best = null, bestD = Infinity;
    for (const row of this.rows) {
      const r = row.svg.getBoundingClientRect(), d = cy < r.top ? r.top - cy : cy > r.bottom ? cy - r.bottom : 0;
      if (d < bestD) { bestD = d; best = { row, x: cx - r.left }; }
      if (d === 0) break;
    }
    return best;
  }
  // bar under a client point: edge null = the bar containing it; edge 'a' / 'b' = the bar starting / ending at the
  // nearest bar line (what a loop-edge handle snaps to)
  _barAtPoint(cx, cy, edge = null) {
    const hit = this._rowAt(cx, cy);
    if (!hit) return null;
    const { row, x } = hit, n = row.bars.length, N = this.barNums.length, f = (x - row.x0) / row.barW;
    if (!edge) return this.barNums[row.gi + clamp(Math.floor(f), 0, n - 1)];
    const k = clamp(Math.round(f), 0, n);
    return edge === 'a' ? this.barNums[clamp(row.gi + k, 0, N - 1)] : this.barNums[clamp(row.gi + k - 1, 0, N - 1)];
  }
  // the element that scrolls the score: the container when it has its own scrollbar (phone layout), else the page
  _scroller() {
    const c = this.container;
    return c.scrollHeight > c.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(c).overflowY) ? c : null;
  }
  // scroll speed (px per second) for a pointer at client y: non-zero within `zone` px of the visible score's edges
  _edgeSpeed(cy, zone = 48) {
    const c = this._scroller(), [insetTop, insetBottom] = this.scrollInsets?.() || [0, 0];
    let top = insetTop, bottom = innerHeight - insetBottom;
    if (c) { const r = c.getBoundingClientRect(); top = Math.max(top, r.top); bottom = Math.min(bottom, r.bottom); }
    const v = cy < top + zone ? -(top + zone - cy) : cy > bottom - zone ? cy - (bottom - zone) : 0;
    return clamp(v / zone, -2, 2) * 800;
  }
  _initLoopSelect() {
    const c = this.container;
    // sel: {mode: 'select' | 'a' | 'b', anchor, moved, touch, prev, x, y}. 'select' spans anchor..bar under the
    // pointer; 'a' / 'b' move the start / end edge and keep the other one (anchor).
    let sel = null, raf = 0;
    const update = () => {
      if (!sel) return;
      const bar = this._barAtPoint(sel.x, sel.y, sel.mode === 'select' ? null : sel.mode);
      if (bar == null) return;
      let range = [sel.anchor, bar];
      if (sel.mode === 'a') range = [Math.min(bar, sel.anchor), sel.anchor];
      if (sel.mode === 'b') range = [sel.anchor, Math.max(bar, sel.anchor)];
      sel.moved ||= sel.mode === 'select' ? bar !== sel.anchor : String(range) !== String(sel.prev);
      if (String(range) !== String(this.loopBars)) this.setLoopBars(range, false);
    };
    let last = 0;
    const tick = (now) => {   // auto-scroll while the pointer is near the top or bottom edge, so a drag can reach any bar
      raf = 0;
      if (!sel) return;
      // only toward the edge the pointer moved to: a drag that starts near the top edge and goes down does not scroll up
      let v = sel.armed ? Math.round(this._edgeSpeed(sel.y) * Math.min(0.05, (now - (last || now)) / 1000)) : 0;
      if ((v < 0 && sel.y >= sel.y0) || (v > 0 && sel.y <= sel.y0)) v = 0;
      last = now;
      if (v) {
        const s = this._scroller();
        if (s) s.scrollTop += v; else window.scrollBy(0, v);
        update();
      }
      raf = requestAnimationFrame(tick);
    };
    const begin = (s) => { sel = s; s.x0 = s.x; s.y0 = s.y; last = 0; this.dragging = true; c.classList.add('dx-dragging'); if (!raf) raf = requestAnimationFrame(tick); };
    // auto-scroll arms once the pointer has moved: a press that starts near an edge does not scroll by itself
    const move = (x, y) => { if (!sel) return; sel.armed ||= Math.hypot(x - sel.x0, y - sel.y0) > 8; sel.x = x; sel.y = y; update(); };
    const finish = (commit) => {
      if (!sel) return;
      cancelAnimationFrame(raf); raf = 0;
      this.dragging = false; c.classList.remove('dx-dragging');
      if (commit && (sel.moved || sel.touch || sel.mode !== 'select')) {
        if (sel.mode === 'select') this._selAnchor = sel.anchor;
        this._selEnd = performance.now();
        if (sel.moved || sel.mode === 'select') this.setLoopBars(this.loopBars, true);
      } else if (!sel.moved && !sel.touch) this.setLoopBars(sel.prev, false);   // plain click: keep the old range, click seeks
      sel = null;
    };
    const handleAt = (target) => target.closest?.('.dx-handle')?.dataset.edge || null;
    const handleSel = (edge, x, y, touch) => ({ mode: edge, anchor: edge === 'a' ? this.loopBars[1] : this.loopBars[0], moved: false, touch, prev: this.loopBars, x, y });
    // mouse / pen: press on a bar number or a loop-edge handle and drag
    c.addEventListener('pointerdown', e => {
      if (e.pointerType === 'touch' || e.button !== 0 || e.shiftKey) return;
      const edge = this.loopBars && handleAt(e.target);
      const bar = edge ? null : this._inHeader(e);
      if (!edge && bar == null) return;
      e.preventDefault();   // no text selection or native drag
      begin(edge ? handleSel(edge, e.clientX, e.clientY, false) : { mode: 'select', anchor: bar, moved: false, prev: this.loopBars, x: e.clientX, y: e.clientY });
      const mv = ev => { if (ev.buttons & 1) move(ev.clientX, ev.clientY); };
      const up = () => { window.removeEventListener('pointermove', mv); window.removeEventListener('pointerup', up); finish(true); };
      window.addEventListener('pointermove', mv); window.addEventListener('pointerup', up);
    });
    // touch: a handle drags at once; on a bar number a long-press starts a selection (a short tap still seeks, a
    // swipe still scrolls)
    let timer = 0, start = null;
    c.addEventListener('touchstart', e => {
      if (e.touches.length !== 1) return;
      const tch = e.touches[0], edge = this.loopBars && handleAt(e.target);
      if (edge) { begin(handleSel(edge, tch.clientX, tch.clientY, true)); return; }
      const bar = this._inHeader({ target: e.target, clientX: tch.clientX, clientY: tch.clientY });
      if (bar == null) return;
      start = { x: tch.clientX, y: tch.clientY };
      clearTimeout(timer);
      timer = setTimeout(() => {
        begin({ mode: 'select', anchor: bar, moved: false, touch: true, prev: this.loopBars, x: start.x, y: start.y });
        this.setLoopBars([bar, bar], false);
        navigator.vibrate?.(15);
      }, 450);
    }, { passive: true });
    c.addEventListener('touchmove', e => {
      const tch = e.touches[0];
      if (sel?.touch) { e.preventDefault(); move(tch.clientX, tch.clientY); return; }
      if (start && Math.hypot(tch.clientX - start.x, tch.clientY - start.y) > 10) { clearTimeout(timer); start = null; }
    }, { passive: false });
    const end = () => { clearTimeout(timer); start = null; if (sel?.touch) finish(true); };
    c.addEventListener('touchend', end); c.addEventListener('touchcancel', end);
    c.addEventListener('contextmenu', e => { if (sel?.touch) e.preventDefault(); });   // long-press menu
  }
  // set the range ([a, b] bar numbers, any order) or clear it (null); notify = tell onLoopSelect (end of a gesture)
  setLoopBars(bars, notify = true) {
    this.loopBars = bars ? [Math.min(bars[0], bars[1]), Math.max(bars[0], bars[1])] : null;
    this._drawLoop();
    if (notify) this.onLoopSelect?.(this.loopRange());
  }
  // bar containing time t (the first bar before the grid, the last one after it)
  barAtTime(t) {
    const C = this.cells;
    if (!C.length) return null;
    return C[clamp(lowerBound(C, t + 1e-9, c => c.t) - 1, 0, C.length - 1)].bar;
  }
  // the selected range in seconds: {a, b, bars: [first, last]}, or null
  loopRange() {
    if (!this.loopBars || !this.cells.length) return null;
    const [lo, hi] = this.loopBars, C = this.cells;
    const i0 = C.findIndex(c => c.bar >= lo);
    if (i0 < 0) return null;
    const i1 = C.findIndex(c => c.bar > hi);
    return { a: C[i0].t, b: i1 < 0 ? this._cellEnd(C.length - 1) : C[i1].t, bars: [lo, hi] };
  }
  _drawLoop() {
    if (!this.rows) return;
    const hw = this.handleW, gh = this.head - 4;
    for (const row of this.rows) {
      row.loopG.replaceChildren(); row.handleG.replaceChildren();
      if (!this.loopBars) continue;
      const [lo, hi] = this.loopBars;
      const bs = row.bars.filter(b => b.bar >= lo && b.bar <= hi);
      if (!bs.length) continue;
      const x = bs[0].x0, w = bs[bs.length - 1].x1 - x;
      el(row.loopG, 'rect', { x, y: 0, width: w, height: this.head - 2, class: 'dx-loophead' });
      el(row.loopG, 'rect', { x, y: this.head, width: w, height: this.gridH, class: 'dx-loopbody' });
      // handles on the range's first and last bar line: a grip in the bar-number strip over a wider hit area
      for (const [edge, ex] of [['a', bs[0].bar === lo ? x : null], ['b', bs[bs.length - 1].bar === hi ? x + w : null]]) {
        if (ex === null) continue;
        const g = el(row.handleG, 'g', { class: `dx-handle dx-handle-${edge}`, 'data-edge': edge });
        el(g, 'title', {}, edge === 'a' ? 'Drag to move the loop start' : 'Drag to move the loop end');
        el(g, 'rect', { x: clamp(ex - hw / 2, 0, this.W - hw), y: 0, width: hw, height: this.head, class: 'dx-handle-hit' });
        el(g, 'line', { x1: ex, x2: ex, y1: this.head, y2: this.head + this.gridH, class: 'dx-handle-line' });
        el(g, 'rect', { x: clamp(ex - 3, 0, this.W - 6), y: 1, width: 6, height: gh, rx: 3, class: 'dx-handle-grip' });
      }
    }
  }
  clearLoop() { if (this.loopBars) this.setLoopBars(null, true); }
  _cellEnd(i) { return i + 1 < this.cells.length ? this.cells[i + 1].t : this.cells[i].t + (i > 0 ? this.cells[i].t - this.cells[i - 1].t : 0.125); }
  // seconds at pixel x within a row (piecewise linear across that row's cells)
  _tOf(row, x) {
    const { idx } = row;
    let lo = 0, hi = idx.length - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (this.cellX[idx[m]] <= x) lo = m; else hi = m - 1; }
    const i = idx[lo], f = clamp((x - this.cellX[i]) / this.cellW[i], 0, 1);
    return this.cells[i].t + f * (this._cellEnd(i) - this.cells[i].t);
  }
  _drawWaves() {
    if (!this.waveform || !this.rows) return;
    const yMid = this.head + this.gridH + 3 + this.waveH / 2;
    for (const row of this.rows) row.wave.setAttribute('d', this.waveform.pathD(Math.round(row.x0), Math.round(row.x1), x => this._tOf(row, x), yMid, this.waveH / 2 - 1));
  }
  _drawRowHits(r) {
    const row = this.rows[r];
    row.hitsG.replaceChildren();
    for (const ci of row.idx) {
      const m = this.cellMap.get(ci);
      if (!m) continue;
      for (const lane in m) {
        const l = this.lanes.indexOf(lane);
        if (l < 0) continue;
        const h = m[lane], w = this.cellW[ci];
        el(row.hitsG, 'rect', { x: (this.cellX[ci] + w * 0.15).toFixed(1), y: this.head + l * this.laneH + 3, width: (w * 0.7).toFixed(1),
                                height: this.laneH - 6, rx: 2, class: `dx-hit dx-${lane}${h.src === 'user' ? ' dx-user' : ''}`,
                                'fill-opacity': (0.55 + 0.45 * clamp((h.vel ?? 100) / 127, 0, 1)).toFixed(2), 'data-cell': ci, 'data-lane': lane });
      }
    }
  }
  _drawAllHits() { if (this.rows) for (let r = 0; r < this.rows.length; r++) this._drawRowHits(r); }

  _click(e) {
    const svg = e.target.closest('svg.dx-row');
    if (!svg) return;
    const r = Number(svg.dataset.row), row = this.rows[r];
    const box = svg.getBoundingClientRect();
    const x = e.clientX - box.left, y = e.clientY - box.top;
    if (y < this.head && (x < row.x0 || x >= row.x1)) { this.setLoopBars(null, true); return; }   // empty header area
    if (x < row.x0 || x >= row.x1) return;
    const t = this._tOf(row, x);
    if (y < this.head && e.shiftKey) {   // extend the loop range to this bar
      const bar = this._barAt(row, x), from = this.loopBars ? this._selAnchor : (this._cur >= 0 ? this.cells[this._cur].bar : bar);
      this._selAnchor = from;
      this.setLoopBars([from, bar], true);
      return;
    }
    if (y < this.head || y > this.head + this.gridH || e.shiftKey) { this.onSeek?.(t); return; }   // header / waveform: seek
    // cell under the pointer
    let ci = row.idx[0];
    for (const i of row.idx) if (this.cellX[i] <= x) ci = i;
    const lane = this.lanes[Math.floor((y - this.head) / this.laneH)];
    this.toggle(ci, lane);
  }
  // add or remove the hit of `lane` in cell `ci`
  toggle(ci, lane) {
    const m = this.cellMap.get(ci);
    let change;
    if (m && m[lane]) {
      const h = m[lane];
      this.hits.splice(this.hits.indexOf(h), 1);
      delete m[lane];
      change = { op: 'remove', hit: h };
    } else {
      const h = { t: this.cells[ci].t, lane, vel: 100, src: 'user' };
      this.hits.push(h);
      if (!m) this.cellMap.set(ci, {});
      this.cellMap.get(ci)[lane] = h;
      change = { op: 'add', hit: h };
    }
    this._drawRowHits(this.cellRow[ci]);
    this.onEdit?.(this.hits, change);
    return change;
  }
  // called every frame with the clock position (seconds); returns the highlighted cell index
  update(pos) {
    if (!this.rows || !this.rows.length) return -1;
    const T = this.cells;
    let i = lowerBound(T, pos + 1e-9, c => c.t) - 1;
    if (i >= 0 && pos >= this._cellEnd(i)) i = -1;      // past the end of the grid
    if (i !== this._cur) {
      const old = this._cur >= 0 ? this.rows[this.cellRow[this._cur]] : null;
      if (old) { old.hl.setAttribute('x', -100); old.ph.setAttribute('x1', -10); old.ph.setAttribute('x2', -10); }
      if (i >= 0) {
        const row = this.rows[this.cellRow[i]];
        row.hl.setAttribute('x', this.cellX[i]); row.hl.setAttribute('width', this.cellW[i]);
        if (this.cellRow[i] !== this._curRow && this.follow && !this.dragging) this._scrollTo(row.svg);   // a loop drag owns the scroll
        this._curRow = this.cellRow[i];
      }
      this._cur = i;
      this.container.dataset.cell = i;
    }
    if (i >= 0) {   // smooth playhead inside the cell
      const row = this.rows[this.cellRow[i]];
      const f = clamp((pos - T[i].t) / (this._cellEnd(i) - T[i].t), 0, 1);
      const x = (this.cellX[i] + f * this.cellW[i]).toFixed(1);
      row.ph.setAttribute('x1', x); row.ph.setAttribute('x2', x);
    }
    return i;
  }
  _scrollTo(svg) {
    const c = this.container;
    if (c.scrollHeight > c.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(c).overflowY)) {
      // SVG elements have no offsetTop; measure against the scroll container instead
      const top = svg.getBoundingClientRect().top - c.getBoundingClientRect().top + c.scrollTop;
      if (top < c.scrollTop || top + svg.clientHeight > c.scrollTop + c.clientHeight) c.scrollTop = Math.max(0, top - 8);
      return;
    }
    const [insetTop, insetBottom] = this.scrollInsets?.() || [0, 0], r = svg.getBoundingClientRect();
    if (r.top < insetTop || r.bottom > innerHeight - insetBottom) window.scrollBy({ top: r.top - insetTop - 12, behavior: 'smooth' });
  }
}

// ---------------------------------------------------------------- createPlayer
const TRACKS = [
  { id: 'drums', label: 'Real drums', db: 0, muted: false },
  { id: 'no_drums', label: 'Backing', sub: 'song minus drums', db: -18, muted: false },
  { id: 'mix', label: 'Original', db: 0, muted: true, lazy: true },
  { id: 'synth', label: 'Transcription', db: -6, muted: false },
];
const ICON_PLAY = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M6 3.8v12.4a.8.8 0 0 0 1.2.7l10-6.2a.8.8 0 0 0 0-1.4l-10-6.2A.8.8 0 0 0 6 3.8z"/></svg>';
const ICON_PAUSE = '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="4.5" y="3.5" width="4" height="13" rx="1"/><rect x="11.5" y="3.5" width="4" height="13" rx="1"/></svg>';
// filled part of a range track (CSS reads --p)
const paint = r => r.style.setProperty('--p', `${100 * (r.value - r.min) / ((r.max - r.min) || 1)}%`);
const fmt = s => `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, '0')}`;
const LOOP_PRESETS = [1, 2, 4, 8], LOOP_HINT_KEY = 'drumextract.loopHintSeen';
const SPEED_MIN = 0.25, SPEED_MAX = 4, SPEED_SNAPS = [0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4], SPEED_SNAP_U = 0.012;
const PITCH_MODE_KEY = 'drumextract.pitchMode';
function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const k in attrs) { if (k.startsWith('on')) e.addEventListener(k.slice(2), attrs[k]); else e.setAttribute(k, attrs[k]); }
  e.append(...kids);
  return e;
}

// root: element to build into. opts: {stems: {drums, no_drums, mix}, hits, cells, saveUrl, onSave, peaks, tracks}
export async function createPlayer(root, opts) {
  const engine = new AudioEngine(opts.engine || {});
  const stemSrc = id => (typeof opts.stems[id] === 'string' ? { id, url: opts.stems[id] } : { id, buffer: opts.stems[id] });
  const tracks = opts.tracks || TRACKS;
  let hits = opts.hits.slice();
  const status = h('span', { class: 'dx-status' });
  // master volume, remembered in localStorage. On the compact (phone) layout the slider is a popover over the icon.
  const savedDb = (() => { try { const v = localStorage.getItem(MASTER_DB_KEY); return v === null ? null : Number(v); } catch (e) { return null; } })();
  if (Number.isFinite(savedDb)) engine.setMasterVolume(savedDb);
  const masterVol = h('input', { type: 'range', class: 'dx-master', min: -40, max: 6, step: 1, value: engine.volumeDb, 'aria-label': 'Master volume' });
  const volBtn = h('button', { type: 'button', class: 'dx-volbtn', title: 'Volume', 'aria-label': 'Volume' });
  const volPop = h('span', { class: 'dx-volpop' }, masterVol);
  const volBox = h('span', { class: 'dx-volbox' }, volBtn, volPop);
  let volMuted = false;
  const volIcon = () => {
    const off = volMuted || engine.volumeDb <= -40, waves = off ? '<path d="M14 7.5l4 5m0-5l-4 5"/>' : engine.volumeDb > -12 ? '<path d="M13.5 7.5a3.5 3.5 0 0 1 0 5M15.5 5a7 7 0 0 1 0 10"/>' : '<path d="M13.5 7.5a3.5 3.5 0 0 1 0 5"/>';
    volBtn.innerHTML = `<svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 7.5h3l4-3.5v12l-4-3.5h-3z" fill="currentColor"/>${waves}</svg>`;
    volBtn.title = `Volume ${volMuted ? 'muted' : `${engine.volumeDb} dB`}`;
  };
  const applyVol = () => { engine.setMasterVolume(volMuted ? -60 : Number(masterVol.value)); if (!volMuted) engine.volumeDb = Number(masterVol.value); volIcon(); };
  masterVol.addEventListener('input', () => {
    volMuted = false; applyVol();
    try { localStorage.setItem(MASTER_DB_KEY, masterVol.value); } catch (e) { /* private mode */ }
  });
  volBtn.addEventListener('click', e => {
    e.stopPropagation();
    if (getComputedStyle(volPop).position === 'absolute') volBox.classList.toggle('open');   // compact: show/hide the slider
    else { volMuted = !volMuted; applyVol(); }                                             // desktop: mute toggle
  });
  const closeVol = e => { if (!volBox.contains(e.target)) volBox.classList.remove('open'); };
  document.addEventListener('pointerdown', closeVol);
  volIcon();
  const posLabel = h('span', { class: 'dx-pos' }, '0:00.0');
  const playBtn = h('button', { type: 'button', class: 'dx-play', 'aria-label': 'Play', title: 'Play (Space)', onclick: () => engine.toggle() });
  playBtn.innerHTML = ICON_PLAY;
  const seekBar = h('input', { type: 'range', class: 'dx-seek', min: 0, max: 1, step: 0.01, value: 0 });
  let dragging = false;
  seekBar.addEventListener('input', () => { dragging = true; });
  seekBar.addEventListener('change', () => { dragging = false; engine.seek(Number(seekBar.value)); });
  // Speed: logarithmic slider, 0.25x..4x (1x in the middle of the travel), snapping to the common practice speeds.
  // Changes are applied once per frame while dragging; every track restarts in sync (AudioEngine.setRate).
  const speedU = r => Math.log(r / SPEED_MIN) / Math.log(SPEED_MAX / SPEED_MIN);
  const speedR = u => SPEED_MIN * Math.pow(SPEED_MAX / SPEED_MIN, u);
  const speed = h('input', { type: 'range', class: 'dx-speed', min: 0, max: 1, step: 0.001, value: speedU(1), 'aria-label': 'Playback speed' });
  const speedVal = h('span', { class: 'dx-speedval', title: 'Double-click to reset to 1×' }, '1×');
  let rateRaf = 0, wantRate = 1;
  const setSpeed = (r) => {
    wantRate = clamp(r, SPEED_MIN, SPEED_MAX);
    speed.value = speedU(wantRate); paint(speed);
    speedVal.textContent = `${+wantRate.toFixed(2)}×`;
    speed.setAttribute('aria-valuetext', speedVal.textContent);
    if (!rateRaf) rateRaf = requestAnimationFrame(() => { rateRaf = 0; engine.setRate(wantRate); });
  };
  speed.addEventListener('input', () => {
    const u = Number(speed.value), snap = SPEED_SNAPS.find(r => Math.abs(speedU(r) - u) < SPEED_SNAP_U);
    setSpeed(snap ?? speedR(u));
  });
  let lastUp = 0;   // double-click / double-tap on the label resets to 1x (dblclick alone misses double-taps on iOS)
  speedVal.addEventListener('pointerup', e => {
    if (e.timeStamp - lastUp < 400) { setSpeed(1); lastUp = 0; } else lastUp = e.timeStamp;
  });
  // pitch at speeds other than 1x: kept (time-stretched) or following the speed like tape; remembered
  const pitchBtns = [['keep', 'Keep pitch', 'Other speeds keep the original pitch'], ['tape', 'Tape', 'Pitch follows the speed, like a tape machine']]
    .map(([m, text, title]) => h('button', { type: 'button', 'data-mode': m, 'aria-pressed': 'false', title }, text));
  const pitchSeg = h('span', { class: 'dx-pitchmode', role: 'group', 'aria-label': 'Pitch at other speeds' }, ...pitchBtns);
  const setPitchMode = (m, save = true) => {
    engine.setPitchMode(m);
    for (const b of pitchBtns) b.setAttribute('aria-pressed', String(b.dataset.mode === engine.pitchMode));
    if (save) try { localStorage.setItem(PITCH_MODE_KEY, engine.pitchMode); } catch (e) { /* private mode */ }
  };
  pitchBtns.forEach(b => b.addEventListener('click', () => setPitchMode(b.dataset.mode)));
  setPitchMode((() => { try { return localStorage.getItem(PITCH_MODE_KEY); } catch (e) { return null; } })() || 'keep', false);
  engine.on((type, err) => { if (type === 'stretcherror') pitchBtns[0].title = `Unavailable in this browser (${err}): speed changes pitch`; });
  const follow = h('button', { type: 'button', class: 'dx-follow', 'aria-pressed': 'true', title: 'Scroll the score with the music' }, 'Auto-scroll');
  const loopBtn = h('button', { type: 'button', class: 'dx-loop', 'aria-pressed': 'false',
    title: 'Loop the song, or a few bars: pick 1, 2, 4 or 8 bars, drag across the bar numbers, then drag the edges to change the range. L toggles, [ and ] move the range, Esc clears it.' }, 'Loop');
  // loop length presets: on a wide screen inline next to Loop, on a phone in a popover opened by Loop
  const presetBtns = LOOP_PRESETS.map(n => h('button', { type: 'button', class: 'dx-preset', 'data-bars': n, 'aria-pressed': 'false',
    title: `Loop ${n} bar${n > 1 ? 's' : ''} from the playhead`, 'aria-label': `Loop ${n} bar${n > 1 ? 's' : ''}` }, String(n)));
  const popAll = h('button', { type: 'button', class: 'dx-popitem dx-loopall' }, 'Whole song');
  const popOff = h('button', { type: 'button', class: 'dx-popitem dx-loopoff' }, 'Off');
  const presets = h('span', { class: 'dx-presets', role: 'group', 'aria-label': 'Loop length in bars' },
    h('span', { class: 'dx-poptitle' }, 'Loop'), h('span', { class: 'dx-presetrow' }, ...presetBtns, h('span', { class: 'dx-presetunit' }, 'bars')), popAll, popOff);
  const llText = h('span', { class: 'dx-lltext' });
  const llPrev = h('button', { type: 'button', class: 'dx-llprev', title: 'Previous phrase ([ or ←)', 'aria-label': 'Move the loop back' }, '‹');
  const llNext = h('button', { type: 'button', class: 'dx-llnext', title: 'Next phrase (] or →)', 'aria-label': 'Move the loop forward' }, '›');
  const llClear = h('button', { type: 'button', class: 'dx-llclear', title: 'Stop looping these bars', 'aria-label': 'Stop looping' }, '×');
  const loopLabel = h('span', { class: 'dx-looplabel', 'aria-live': 'polite', hidden: '' }, llPrev, llText, llNext, llClear);
  const loopHint = h('span', { class: 'dx-loophint', role: 'status', hidden: '' });
  const loopBox = h('span', { class: 'dx-loopbox' }, loopBtn, presets, loopLabel, loopHint);
  const mixer = h('div', { class: 'dx-mixer' });
  const scoreBox = h('div', { class: 'dx-scorebox' });
  const transport = h('div', { class: 'dx-transport' }, playBtn, posLabel, seekBar,
    h('span', { class: 'dx-opts' }, h('label', { class: 'dx-speedbox' }, h('span', { class: 'dx-speedlbl' }, 'Speed'), speed, speedVal), pitchSeg, loopBox, follow, volBox, status));
  const abBox = h('div', { class: 'dx-abbox' });
  root.append(transport, h('div', { class: 'dx-listen' }, abBox, mixer), ...(opts.beforeScore ? [opts.beforeScore] : []), scoreBox);

  // save: debounced POST of the full hit list (the server owns exports)
  let saveTimer = null;
  const save = () => {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      try {
        if (opts.onSave) await opts.onSave(hits);
        else if (opts.saveUrl) {
          const r = await fetch(opts.saveUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hits }) });
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
        }
        status.textContent = 'saved';
      } catch (e) { status.textContent = `save failed: ${e.message}`; }
    }, 400);
  };
  const score = new Score(scoreBox, {
    onSeek: t => engine.seek(t),
    onEdit: (hs) => { hits = hs; synth.setHits(hits); status.textContent = 'editing...'; save(); },
  });
  follow.addEventListener('click', () => { score.follow = !score.follow; follow.setAttribute('aria-pressed', String(score.follow)); });
  // follow-scroll keeps the current row clear of a sticky (top) or fixed (bottom) transport bar
  score.scrollInsets = () => {
    const cs = getComputedStyle(transport), r = transport.getBoundingClientRect();
    if (cs.position === 'fixed') return [0, r.height];
    return cs.position === 'sticky' ? [r.height + (parseFloat(cs.top) || 0), 0] : [0, 0];
  };

  // loop: the whole song, or the bar range selected in the score (selecting one turns looping on)
  let loopOn = false, loopRange = null, hintTimer = 0, hintShown = false;
  const bl = b => score.barLabel(b) || 'pickup';
  const showHint = text => {
    loopHint.textContent = text; loopHint.hidden = false;
    clearTimeout(hintTimer); hintTimer = setTimeout(() => { loopHint.hidden = true; }, 6000);
  };
  // first time looping turns on: one tip, the edge one once a range is shaded
  const maybeHint = () => {
    let seen = false;
    try { seen = localStorage.getItem(LOOP_HINT_KEY) === '1'; } catch (e) { /* private mode */ }
    if (seen) return;
    if (loopRange) { showHint('Tip: drag the edges to change the loop'); try { localStorage.setItem(LOOP_HINT_KEY, '1'); } catch (e) { /* private mode */ } }
    else if (!hintShown) showHint('Tip: pick 1, 2, 4 or 8 bars, or drag across the bar numbers');
    hintShown = true;
  };
  const applyLoop = () => {
    engine.setLoop(loopOn ? (loopRange || { a: 0, b: engine.duration }) : null);
    loopBtn.setAttribute('aria-pressed', String(loopOn));
    const r = loopRange?.bars;
    loopBtn.textContent = loopOn && !r ? 'Loop all' : 'Loop';
    const n = r && loopOn ? score.barNums.indexOf(r[1]) - score.barNums.indexOf(r[0]) + 1 : 0;
    for (const b of presetBtns) b.setAttribute('aria-pressed', String(Number(b.dataset.bars) === n));
    popAll.setAttribute('aria-pressed', String(loopOn && !r)); popOff.setAttribute('aria-pressed', String(!loopOn));
    loopLabel.hidden = !(loopOn && r);
    if (loopOn && r) {
      const bars = r[1] > r[0] ? `${bl(r[0])}–${bl(r[1])}` : bl(r[0]), unit = r[1] > r[0] ? 'bars' : 'bar';
      llText.replaceChildren(h('span', { class: 'dx-lllong' }, `Looping ${unit} ${bars}`), h('span', { class: 'dx-llshort' }, `${unit[0].toUpperCase()}${unit.slice(1)} ${bars}`));
    }
    root.dataset.loop = loopOn ? 'on' : 'off';
  };
  const setLoopOn = on => { loopOn = on; applyLoop(); if (on) maybeHint(); };
  const compactLoop = () => getComputedStyle(presets).position === 'absolute';   // phone: presets live in a popover
  loopBtn.addEventListener('click', e => {
    if (compactLoop()) { e.stopPropagation(); loopBox.classList.toggle('open'); }
    else setLoopOn(!loopOn);
  });
  const closeLoopPop = e => { if (!loopBox.contains(e.target)) loopBox.classList.remove('open'); };
  document.addEventListener('pointerdown', closeLoopPop);
  // n bars from the bar under the playhead (from the current range's start while the playhead is inside it)
  const loopPreset = n => {
    const B = score.barNums || [];
    if (!B.length) return;
    const pos = engine.position, inRange = loopOn && loopRange && pos >= loopRange.a && pos < loopRange.b;
    let i = Math.max(0, B.indexOf(inRange ? loopRange.bars[0] : score.barAtTime(pos)));
    if (B[i] < score.bar1 && i + 1 < B.length) i++;   // not from the pickup
    i = Math.min(i, B.length - n < 0 ? 0 : B.length - n);
    score.setLoopBars([B[i], B[Math.min(B.length - 1, i + n - 1)]], true);
    if (!engine.playing) engine.play();
  };
  // shift the range by its own length (next / previous phrase), stopping at the song's ends
  const moveLoop = dir => {
    const B = score.barNums || [], r = score.loopBars;
    if (!r || !B.length) return;
    const i0 = B.indexOf(r[0]), n = B.indexOf(r[1]) - i0 + 1, i = clamp(i0 + dir * n, 0, Math.max(0, B.length - n));
    if (i !== i0) score.setLoopBars([B[i], B[i + n - 1]], true);
  };
  for (const b of presetBtns) b.addEventListener('click', () => { loopPreset(Number(b.dataset.bars)); loopBox.classList.remove('open'); });
  popAll.addEventListener('click', () => { loopRange = null; score.setLoopBars(null, false); setLoopOn(true); loopBox.classList.remove('open'); });
  popOff.addEventListener('click', () => { setLoopOn(false); loopBox.classList.remove('open'); });
  llPrev.addEventListener('click', () => moveLoop(-1));
  llNext.addEventListener('click', () => moveLoop(1));
  llClear.addEventListener('click', () => { loopRange = null; score.setLoopBars(null, false); setLoopOn(false); });
  score.onLoopSelect = r => {
    loopRange = r;
    if (r) {
      const pos = engine.position;
      if (pos < r.a || pos >= r.b) engine.seek(r.a);
      setLoopOn(true);
    } else applyLoop();
  };
  applyLoop();

  // load: eager stems first, lazy ones (original mix) only when compared
  const synthDef = tracks.find(t => t.id === 'synth');
  for (const t of tracks) if (t.id !== 'synth') engine.addBus(t.id, t.db, t.muted);
  const synth = new Synth(engine, { db: synthDef?.db ?? -6, muted: synthDef?.muted ?? false });

  // A/B crossfade between drum stem and transcription: an extra GainNode after each track's own
  // volume/mute gain, so sources keep running (no gap, no restart) and sync is untouched.
  // Everything except the original mix then goes through one `stems` bus, so "Compare with original"
  // can swap the processed tracks for the original without touching their levels.
  const stemsBus = new GainNode(engine.ctx, { gain: 1 });
  stemsBus.connect(engine.master);
  const xf = {};
  for (const id of ['drums', 'synth']) {
    const t = engine.tracks.get(id);
    xf[id] = new GainNode(engine.ctx, { gain: id === 'drums' ? 1 : 0 });
    t.gain.disconnect(); t.gain.connect(xf[id]); xf[id].connect(stemsBus);
  }
  for (const t of engine.tracks.values()) if (t.id !== 'drums' && t.id !== 'synth' && t.id !== 'mix') { t.gain.disconnect(); t.gain.connect(stemsBus); }
  let xfPos = 0;   // 0 = drum stem only, 1 = transcription only
  const xfSlider = h('input', { type: 'range', min: 0, max: 1, step: 0.01, value: 0, class: 'dx-xfade', 'aria-label': 'Blend between the real drums and the transcription' });
  const segA = h('button', { type: 'button', class: 'dx-seg-a', 'aria-pressed': 'true' }, 'Real drums');
  const segB = h('button', { type: 'button', class: 'dx-seg-b', 'aria-pressed': 'false' }, 'Transcription');
  const hearing = h('span', { class: 'dx-hearing', 'aria-live': 'polite' });
  let drumsDb = 0;  // overall Drums volume, scales stem and transcription together
  const drumsVol = h('input', { type: 'range', min: -40, max: 6, step: 1, value: 0, class: 'dx-vol dx-vol-drumsgroup', 'aria-label': 'Drums volume' });
  const drumsVal = h('span', { class: 'dx-db' }, '0 dB');
  const setXfade = (x, ramp = 0.005) => {
    xfPos = clamp(Number(x), 0, 1);
    const now = engine.ctx.currentTime, a = Math.cos(xfPos * Math.PI / 2), b = Math.sin(xfPos * Math.PI / 2), v = dbToGain(drumsDb);
    for (const [id, g] of [['drums', a * v], ['synth', b * v]]) {   // equal power; 5 ms ramp avoids clicks
      const p = xf[id].gain; p.cancelScheduledValues(now); p.setValueAtTime(p.value, now); p.linearRampToValueAtTime(g < 1e-4 ? 0 : g, now + ramp);
    }
    xfSlider.value = xfPos; paint(xfSlider);
    const side = xfPos <= 0.02 ? 'A' : xfPos >= 0.98 ? 'B' : 'mix';
    hearing.textContent = side === 'A' ? 'Hearing the real drums' : side === 'B' ? 'Hearing the transcription'
      : `${Math.round(100 * a * a)}% real · ${Math.round(100 * b * b)}% transcription`;
    hearing.dataset.side = side;
    segA.setAttribute('aria-pressed', String(side === 'A')); segB.setAttribute('aria-pressed', String(side === 'B'));
    root.dataset.ab = side;
  };
  const flipAB = () => setXfade(xfPos < 0.5 ? 1 : 0);
  xfSlider.addEventListener('input', () => setXfade(xfSlider.value, 0.02));
  segA.addEventListener('click', () => setXfade(0));
  segB.addEventListener('click', () => setXfade(1));
  drumsVol.addEventListener('input', () => { drumsDb = Number(drumsVol.value); drumsVal.textContent = `${drumsDb} dB`; setXfade(xfPos, 0.02); });
  abBox.append(
    h('div', { class: 'dx-abtop' }, h('div', { class: 'dx-seg', role: 'group', 'aria-label': 'What you hear' }, segA, segB),
      h('span', { class: 'dx-abhint' }, h('kbd', {}, 'T'), ' swaps')),
    h('div', { class: 'dx-blend' }, h('span', { class: 'dx-blendlbl' }, 'Blend'), xfSlider), hearing);

  // mixer: drums (stem and transcription together), backing track, and the original for comparison
  const row = (name, sub, ...kids) => h('div', { class: 'dx-mrow' }, h('span', { class: 'dx-name' }, name, ...(sub ? [h('small', {}, sub)] : [])), ...kids);
  mixer.append(row('Drums', '', h('span', { class: 'dx-mute-sp' }), drumsVol, drumsVal));
  for (const t of tracks) {
    if (t.id === 'drums' || t.id === 'synth' || t.id === 'mix') continue;
    const vol = h('input', { type: 'range', min: -40, max: 6, step: 1, value: t.db, class: `dx-vol dx-vol-${t.id}`, 'aria-label': `${t.label} volume` });
    const mute = h('button', { type: 'button', class: `dx-mute dx-mute-${t.id}`, 'aria-pressed': String(!!t.muted), title: 'Mute', 'aria-label': `Mute ${t.label}` }, 'M');
    const val = h('span', { class: 'dx-db' }, `${t.db} dB`);
    const r = row(t.label, t.sub || '', mute, vol, val);
    vol.addEventListener('input', () => { engine.setVolume(t.id, Number(vol.value)); val.textContent = `${vol.value} dB`; });
    mute.addEventListener('click', () => {
      const m = mute.getAttribute('aria-pressed') !== 'true';
      mute.setAttribute('aria-pressed', String(m)); r.classList.toggle('muted', m); engine.setMute(t.id, m);
    });
    r.classList.toggle('muted', !!t.muted);
    mixer.append(r);
  }
  const mixDef = tracks.find(t => t.id === 'mix');
  let comparing = false;
  const compare = h('button', { type: 'button', class: 'dx-compare dx-mute-mix', role: 'switch', 'aria-checked': 'false',
    title: 'Hear the untouched original recording instead of the separated tracks' }, h('span', { class: 'dx-switch' }), 'Compare with original');
  const setCompare = on => {
    comparing = on;
    compare.setAttribute('aria-checked', String(on)); root.dataset.compare = on ? 'on' : 'off';
    engine.setMute('mix', !on);
    const now = engine.ctx.currentTime, g = stemsBus.gain;
    g.cancelScheduledValues(now); g.setValueAtTime(g.value, now); g.linearRampToValueAtTime(on ? 0 : 1, now + 0.01);
    if (on && mixDef?.lazy && opts.stems.mix) engine.load([stemSrc('mix')]);   // fetch on first use
  };
  if (mixDef && opts.stems.mix) { compare.addEventListener('click', () => setCompare(!comparing)); mixer.append(h('div', { class: 'dx-mrow dx-comparerow' }, compare)); }
  setXfade(0);
  const eager = tracks.filter(t => t.id !== 'synth' && opts.stems[t.id] && !(t.lazy && t.muted));
  status.textContent = 'loading audio...';
  const t0 = performance.now();
  await engine.load(eager.map(t => stemSrc(t.id)),
                    (id, got, total) => { status.textContent = `loading ${id} ${(got / 1e6).toFixed(1)}${total ? '/' + (total / 1e6).toFixed(1) : ''} MB`; });
  const loadMs = performance.now() - t0;
  status.textContent = '';
  seekBar.max = engine.duration;
  synth.setHits(hits);
  score.setGrid(opts.cells);
  score.setHits(hits);
  const drums = engine.tracks.get('drums');
  const waveform = opts.peaks ? Waveform.fromJSON(opts.peaks) : (drums?.buffer ? Waveform.fromAudioBuffer(drums.buffer) : null);
  if (waveform) score.setWaveform(waveform);

  engine.on(type => {
    if (type !== 'play' && type !== 'pause' && type !== 'ended') return;
    playBtn.innerHTML = engine.playing ? ICON_PAUSE : ICON_PLAY;
    const l = engine.playing ? 'Pause' : 'Play';
    playBtn.setAttribute('aria-label', l); playBtn.title = `${l} (Space)`;
    root.dataset.playing = engine.playing ? '1' : '';
  });
  root.addEventListener('input', e => { if (e.target.type === 'range') paint(e.target); });
  root.querySelectorAll('input[type=range]').forEach(paint);
  let raf = 0;
  const frame = () => {
    engine.checkEnded();
    const pos = engine.audiblePosition();
    score.update(pos);
    posLabel.textContent = `${fmt(pos)} / ${fmt(engine.duration)}`;
    if (!dragging) { seekBar.value = pos; paint(seekBar); }
    raf = requestAnimationFrame(frame);
  };
  raf = requestAnimationFrame(frame);
  const onKey = e => {
    const typing = /INPUT|SELECT|TEXTAREA|BUTTON/.test(document.activeElement?.tagName) && !(document.activeElement?.type === 'range' || document.activeElement?.type === 'checkbox');
    if (e.code === 'Space' && !/INPUT|SELECT|TEXTAREA|BUTTON/.test(document.activeElement?.tagName)) { e.preventDefault(); engine.toggle(); }
    else if (e.code === 'KeyT' && !e.ctrlKey && !e.metaKey && !e.altKey && !typing) { e.preventDefault(); flipAB(); }
    else if (e.code === 'KeyL' && !e.ctrlKey && !e.metaKey && !e.altKey && !typing) { e.preventDefault(); setLoopOn(!loopOn); }
    else if (e.code === 'Escape' && score.loopBars) { score.clearLoop(); }
    else if ((e.key === '[' || e.key === ']') && !e.ctrlKey && !e.metaKey && !/SELECT|TEXTAREA/.test(document.activeElement?.tagName) && !(document.activeElement?.tagName === 'INPUT' && !/range|checkbox/.test(document.activeElement.type)) && score.loopBars) { e.preventDefault(); moveLoop(e.key === ']' ? 1 : -1); }
    else if ((e.code === 'ArrowLeft' || e.code === 'ArrowRight') && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey && score.loopBars && loopOn
             && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName)) { e.preventDefault(); moveLoop(e.code === 'ArrowRight' ? 1 : -1); }
  };
  document.addEventListener('keydown', onKey);

  return {
    engine, synth, score, waveform, loadMs, get masterDb() { return engine.volumeDb; }, setXfade, flipAB, setCompare, setSpeed, get speed() { return wantRate; }, setPitchMode, get xfade() { return xfPos; }, xfGain: xf, get drumsDb() { return drumsDb; },
    get hits() { return hits; },
    setGrid(cells) { score.setGrid(cells); score.setHits(hits); if (loopRange) { loopRange = score.loopRange(); applyLoop(); } },   // settings change: audio untouched
    setLoop(on) { setLoopOn(on); }, setLoopBars(bars) { score.setLoopBars(bars, true); }, loopPreset, moveLoop, get loop() { return engine.loop; },
    setHits(hs) { hits = hs.slice(); score.setHits(hits); synth.setHits(hits); },
    destroy() { cancelAnimationFrame(raf); cancelAnimationFrame(rateRaf); document.removeEventListener('keydown', onKey); document.removeEventListener('pointerdown', closeVol); document.removeEventListener('pointerdown', closeLoopPop); clearTimeout(hintTimer); score.destroy(); synth.destroy(); engine.pause(); engine.ctx.close(); root.replaceChildren(); },
  };
}
