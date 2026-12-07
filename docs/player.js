// DrumExtract browser player. Plain ES module, no dependencies, no build step.
//
// Modules (each usable on its own):
//   AudioEngine  one AudioContext clock; one AudioBuffer per stem; play/pause/seek/rate/loop; per-track dB + mute
//   Synth        lookahead scheduler that plays the hit list through short synthesized drum voices
//   Waveform     min/max peaks (from a decoded AudioBuffer, or from server JSON of the same shape)
//   Score        editable lane grid (rows = BD/SD/HH/TT/CY, columns = grid cells) with highlight + waveform
//   Notation     the same transcription as drum notation on a staff (notation.js; borrows the Score's loop methods)
//   createPlayer glue: controls, mixer, rAF loop, save-on-edit
//
// Data in:  { stems: {drums, no_drums, mix} urls or AudioBuffers, hits: [{t, lane, vel}], cells: [{t, bar, beat, sub}] }
// The clock: position(ctxTime) = anchor.pos + (ctxTime - anchor.ctx) * rate. Every consumer (sources,
// synth, highlight) derives from that one mapping, so nothing can drift; seek, rate changes and loop wraps
// just add an anchor (a restart of every source at one context time).

import { Notation } from './notation.js?v=4533feb8bc';

export const LANES = ['CY', 'HH', 'TT', 'SD', 'BD'];   // display order, top to bottom
export const LANE_NAMES = { CY: 'Cymbal', HH: 'Hi-hat', TT: 'Toms', SD: 'Snare', BD: 'Kick' };
export const LANE_SHORT = { CY: 'Cym', HH: 'Hat', TT: 'Tom', SD: 'Snr', BD: 'Kick' };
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
    this.seamFade = 0.005;       // s; cross-fade at every seam (see _startSrc)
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
  // Seams (loop wraps, queued switches, seeks and speed changes while playing) cross-fade over seamFade s, all of it
  // before the seam: the new source starts that much early (from the audio just before `pos`) and is at full gain at
  // `when`; the old one fades out and stops at `when`. A downbeat at the seam keeps its attack.
  _startSrc(t, when, pos, rate) {
    if (!t.buffer || pos >= t.buffer.duration) return;
    const src = new AudioBufferSourceNode(this.ctx, { buffer: t.buffer, playbackRate: rate });
    const pre = Math.max(0, Math.min(this.seamFade, pos / rate, when - this.ctx.currentTime - 0.001));
    const fade = new GainNode(this.ctx, { gain: pre > 0 ? 0 : 1 });
    if (pre > 0) { fade.gain.setValueAtTime(0, when - pre); fade.gain.linearRampToValueAtTime(1, when); }
    src.connect(fade).connect(t.gain);
    src.fade = fade; src.pre = pre;   // (tests read pre: the start call is pre s before `when`, from pos - pre * rate)
    src.startAt = when; src.stopAt = Infinity;
    src.onended = () => { src.disconnect(); fade.disconnect(); const i = t.srcs.indexOf(src); if (i >= 0) t.srcs.splice(i, 1); };
    src.start(when - pre, pos - pre * rate);
    t.srcs.push(src);
  }
  // end t's sources at `when` (never later than an end already scheduled), fading out over the seamFade before it;
  // ones that would start at or after it never play
  _stopTrack(t, when) {
    for (const s of t.srcs) {
      if (when >= s.stopAt) continue;
      s.stopAt = when;
      if (s.startAt >= when) { try { s.stop(0); } catch (e) { /* already stopped */ } continue; }
      const g = s.fade.gain, t0 = Math.max(this.ctx.currentTime, s.startAt, when - this.seamFade);
      if (when > t0) { g.cancelScheduledValues(t0); g.setValueAtTime(1, t0); g.linearRampToValueAtTime(0, when); }
      try { s.stop(when); } catch (e) { /* already stopped */ }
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
  // metronome click: higher on the downbeat (velocity 127)
  CK(ctx, out, t, v) { const o = osc(ctx, 'sine', t, 0.06, v > 0.95 ? 1760 : 1175); o.connect(env(ctx, out, t, v * 0.5, 0.04)); return [o]; },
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
    this.log = null;         // set to [] to record {t, lane, when} of the hits played (tests)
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
      if (v.log && this.log) { const i = this.log.indexOf(v.log); if (i >= 0) this.log.splice(i, 1); }   // never played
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
    let until = c1;
    for (const { ctx0, ctx1, anchor: a } of e.segments(c0, c1)) {
      let p0 = a.pos + (ctx0 - a.ctx) * a.rate, p1 = a.pos + (ctx1 - a.ctx) * a.rate;
      // inside a loop nothing plays past its end: when the window reaches beyond it before the engine has scheduled
      // the wrap (its timer ran late), stop there; the wrap's 'reanchor' schedules the rest on the new piece
      const L = e.loop;
      if (L && a.pos < L.b && p1 > L.b) { p1 = L.b; if (ctx1 >= c1) until = Math.max(c0, a.ctx + (L.b - a.pos) / a.rate); }
      for (let i = lowerBound(this.hits, p0, h => h.t); i < this.hits.length && this.hits[i].t < p1; i++) {
        const h = this.hits[i], voice = VOICES[h.lane];
        if (!voice) continue;
        const when = a.ctx + (h.t - a.pos) / a.rate;
        const nodes = voice(this.ctx, this.out, Math.max(when, now), clamp((h.vel ?? 100) / 127, 0.05, 1));
        const v = { start: when, end: when + 1.2, nodes };
        this._voices.push(v);
        if (this.log) { v.log = { t: h.t, lane: h.lane, when }; this.log.push(v.log); }
      }
    }
    this._until = until;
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
    minCellW ??= coarse ? 21 : 8; laneH ??= coarse ? 26 : 19; labelW ??= coarse ? 46 : 66;
    Object.assign(this, { container, barsPerRow, maxBarsPerRow, minCellW, laneH, waveH, labelW, lanes, onEdit, onSeek });
    this.headH = coarse ? 32 : 16;    // bar-number strip; on touch tall enough for the loop handles' 32 px targets
    this.handleW = coarse ? 32 : 14;  // hit width of a loop-edge handle
    this.cells = []; this.hits = []; this.waveform = null;
    this.history = [];     // edits, newest last, for undo
    this.editable = true;  // false: a click on a cell seeks instead (touch, until Edit is on)
    this.follow = true;
    this._cur = -2; this._curRow = -1;
    container.classList.add('dx-score');
    container.addEventListener('click', e => {   // the click that ends a drag / long-press selection is not a seek
      if (this._selEnd && performance.now() - this._selEnd < 400) { this._selEnd = 0; return; }
      this._selEnd = 0;
      this._click(e);
    });
    container.tabIndex = 0;
    container.setAttribute('role', 'application');
    container.setAttribute('aria-roledescription', 'drum score');
    container.setAttribute('aria-label', 'Drum score. Arrow keys move the cursor, Enter adds or removes a hit');
    this.kc = null;   // keyboard cursor {ci, l}
    // the keyboard cursor shows (and scrolls into view) when the score is reached with Tab; a tap or click that focuses
    // it must not scroll the page under the finger
    container.addEventListener('focus', () => {
      if (!kbdNav) return;
      if (!this.kc && this.cells.length) this.kc = { ci: Math.max(0, this._cur), l: this.lanes.indexOf('SD') };
      this._drawCursor();
    });
    container.addEventListener('blur', () => this._drawCursor(true));
    container.addEventListener('keydown', e => {
      if (!this.kc || e.ctrlKey || e.metaKey || e.altKey) return;
      const k = e.key, n = this.cells.length, L = this.lanes.length;
      if (k === 'ArrowLeft' || k === 'ArrowRight') this.kc.ci = clamp(this.kc.ci + (k === 'ArrowRight' ? 1 : -1) * (e.shiftKey ? 4 : 1), 0, n - 1);
      else if (k === 'ArrowUp' || k === 'ArrowDown') this.kc.l = clamp(this.kc.l + (k === 'ArrowDown' ? 1 : -1), 0, L - 1);
      else if (k === 'Enter') this.toggle(this.kc.ci, this.lanes[this.kc.l]);
      else return;
      e.preventDefault(); e.stopPropagation();
      this._drawCursor();
    });
    this.loopBars = null;   // [first, last] bar numbers of the selected loop range, or null
    this.queuedBars = null; // range that takes over at the end of the current pass (drawn as an outline)
    this._initLoopSelect();
    if (typeof ResizeObserver !== 'undefined') {
      let pending = 0;
      this._ro = new ResizeObserver(() => {
        if (pending || !this.rows?.length || !this.container.clientWidth || Math.abs(this._width() - this.W) < 2) return;   // hidden (other view): no re-render
        pending = requestAnimationFrame(() => { pending = 0; if (Math.abs(this._width() - this.W) >= 2) this.render(); });
      });
      this._ro.observe(container);
    }
  }
  // displayed bar number: the first complete bar is 1; a pickup before it has none
  barLabel(bar) { return bar < (this.bar1 ?? 0) ? '' : String(bar - (this.bar1 ?? 0) + 1); }
  // header text over a bar: 'Pickup' before bar 1, 'Bar 1' for the first full bar, the number after that
  _barHead(bar) { const l = this.barLabel(bar); return l === '' ? 'Pickup' : l === '1' ? 'Bar 1' : l; }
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
    if (!this.container.clientWidth) {   // hidden (the notation view shows): bar numbers and hit assignment only, drawn when shown
      this.W = 0; this.barNums = bars.map(cs => this.cells[cs[0]].bar); this._assign();
      this.renderMs = performance.now() - t0; this.onRendered?.(); return;
    }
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
      el(svg, 'rect', { x: this.labelW, y: 0, width: rowBars.length * barW, height: head, class: 'dx-headzone' });
      // one target per bar in the ruler (hover shows it; a click loops from that bar)
      rowBars.forEach((_, j) => el(svg, 'rect', { x: this.labelW + j * barW, y: 0, width: barW, height: head, class: 'dx-barhit' }));
      el(svg, 'rect', { x: this.labelW, y: head + gridH, width: rowBars.length * barW, height: H - head - gridH, class: 'dx-wavezone' });
      const loopG = el(svg, 'g', { class: 'dx-loopg' });
      rowBars.forEach((cellsOfBar, j) => {   // part of a cut bar outside the song: shaded
        const x0 = this.labelW + j * barW, xa = this.cellX[cellsOfBar[0]], ci = cellsOfBar[cellsOfBar.length - 1], xb = this.cellX[ci] + this.cellW[ci];
        if (xa - x0 > 1) el(svg, 'rect', { x: x0, y: head, width: xa - x0, height: gridH, class: 'dx-out' });
        if (x0 + barW - xb > 1) el(svg, 'rect', { x: xb, y: head, width: x0 + barW - xb, height: gridH, class: 'dx-out' });
      });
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
        el(svg, 'text', { x: 14, y: yc + 4, class: 'dx-lane' }, longNames ? LANE_NAMES[lane] : LANE_SHORT[lane]);
      });
      rowBars.forEach((cellsOfBar, j) => el(svg, 'text', { x: this.labelW + j * barW + 3, y: head - 5, class: 'dx-barno' }, this._barHead(this.cells[cellsOfBar[0]].bar)));
      // beat counts (2 3 4 …) over the beat lines when a beat is wide enough to carry one
      if (barW * subs / nominal >= 22) for (const ci of idx) {
        const c = this.cells[ci];
        if (c.sub === 0 && c.beat > 0) el(svg, 'text', { x: (this.cellX[ci] + 3).toFixed(1), y: head - 5, class: 'dx-beatno' }, String(c.beat + 1));
      }
      // waveform under the grid, on the same time->x mapping as the cells
      const wave = el(svg, 'path', { class: 'dx-wave' });
      const hitsG = el(svg, 'g', { class: 'dx-hits' });
      const ph = { y: head - 4, h: H - 2 - (head - 4) };   // the playhead's span in this row (drawn by this.phEl)
      const kcur = el(svg, 'rect', { x: -100, y: head, width: 0, height: this.laneH, rx: 2, class: 'dx-kcur' });   // keyboard cursor
      const handleG = el(svg, 'g', { class: 'dx-handles' });   // on top: the loop-edge handles take pointer events first
      this.container.appendChild(svg);
      const rbars = rowBars.map((cellsOfBar, j) => ({ bar: this.cells[cellsOfBar[0]].bar, x0: this.labelW + j * barW, x1: this.labelW + (j + 1) * barW }));
      this.rows.push({ svg, idx, ph, kcur, wave, hitsG, loopG, handleG, bars: rbars, x0: this.labelW, x1: xEnd, gi: b0, barW });
    }
    // playhead: one HTML element over the rows, on its own compositor layer, moved with translate3d (no layout, no repaint)
    this.phEl = document.createElement('div'); this.phEl.className = 'dx-playhead'; this.phEl.setAttribute('aria-hidden', 'true');
    this.container.appendChild(this.phEl); this._ph = null; this.phX = null;
    this.barNums = bars.map(cs => this.cells[cs[0]].bar);
    this._drawWaves();
    this._drawLoop();
    this._assign();
    this._drawAllHits();
    if (this.kc) this._drawCursor();
    this.renderMs = performance.now() - t0;
    this.onRendered?.();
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
      if (sel.mode === 'select' && !sel.moved && bar === sel.anchor) return;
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
    const move = (x, y) => { if (!sel) return; const d = Math.hypot(x - sel.x0, y - sel.y0); sel.armed ||= d > 8; sel.dragged ||= d > 4; sel.x = x; sel.y = y; update(); };
    const finish = (commit) => {
      if (!sel) return;
      cancelAnimationFrame(raf); raf = 0;
      this.dragging = false; c.classList.remove('dx-dragging');
      if (commit && (sel.moved || sel.touch || sel.mode !== 'select')) {
        if (sel.mode === 'select') this._selAnchor = sel.anchor;
        this._selEnd = performance.now();
        if (sel.moved || sel.mode === 'select') this.setLoopBars(this.loopBars, true);
      } else if (!sel.moved && !sel.touch) {   // plain click: keep the old range, the click seeks (or clears, on the band)
        if (String(sel.prev) !== String(this.loopBars)) this.setLoopBars(sel.prev, false);   // unchanged: no redraw, so the click still lands on the band
        if (sel.dragged) this._selEnd = performance.now();   // moved more than 4 px inside one bar: a drag, not a click
      }
      sel = null;
    };
    const handleAt = (target) => target.closest?.('.dx-handle')?.dataset.edge || null;
    const handleSel = (edge, x, y, touch) => ({ mode: edge, anchor: edge === 'a' ? this.loopBars[1] : this.loopBars[0], moved: false, touch, prev: this.loopBars, x, y });
    // mouse / pen: press on a bar number or a loop-edge handle and drag
    c.addEventListener('pointerdown', e => {
      if (e.pointerType === 'touch' || e.button !== 0) return;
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
      if (this.queuedBars) {
        const [qa, qb] = this.queuedBars, qs = row.bars.filter(b => b.bar >= qa && b.bar <= qb);
        if (qs.length) {
          const x = qs[0].x0, w = qs[qs.length - 1].x1 - x;
          el(row.loopG, 'rect', { x: x + 1, y: 1, width: w - 2, height: this.head + this.gridH - 2, rx: 3, class: 'dx-loopnext' });
        }
      }
      if (!this.loopBars) continue;
      const [lo, hi] = this.loopBars;
      const bs = row.bars.filter(b => b.bar >= lo && b.bar <= hi);
      if (!bs.length) continue;
      const x = bs[0].x0, w = bs[bs.length - 1].x1 - x;
      el(el(row.loopG, 'rect', { x, y: 0, width: w, height: this.head - 2, class: 'dx-loophead' }), 'title', {}, 'Click to stop looping these bars · drag the edges to resize');
      el(row.loopG, 'rect', { x, y: this.head, width: w, height: this.gridH, class: 'dx-loopbody' });
      // handles on the range's first and last bar line: a grip in the bar-number strip over a wider hit area
      for (const [edge, ex] of [['a', bs[0].bar === lo ? x : null], ['b', bs[bs.length - 1].bar === hi ? x + w : null]]) {
        if (ex === null) continue;
        const g = el(row.handleG, 'g', { class: `dx-handle dx-handle-${edge}`, 'data-edge': edge });
        el(g, 'title', {}, edge === 'a' ? 'Drag to move the loop start (snaps to bar lines)' : 'Drag to move the loop end (snaps to bar lines)');
        el(g, 'rect', { x: clamp(ex - hw / 2, 0, this.W - hw), y: 0, width: hw, height: this.head, class: 'dx-handle-hit' });
        el(g, 'line', { x1: ex, x2: ex, y1: this.head, y2: this.head + this.gridH, class: 'dx-handle-line' });
        // grip: a short bar with two ridges, always shown while a range exists
        const gx = clamp(ex - 4.5, 0, this.W - 9), gm = 1 + gh / 2, gl = Math.min(4, gh / 2 - 3);
        el(g, 'rect', { x: gx, y: 1, width: 9, height: gh, rx: 3, class: 'dx-handle-grip' });
        el(g, 'path', { d: `M${gx + 3.2} ${gm - gl}V${gm + gl}M${gx + 5.8} ${gm - gl}V${gm + gl}`, class: 'dx-handle-ridge' });
      }
      if (bs[bs.length - 1].bar === hi && w >= 3 * hw) {   // x at the band's right end: stops looping these bars
        const r = Math.min(7, (this.head - 4) / 2 + 1), cx = x + w - hw / 2 - r - 3, cy = (this.head - 2) / 2;
        const g = el(row.handleG, 'g', { class: 'dx-loopx' });
        el(g, 'title', {}, 'Stop looping these bars');
        el(g, 'circle', { cx, cy, r });
        el(g, 'path', { d: `M${cx - r * 0.4} ${cy - r * 0.4}L${cx + r * 0.4} ${cy + r * 0.4}M${cx + r * 0.4} ${cy - r * 0.4}L${cx - r * 0.4} ${cy + r * 0.4}` });
      }
    }
    if (this instanceof Score) this.onLoopDraw?.();
  }
  clearLoop() { if (this.loopBars) this.setLoopBars(null, true); }
  setQueuedBars(bars) { this.queuedBars = bars ? [Math.min(...bars), Math.max(...bars)] : null; this._drawLoop(); }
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
    if (!row) return;   // not drawn (hidden)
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
    if (y < this.head && this.loopBars) {   // the shaded band (or its x): stop looping these bars
      const bar = this._barAt(row, x);
      if (bar != null && bar >= this.loopBars[0] && bar <= this.loopBars[1]) { this.onBandClick ? this.onBandClick() : this.setLoopBars(null, true); return; }
    }
    if (x < row.x0 || x >= row.x1) return;
    const t = this._tOf(row, x);
    if (y < this.head && this.onBarClick) { const bar = this._barAt(row, x); if (bar != null) { this.onBarClick(bar, e.shiftKey); return; } }   // ruler: loop that bar
    if (y < this.head || y > this.head + this.gridH || !this.editable) { this.onSeek?.(t); return; }   // waveform (touch: cells): seek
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
    this.history.push({ ci, lane });
    if (this.history.length > 200) this.history.shift();
    this.onEdit?.(this.hits, change);
    return change;
  }
  _drawCursor(hide = false) {
    if (!this.rows) return;
    for (const row of this.rows) row.kcur.setAttribute('x', -100);
    if (hide || !this.kc || document.activeElement !== this.container) return;
    const { ci, l } = this.kc, row = this.rows[this.cellRow[ci]];
    if (!row) return;
    row.kcur.setAttribute('x', this.cellX[ci] + 0.5); row.kcur.setAttribute('y', this.head + l * this.laneH + 0.5);
    row.kcur.setAttribute('width', Math.max(2, this.cellW[ci] - 1)); row.kcur.setAttribute('height', this.laneH - 1);
    const c = this.cells[ci], lane = this.lanes[l], hit = this.cellMap.get(ci)?.[lane];
    if (!this.readout) { this.readout = document.createElement('span'); this.readout.className = 'dx-sr'; this.readout.setAttribute('aria-live', 'polite'); this.container.after(this.readout); }
    this.readout.textContent = `${this._barHead(c.bar)}, beat ${c.beat + 1}${c.sub ? `, step ${c.sub + 1}` : ''}, ${LANE_NAMES[lane]}: ${hit ? 'hit' : 'empty'}`;
    const r = row.svg.getBoundingClientRect(), [it, ib] = this.scrollInsets?.() || [0, 0];
    if (r.top < it || r.bottom > innerHeight - ib) window.scrollBy(0, r.top < it ? r.top - it - 8 : r.bottom - innerHeight + ib + 8);
  }
  // undo the last edit (a toggle is its own inverse)
  undo() {
    const last = this.history.pop();
    if (!last) return null;
    const change = this.toggle(last.ci, last.lane);
    this.history.pop();   // the undo itself is not an edit to undo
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
      if (i < 0) { this.phEl.style.visibility = 'hidden'; this._ph = null; this.phX = null; }
      else if (!old || this.cellRow[i] !== this.cellRow[this._cur]) this._ph = null;   // another row: the playhead jumps, no slide
      if (i >= 0) {
        const row = this.rows[this.cellRow[i]];
        if (this.cellRow[i] !== this._curRow && this.follow && !this.dragging) this._scrollTo(row.svg);   // a loop drag owns the scroll
        this._curRow = this.cellRow[i];
      }
      this._cur = i;
      this.container.dataset.cell = i;
    }
    if (i >= 0) {   // smooth playhead inside the cell
      const row = this.rows[this.cellRow[i]];
      const f = clamp((pos - T[i].t) / (this._cellEnd(i) - T[i].t), 0, 1);
      if (!this._ph) {   // the row's place in the container: measured once per row change, not per frame
        const c = this.container, cr = c.getBoundingClientRect(), r = row.svg.getBoundingClientRect();
        this._ph = { left: r.left - cr.left - c.clientLeft + c.scrollLeft, top: r.top - cr.top - c.clientTop + c.scrollTop + row.ph.y };
        this.phEl.style.height = `${row.ph.h}px`; this.phEl.style.visibility = 'visible';
      }
      this.phX = this.cellX[i] + f * this.cellW[i];
      this.phEl.style.transform = `translate3d(${(this._ph.left + this.phX).toFixed(2)}px, ${this._ph.top.toFixed(1)}px, 0)`;
    }
    return i;
  }
  _scrollTo(svg, force = false) {
    const c = this.container;
    if (c.scrollHeight > c.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(c).overflowY)) {
      // SVG elements have no offsetTop; measure against the scroll container instead
      const top = svg.getBoundingClientRect().top - c.getBoundingClientRect().top + c.scrollTop;
      if (top < c.scrollTop || top + svg.clientHeight > c.scrollTop + c.clientHeight) c.scrollTop = Math.max(0, top - 8);
      return;
    }
    // page scroll, in page turns: nothing while the playhead's row stays in the middle 60 % of the space below the
    // sticky transport (above a fixed one), or while a looping range is on screen whole; when the row leaves that
    // band it is brought to the top of it with one smooth scroll
    const [insetTop, insetBottom] = this.scrollInsets?.() || [0, 0], r = svg.getBoundingClientRect();
    const room = innerHeight - insetTop - insetBottom, lo = insetTop + 0.2 * room, hi = insetTop + 0.8 * room;
    if (!force && this.loopActive && this.loopBars) {
      const L = this.loopBars, rs = this.rows.filter(rw => rw.bars.some(b => b.bar >= L[0] && b.bar <= L[1])).map(rw => rw.svg.getBoundingClientRect());
      if (rs.length && rs.every(q => q.top >= insetTop && q.bottom <= innerHeight - insetBottom)) return;
    }
    if (!force && r.top >= lo - 1 && r.bottom <= hi + 1) return;
    this.autoScrollAt = performance.now();
    window.scrollBy({ top: r.top - lo, behavior: 'smooth' });
  }
}
// the notation view draws the loop band, takes loop gestures and follow-scrolls exactly like the grid
for (const m of ['_drawLoop', '_initLoopSelect', '_barAtPoint', '_rowAt', '_barAt', '_scroller', '_edgeSpeed', '_scrollTo', '_cellEnd', 'barLabel', '_barHead'])
  if (!Object.prototype.hasOwnProperty.call(Notation.prototype, m)) Notation.prototype[m] = Score.prototype[m];

// ---------------------------------------------------------------- createPlayer
const TRACKS = [
  { id: 'drums', label: 'Real drums', db: 0, muted: false },
  { id: 'no_drums', label: 'Backing', sub: 'song minus drums', db: -18, muted: false },
  { id: 'mix', label: 'Original', db: 0, muted: true, lazy: true },
  { id: 'synth', label: 'Transcription', db: -6, muted: false },
];
const ICON_PLAY = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M6 3.8v12.4a.8.8 0 0 0 1.2.7l10-6.2a.8.8 0 0 0 0-1.4l-10-6.2A.8.8 0 0 0 6 3.8z"/></svg>';
const ICON_PAUSE = '<svg viewBox="0 0 20 20" aria-hidden="true"><rect x="4.5" y="3.5" width="4" height="13" rx="1"/><rect x="11.5" y="3.5" width="4" height="13" rx="1"/></svg>';
const ICON_MIX = '<svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M5 3v14M10 3v14M15 3v14"/><rect x="3" y="11" width="4" height="3" rx="1" fill="currentColor"/><rect x="8" y="5" width="4" height="3" rx="1" fill="currentColor"/><rect x="13" y="9" width="4" height="3" rx="1" fill="currentColor"/></svg>';
const ICON_FOLLOW = '<svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M10 3v10M5.5 8.5L10 13l4.5-4.5M4 17h12"/></svg>';
// filled part of a range track (CSS reads --p)
const paint = r => r.style.setProperty('--p', `${100 * (r.value - r.min) / ((r.max - r.min) || 1)}%`);
const fmt = s => `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, '0')}`;
const LOOP_PRESETS = [1, 2, 4, 8], LOOP_HINT_KEY = 'drumextract.loopHintSeen';
const SPEED_MIN = 0.25, SPEED_MAX = 4, SPEED_SNAPS = [0.25, 0.5, 0.75, 1, 1.5, 2, 3, 4], SPEED_SNAP_U = 0.012;
const PITCH_MODE_KEY = 'drumextract.pitchMode', FOLLOW_KEY = 'drumextract.follow', MIX_OPEN_KEY = 'drumextract.mixOpen', VIEW_KEY = 'drumextract.view';
const VOL_STEP = 3;   // dB per - / + press
// Keyboard shortcuts: one list for the handler's documentation, the ? overlay and the tooltips.
export const SHORTCUTS = [
  [['Space'], 'Play / pause'],
  [['T'], 'Real drums ↔ transcription'],
  [['L'], 'Loop on / off'],
  [['←', '→'], 'Move the loop one bar earlier / later. While it plays, the move waits for the end of the pass (presses add up). Without a loop: one bar back / forward'],
  [['[', ']'], 'Same as ← / →'],
  [['↑', '↓'], 'Loop length: 1, 2, 4, 8 bars (also waits for the end of the pass)'],
  [['S', 'F'], 'Slower / faster by 0.05× (hold to repeat; with Shift by 0.25×), 0.25× to 4×'],
  [['M'], 'Mute / unmute'],
  [['-', '+'], 'Volume down / up'],
  [['0', 'Home'], 'Back to the start (of the loop, if one is set)'],
  [['Esc'], 'Close a popover; cancel a waiting loop move; then stop looping the bars'],
  [['.'], 'Follow the playhead on / off (scrolling the page yourself pauses it)'],
  [['N'], 'Grid ↔ notation view'],
  [['?'], 'Show this list'],
];
function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const k in attrs) { if (k.startsWith('on')) e.addEventListener(k.slice(2), attrs[k]); else e.setAttribute(k, attrs[k]); }
  e.append(...kids);
  return e;
}
// Keyboard navigation (Tab) vs pointer: a control reached with Tab keeps its own keys (Space presses a button, arrows move
// a radio group); after a click, Space and the arrows stay shortcuts. (:focus-visible is not a reliable signal for this.)
let kbdNav = false;
if (typeof document !== 'undefined') {
  document.addEventListener('pointerdown', () => { kbdNav = false; }, true);
  document.addEventListener('keydown', e => { if (e.key === 'Tab') kbdNav = true; }, true);
}
const byPointer = () => !kbdNav;
const kc = (...keys) => h('span', { class: 'dx-kc', 'aria-hidden': 'true' }, ...keys.map(k => h('kbd', {}, k)));

// root: element to build into. opts: {stems: {drums, no_drums, mix}, hits, cells, saveUrl, onSave, peaks, tracks}
export async function createPlayer(root, opts) {
  const engine = new AudioEngine(opts.engine || {});
  const stemSrc = id => (typeof opts.stems[id] === 'string' ? { id, url: opts.stems[id] } : { id, buffer: opts.stems[id] });
  const tracks = opts.tracks || TRACKS;
  let hits = opts.hits.slice();
  const status = h('span', { class: 'dx-status', role: 'status' });
  // master volume, remembered in localStorage. On the compact (phone) layout the slider is a popover over the icon.
  const savedDb = (() => { try { const v = localStorage.getItem(MASTER_DB_KEY); return v === null ? null : Number(v); } catch (e) { return null; } })();
  if (Number.isFinite(savedDb)) engine.setMasterVolume(savedDb);
  const masterVol = h('input', { type: 'range', class: 'dx-master', min: -40, max: 6, step: 1, value: engine.volumeDb, 'aria-label': 'Master volume', title: 'Volume (- / +)' });
  const volBtn = h('button', { type: 'button', class: 'dx-volbtn', 'aria-label': 'Mute' });
  const volPop = h('span', { class: 'dx-volpop', id: `dx-vol-${Math.random().toString(36).slice(2, 8)}` }, masterVol);
  const volBox = h('span', { class: 'dx-volbox' }, volBtn, volPop);
  volBtn.setAttribute('aria-controls', volPop.id);
  let volMuted = false;
  const volIcon = () => {
    const off = volMuted || engine.volumeDb <= -40, waves = off ? '<path d="M14 7.5l4 5m0-5l-4 5"/>' : engine.volumeDb > -12 ? '<path d="M13.5 7.5a3.5 3.5 0 0 1 0 5M15.5 5a7 7 0 0 1 0 10"/>' : '<path d="M13.5 7.5a3.5 3.5 0 0 1 0 5"/>';
    volBtn.innerHTML = `<svg viewBox="0 0 20 20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3.5 7.5h3l4-3.5v12l-4-3.5h-3z" fill="currentColor"/>${waves}</svg>`;
    volBtn.title = `${volMuted ? 'Unmute' : 'Mute'} (M) · volume ${volMuted ? 'muted' : `${engine.volumeDb} dB`} (- / +)`;
    if (compactVol()) { volBtn.removeAttribute('aria-pressed'); volBtn.setAttribute('aria-label', 'Volume'); volBtn.setAttribute('aria-expanded', String(volBox.classList.contains('open'))); }
    else { volBtn.removeAttribute('aria-expanded'); volBtn.setAttribute('aria-label', 'Mute'); volBtn.setAttribute('aria-pressed', String(volMuted)); }
  };
  const compactVol = () => getComputedStyle(volPop).position === 'absolute';
  const openVolPop = open => { volBox.classList.toggle('open', open); volIcon(); };
  const applyVol = () => { engine.setMasterVolume(volMuted ? -60 : Number(masterVol.value)); if (!volMuted) engine.volumeDb = Number(masterVol.value); volIcon(); };
  const setVol = db => {
    masterVol.value = clamp(db, -40, 6); paint(masterVol);
    volMuted = false; applyVol();
    try { localStorage.setItem(MASTER_DB_KEY, masterVol.value); } catch (e) { /* private mode */ }
  };
  const toggleMute = () => { volMuted = !volMuted; applyVol(); };
  masterVol.addEventListener('input', () => setVol(Number(masterVol.value)));
  volBtn.addEventListener('click', e => {
    e.stopPropagation();
    if (compactVol()) openVolPop(!volBox.classList.contains('open'));   // compact: show/hide the slider
    else toggleMute();                                                   // desktop: mute toggle
  });
  const closePops = e => {
    if (!volBox.contains(e.target) && volBox.classList.contains('open')) openVolPop(false);
    if (!loopBox.contains(e.target)) openLoopPop(false);
    if (!speedBox.contains(e.target)) openSpeedPop(false);
    if (!moreBox.contains(e.target)) openMore(false);
  };
  document.addEventListener('pointerdown', closePops);
  volIcon();
  const posLabel = h('span', { class: 'dx-pos' }, '0:00.0');
  const playBtn = h('button', { type: 'button', class: 'dx-play', 'aria-label': 'Play', title: 'Play (Space)', onclick: () => engine.toggle() });
  playBtn.innerHTML = ICON_PLAY;
  const seekBar = h('input', { type: 'range', class: 'dx-seek', min: 0, max: 1, step: 0.01, value: 0, 'aria-label': 'Song position' });
  let dragging = false;
  seekBar.addEventListener('input', () => { dragging = true; });
  seekBar.addEventListener('change', () => { dragging = false; engine.seek(Number(seekBar.value)); });
  seekBar.addEventListener('keydown', e => {
    const d = { ArrowLeft: -5, ArrowDown: -5, ArrowRight: 5, ArrowUp: 5, PageDown: -30, PageUp: 30 }[e.key];
    if (d === undefined) return;
    e.preventDefault(); engine.seek(engine.position + d);
  });
  // Speed: logarithmic slider, 0.25x..4x (1x in the middle of the travel), snapping to the common practice speeds.
  // Changes are applied once per frame while dragging; every track restarts in sync (AudioEngine.setRate).
  const speedU = r => Math.log(r / SPEED_MIN) / Math.log(SPEED_MAX / SPEED_MIN);
  const speedR = u => SPEED_MIN * Math.pow(SPEED_MAX / SPEED_MIN, u);
  const speed = h('input', { type: 'range', class: 'dx-speed', min: 0, max: 1, step: 0.001, value: speedU(1), 'aria-label': 'Playback speed', title: 'Speed (S slower, F faster)' });
  const speedVal = h('output', { class: 'dx-speedval' }, '1×');
  const speedReset = h('button', { type: 'button', class: 'dx-speedreset off', disabled: '', title: 'Back to 1×', 'aria-label': 'Reset speed to 1×', onclick: () => setSpeed(1) }, '1×');
  let rateRaf = 0, wantRate = 1;
  const setSpeed = (r) => {
    wantRate = clamp(r, SPEED_MIN, SPEED_MAX);
    speed.value = speedU(wantRate); paint(speed);
    speedVal.textContent = `${+wantRate.toFixed(2)}×`;
    speed.setAttribute('aria-valuetext', speedVal.textContent);
    speedBtnVal.textContent = speedVal.textContent; speedBtn.setAttribute('aria-label', `Speed ${speedVal.textContent}`);
    speedReset.classList.toggle('off', Math.abs(wantRate - 1) < 1e-6); speedReset.disabled = Math.abs(wantRate - 1) < 1e-6;
    if (!rateRaf) rateRaf = requestAnimationFrame(() => { rateRaf = 0; engine.setRate(wantRate); });
  };
  // S / F: the next practice speed down / up from wherever the slider is
  // S / F: 0.05x down / up (Shift: 0.25x), from the step grid: 0.873 goes to 0.90 or 0.85. A brief readout shows the value.
  const speedToast = h('span', { class: 'dx-speedtoast', 'aria-hidden': 'true' });
  let toastTimer = 0;
  const stepSpeed = (dir, big = false) => {
    const st = big ? 0.25 : 0.05, g = Math.round(wantRate / st * 1e6) / 1e6;
    const v = dir > 0 ? (Math.floor(g + 1e-6) + 1) * st : (Math.ceil(g - 1e-6) - 1) * st;
    setSpeed(Math.round(clamp(v, SPEED_MIN, SPEED_MAX) * 100) / 100);
    speedToast.textContent = `${wantRate.toFixed(2)}×`; speedToast.classList.add('on');
    clearTimeout(toastTimer); toastTimer = setTimeout(() => speedToast.classList.remove('on'), 900);
  };
  speed.addEventListener('input', () => {
    const u = Number(speed.value), snap = SPEED_SNAPS.find(r => Math.abs(speedU(r) - u) < SPEED_SNAP_U);
    setSpeed(snap ?? speedR(u));
  });
  // pitch at speeds other than 1x: kept (time-stretched) or following the speed like tape; remembered. A radio group.
  const pitchBtns = [['keep', 'Keep pitch', 'Other speeds keep the original pitch'], ['tape', 'Tape', 'Pitch follows the speed, like a tape machine']]
    .map(([m, text, title]) => h('button', { type: 'button', role: 'radio', 'data-mode': m, 'aria-checked': 'false', tabindex: '-1', title }, text));
  const pitchSeg = h('span', { class: 'dx-pitchmode', role: 'radiogroup', 'aria-label': 'Pitch at other speeds' }, ...pitchBtns);
  const setPitchMode = (m, save = true) => {
    engine.setPitchMode(m);
    for (const b of pitchBtns) { const on = b.dataset.mode === engine.pitchMode; b.setAttribute('aria-checked', String(on)); b.tabIndex = on ? 0 : -1; }
    if (save) try { localStorage.setItem(PITCH_MODE_KEY, engine.pitchMode); } catch (e) { /* private mode */ }
  };
  pitchBtns.forEach(b => b.addEventListener('click', () => setPitchMode(b.dataset.mode)));
  pitchSeg.addEventListener('keydown', e => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key) || byPointer(pitchSeg)) return;
    e.preventDefault();
    const b = pitchBtns.find(x => x.getAttribute('aria-checked') !== 'true');
    setPitchMode(b.dataset.mode); b.focus();
  });
  setPitchMode((() => { try { return localStorage.getItem(PITCH_MODE_KEY); } catch (e) { return null; } })() || 'keep', false);
  engine.on((type, err) => { if (type === 'stretcherror') pitchBtns[0].title = `Unavailable in this browser (${err}): speed changes pitch`; });
  const follow = h('button', { type: 'button', class: 'dx-follow', 'aria-pressed': 'true', title: 'Follow the playhead: scroll the score with the music (.)' });
  follow.innerHTML = `${ICON_FOLLOW}<span>Follow</span>`;
  const followPill = h('button', { type: 'button', class: 'dx-followpill', hidden: '' }, 'Back to playhead');
  const loopBtn = h('button', { type: 'button', class: 'dx-loop', 'aria-expanded': 'false', 'aria-haspopup': 'true', title: 'Loop: the whole song, or 1, 2, 4 or 8 bars' }, 'Loop: off');
  // loop: one segmented control, Off | 1 | 2 | 4 | 8 bars | Song. Inline on a wide screen; on a phone in a popover opened by Loop.
  const presetBtns = LOOP_PRESETS.map(n => h('button', { type: 'button', class: 'dx-preset', 'data-bars': n, role: 'radio', 'aria-checked': 'false', tabindex: '-1',
    title: `Loop ${n} bar${n > 1 ? 's' : ''} from the playhead (↑ / ↓ change the length)`, 'aria-label': `${n} bar${n > 1 ? 's' : ''}` }, String(n)));
  const popOff = h('button', { type: 'button', class: 'dx-preset dx-loopoff', role: 'radio', 'aria-checked': 'true', title: 'Loop off (L)' }, 'Off');
  const popAll = h('button', { type: 'button', class: 'dx-preset dx-loopall', role: 'radio', 'aria-checked': 'false', tabindex: '-1', title: 'Loop the whole song' }, 'Song');
  const loopRadios = [popOff, ...presetBtns, popAll];
  const presets = h('span', { class: 'dx-presets', role: 'radiogroup', 'aria-label': 'Loop' },
    h('span', { class: 'dx-poptitle', 'aria-hidden': 'true' }, 'Loop', kc('L')),
    h('span', { class: 'dx-presetrow' }, popOff, ...presetBtns, h('span', { class: 'dx-presetunit' }, 'bars'), popAll));
  // range label: always in the layout (hidden with visibility, so nothing moves when it appears), the bar numbers editable
  const llA = h('input', { type: 'number', class: 'dx-lla', inputmode: 'numeric', 'aria-label': 'First bar of the loop', title: 'First bar of the loop' });
  const llB = h('input', { type: 'number', class: 'dx-llb', inputmode: 'numeric', 'aria-label': 'Last bar of the loop', title: 'Last bar of the loop' });
  const llLong = h('span', { class: 'dx-lllong' });   // the whole state as text, for screen readers
  const llNote = h('span', { class: 'dx-llnote', 'aria-hidden': 'true' });
  const llText = h('span', { class: 'dx-lltext' }, llLong, h('span', { class: 'dx-llword', 'aria-hidden': 'true' }, 'Bars'), llA, h('span', { 'aria-hidden': 'true' }, '–'), llB, llNote);
  const llPrev = h('button', { type: 'button', class: 'dx-llprev', title: 'One bar earlier (← or [)', 'aria-label': 'Move the loop one bar earlier' }, '‹');
  const llNext = h('button', { type: 'button', class: 'dx-llnext', title: 'One bar later (→ or ])', 'aria-label': 'Move the loop one bar later' }, '›');
  const llClear = h('button', { type: 'button', class: 'dx-llclear', title: 'Stop looping these bars', 'aria-label': 'Stop looping these bars' },
    h('span', { 'aria-hidden': 'true' }, '×'));
  const loopLabel = h('span', { class: 'dx-looplabel off' }, llPrev, llText, llNext, llClear);
  const loopHint = h('span', { class: 'dx-loophint', role: 'status', hidden: '' });
  const loopBox = h('span', { class: 'dx-loopbox' }, loopBtn, presets, loopHint);
  const scoreBox = h('div', { class: 'dx-scorebox' });
  // speed: inline on a wide screen; on a phone the button shows the speed and opens slider, 1x and pitch mode in a popover
  const speedBtnVal = h('b', { class: 'dx-speedbtnval' }, '1×');
  const speedBtn = h('button', { type: 'button', class: 'dx-speedbtn dx-popbtn', 'aria-expanded': 'false', 'aria-haspopup': 'true', 'aria-label': 'Speed 1×', title: 'Speed and pitch (S slower, F faster)' },
    h('span', { class: 'dx-speedbtnlbl' }, 'Speed'), speedBtnVal, h('span', { class: 'dx-chev', 'aria-hidden': 'true' }));
  const speedPop = h('span', { class: 'dx-speedpop dx-pop', id: `dx-speed-${Math.random().toString(36).slice(2, 8)}` },
    h('label', { class: 'dx-speedlbl' }, 'Speed', kc('S', 'F'), speed), speedVal, speedReset, pitchSeg);
  speedBtn.setAttribute('aria-controls', speedPop.id);
  const speedBox = h('span', { class: 'dx-speedbox' }, speedBtn, speedPop, speedToast);
  const openSpeedPop = open => { speedBox.classList.toggle('open', open); speedBtn.setAttribute('aria-expanded', String(open)); };
  speedBtn.addEventListener('click', e => { e.stopPropagation(); openSpeedPop(!speedBox.classList.contains('open')); if (speedBox.classList.contains('open')) speed.focus(); });
  // what you hear: one of three (a radio group; arrow keys move inside it)
  const segA = h('button', { type: 'button', class: 'dx-seg-a', role: 'radio', 'aria-checked': 'true', 'data-side': 'A', title: 'The drums from the recording (T swaps)' }, 'Real drums');
  const segB = h('button', { type: 'button', class: 'dx-seg-b', role: 'radio', 'aria-checked': 'false', 'data-side': 'B', title: 'The transcription, played by a drum synth (T swaps)' }, 'Transcription');
  const segN = h('button', { type: 'button', class: 'dx-seg-n', role: 'radio', 'aria-checked': 'false', 'data-side': 'none', title: 'The song without drums, louder: play along' }, 'No drums');
  const seg = h('div', { class: 'dx-seg', role: 'radiogroup', 'aria-label': 'What you hear' }, segA, segB, segN);
  const mixBtn = h('button', { type: 'button', class: 'dx-mixbtn dx-popbtn', 'aria-expanded': 'false', title: 'Levels, blend, compare with the original, click track' });
  mixBtn.innerHTML = `${ICON_MIX}<span>Mix</span><span class="dx-chev" aria-hidden="true"></span>`;
  // ⋯: the rare things (shortcuts, and whatever the page adds: grid, export)
  const moreBtn = h('button', { type: 'button', class: 'dx-morebtn dx-popbtn', 'aria-expanded': 'false', 'aria-haspopup': 'true', 'aria-label': 'More', title: 'More: keyboard shortcuts' + ((opts.moreItems || []).length ? ', ' + opts.moreItems.map(m => m.label.replace('…', '').toLowerCase()).join(', ') : '') }, '⋯');
  const keysItem = h('button', { type: 'button', class: 'dx-moreitem' }, 'Keyboard shortcuts', h('kbd', {}, '?'));
  const morePop = h('div', { class: 'dx-morepop dx-pop', id: `dx-more-${Math.random().toString(36).slice(2, 8)}` }, keysItem,
    ...(opts.moreItems || []).map(m => h('button', { type: 'button', class: 'dx-moreitem', onclick: () => { openMore(false); m.onClick(); } }, m.label)));
  moreBtn.setAttribute('aria-controls', morePop.id);
  const moreBox = h('span', { class: 'dx-morebox' }, moreBtn, morePop);
  const openMore = open => { moreBox.classList.toggle('open', open); moreBtn.setAttribute('aria-expanded', String(open)); };
  moreBtn.addEventListener('click', e => { e.stopPropagation(); openMore(!moreBox.classList.contains('open')); if (moreBox.classList.contains('open')) keysItem.focus(); });
  const abBox = h('div', { class: 'dx-abbox' });
  const mixer = h('div', { class: 'dx-mixer' });
  // Mix: collapsed by default; opens as a panel hanging from the sticky bar (over the score: nothing moves); remembered
  const mixPanel = h('div', { class: 'dx-listen dx-pop', id: `dx-mix-${Math.random().toString(36).slice(2, 8)}`, role: 'group', 'aria-label': 'Mix' }, abBox, mixer);
  const mixBox = h('span', { class: 'dx-mixbox' }, mixBtn, mixPanel);
  mixBtn.setAttribute('aria-controls', mixPanel.id);
  const openMix = (open, save = true) => {
    mixBox.classList.toggle('open', open); mixBtn.setAttribute('aria-expanded', String(open));
    if (save) try { localStorage.setItem(MIX_OPEN_KEY, open ? '1' : '0'); } catch (e) { /* private mode */ }
  };
  mixBtn.addEventListener('click', e => { e.stopPropagation(); openMix(!mixBox.classList.contains('open')); });
  const cluster = (name, ...kids) => h('span', { class: `dx-cluster dx-cl-${name}` }, ...kids);
  const transport = h('div', { class: 'dx-transport' },
    h('div', { class: 'dx-main' }, playBtn, h('span', { class: 'dx-segbox' }, seg, kc('T')), posLabel, seekBar, volBox),
    h('div', { class: 'dx-opts' },
      cluster('loop', loopBox, loopLabel), cluster('tempo', speedBox), cluster('view', follow), cluster('mix', mixBox, moreBox), status),
    followPill);
  // ? overlay: every shortcut, from SHORTCUTS
  const keysDlg = h('dialog', { class: 'dx-keys', 'aria-labelledby': 'dx-keys-title' },
    h('div', { class: 'dx-keyshead' }, h('h2', { id: 'dx-keys-title' }, 'Keyboard shortcuts'),
      h('button', { type: 'button', class: 'ghost dx-keysclose', 'aria-label': 'Close', onclick: () => keysDlg.close() }, '×')),
    h('dl', {}, ...SHORTCUTS.flatMap(([keys, what]) => [h('dt', {}, ...keys.map(k => h('kbd', {}, k))), h('dd', {}, what)])),
    h('p', { class: 'dx-keysnote' }, 'Shortcuts pause while you type in a field. With the mouse: click a bar number to loop from that bar, Shift-click another to loop everything between, click the loop to stop; click a cell to add or remove a hit. In the notation, click a bar to loop it.'));
  keysDlg.addEventListener('click', e => { if (e.target === keysDlg) keysDlg.close(); });   // click on the backdrop
  const showShortcuts = () => { if (!keysDlg.open) keysDlg.showModal(); };
  keysItem.addEventListener('click', () => { openMore(false); showShortcuts(); });
  // the transport sticks to the top of the window (desktop, tablet); a zero-height sentinel above it tells when it is
  // stuck, to draw its shadow (a change of shadow only: nothing moves)
  const sentinel = h('div', { class: 'dx-sentinel', 'aria-hidden': 'true' });
  const coarse = matchMedia('(pointer: coarse)').matches;
  const editBtn = h('button', { type: 'button', class: 'dx-editbtn', 'aria-pressed': 'false', title: 'Tap cells to add or remove hits' }, 'Edit hits');
  const undoBtn = h('button', { type: 'button', class: 'dx-undo', disabled: '', title: 'Undo the last edit (Ctrl+Z)' }, 'Undo');
  // Grid | Notation: which view of the transcription the score area shows; remembered
  const viewBtns = [['grid', 'Grid', 'Lane grid: see and edit every hit (N)'], ['notation', 'Notation', 'Drum notation on a staff (N)']]
    .map(([v, text, title]) => h('button', { type: 'button', 'data-view': v, 'aria-pressed': String(v === 'grid'), title }, text));
  const viewSeg = h('span', { class: 'dx-viewseg', role: 'group', 'aria-label': 'Score view' }, ...viewBtns);
  const scoreTools = h('div', { class: 'dx-scoretools' }, ...(opts.beforeScore ? [opts.beforeScore] : []), h('span', { class: 'dx-tools' }, viewSeg, ...(coarse ? [editBtn] : []), undoBtn));
  const notaBox = h('div', { class: 'dx-scorebox dx-notabox', hidden: '' });
  root.append(sentinel, transport, scoreTools, scoreBox, notaBox, keysDlg);
  openMix((() => { try { return localStorage.getItem(MIX_OPEN_KEY) === '1'; } catch (e) { return false; } })(), false);
  const stuckIO = typeof IntersectionObserver !== 'undefined' ? new IntersectionObserver(([e]) => {
    transport.classList.toggle('stuck', !e.isIntersecting && e.boundingClientRect.top < 0);
  }) : null;
  stuckIO?.observe(sentinel);

  // save: debounced POST of the full hit list (the server owns exports)
  let saveTimer = null, statusTimer = 0;
  const save = () => {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      try {
        if (opts.onSave) await opts.onSave(hits);
        else if (opts.saveUrl) {
          const r = await fetch(opts.saveUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hits }) });
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
        }
        status.textContent = 'Saved'; clearTimeout(statusTimer); statusTimer = setTimeout(() => { status.textContent = ''; }, 2000);
      } catch (e) { status.textContent = `save failed: ${e.message}`; }
    }, 400);
  };
  const score = new Score(scoreBox, {
    onSeek: t => engine.seek(t),
    onEdit: (hs) => { hits = hs; synth.setHits(hits); undoBtn.disabled = !score.history.length; nota.refreshHits(); save(); },
  });
  const nota = new Notation(score, notaBox);
  score.onRendered = () => nota.render();    // grid or settings changed (a no-op while the notation is hidden)
  score.onLoopDraw = () => nota._drawLoop();
  let view = 'grid';
  const active = () => (view === 'notation' ? nota : score);
  const setView = (v, save = true) => {
    view = v === 'notation' ? 'notation' : 'grid';
    for (const b of viewBtns) b.setAttribute('aria-pressed', String(b.dataset.view === view));
    scoreBox.hidden = view !== 'grid'; notaBox.hidden = view !== 'notation';
    editBtn.hidden = view !== 'grid';
    root.dataset.view = view;
    nota.setActive(view === 'notation');
    if (view === 'grid') { score._cur = -2; score._curRow = -1; if (score.cells.length && Math.abs(score._width() - score.W) >= 2) score.render(); }
    if (save) try { localStorage.setItem(VIEW_KEY, view); } catch (e) { /* private mode */ }
  };
  for (const b of viewBtns) b.addEventListener('click', () => setView(b.dataset.view));
  // Follow: on by default, the choice remembered. Any manual scroll (wheel, touch drag, scroll keys, the scrollbar)
  // pauses it at once and offers "Back to playhead"; the button shows it is off meanwhile.
  const setFollow = (on, { save = true, paused = false } = {}) => {
    score.follow = on; nota.follow = on;
    follow.setAttribute('aria-pressed', String(on));
    followPill.hidden = on || !paused;
    if (save) try { localStorage.setItem(FOLLOW_KEY, on ? '1' : '0'); } catch (e) { /* private mode */ }
    const v = active();
    if (on && v.rows?.[v._curRow] && engine.playing) v._scrollTo(v.rows[v._curRow].svg, true);
  };
  follow.addEventListener('click', () => setFollow(!score.follow));
  followPill.addEventListener('click', () => setFollow(true));
  const inControls = t => t instanceof Node && (transport.contains(t) || keysDlg.contains(t));
  const pauseFollow = e => { if (score.follow && engine.playing && !inControls(e.target)) setFollow(false, { save: false, paused: true }); };
  const onScrollKey = e => { if (['PageUp', 'PageDown', 'End'].includes(e.key) && !e.defaultPrevented) pauseFollow(e); };
  const onBarPointer = e => { if (e.target === document.documentElement && e.clientX >= document.documentElement.clientWidth) pauseFollow(e); };   // the scrollbar
  window.addEventListener('wheel', pauseFollow, { passive: true });
  window.addEventListener('touchmove', pauseFollow, { passive: true });
  window.addEventListener('keydown', onScrollKey);
  window.addEventListener('pointerdown', onBarPointer);
  setFollow((() => { try { return localStorage.getItem(FOLLOW_KEY) !== '0'; } catch (e) { return true; } })(), { save: false });
  score.editable = !coarse;   // touch: a tap seeks until Edit hits is on
  editBtn.addEventListener('click', () => { score.editable = !score.editable; editBtn.setAttribute('aria-pressed', String(score.editable)); scoreBox.classList.toggle('editing', score.editable); });
  undoBtn.addEventListener('click', () => score.undo());
  // follow-scroll keeps the current row clear of a sticky (top) or fixed (bottom) transport bar
  score.scrollInsets = () => {
    const cs = getComputedStyle(transport), r = transport.getBoundingClientRect();
    if (cs.position === 'fixed') return [0, r.height];
    return cs.position === 'sticky' ? [r.height + (parseFloat(cs.top) || 0), 0] : [0, 0];
  };

  // loop: the whole song, or the bar range selected in the score (selecting one turns looping on).
  // A move or resize asked for while a range plays is queued: the current pass finishes and the next one starts on
  // the new range, at the old range's end (see the 'wrap' listener below).
  let loopOn = false, loopRange = null, queued = null, wasAll = false, hintTimer = 0, hintShown = false;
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
  const nBars = r => r ? score.barNums.indexOf(r[1]) - score.barNums.indexOf(r[0]) + 1 : 0;
  const barsText = r => r[1] > r[0] ? `${bl(r[0])}–${bl(r[1])}` : bl(r[0]);
  // syncEngine false: only the controls (the engine's loop was already set, e.g. by a queued wrap)
  const applyLoop = (syncEngine = true) => {
    if (syncEngine) engine.setLoop(loopOn ? (loopRange || { a: 0, b: engine.duration }) : null);
    const r = loopRange?.bars;
    score.loopActive = loopOn && !!loopRange;   // follow-scroll stays put while the whole range is on screen
    const n = r && loopOn ? nBars(r) : 0;
    // the radio that matches the state; a dragged range of another length checks none
    const on = !loopOn ? popOff : !r ? popAll : presetBtns.find(b => Number(b.dataset.bars) === n) || null;
    for (const b of loopRadios) { b.setAttribute('aria-checked', String(b === on)); b.tabIndex = b === (on || popOff) ? 0 : -1; }
    loopBtn.textContent = `Loop: ${!loopOn ? 'off' : !r ? 'song' : `${n} bar${n > 1 ? 's' : ''}`}`;
    const show = !!(loopOn && r);
    loopLabel.classList.toggle('off', !show);
    for (const b of [llA, llB, llPrev, llNext, llClear]) b.disabled = !show;
    if (show) {
      const unit = r[1] > r[0] ? 'bars' : 'bar', num = b => Number(score.barLabel(b) || 0), N = score.barNums;
      llLong.textContent = `Looping ${unit} ${barsText(r)}${queued ? ` → next ${barsText(queued)}` : ''}`;
      for (const [inp, b] of [[llA, r[0]], [llB, r[1]]]) {
        if (document.activeElement !== inp) inp.value = num(b);
        inp.min = num(N[0]); inp.max = num(N[N.length - 1]);
      }
      llNote.textContent = queued ? `→ ${barsText(queued)}` : '';
    }
    loopLabel.classList.toggle('queued', !!queued);
    root.dataset.loop = loopOn ? 'on' : 'off';
  };
  const setQueued = bars => {
    queued = bars && String(bars) !== String(score.loopBars) ? bars : null;
    score.setQueuedBars(queued); applyLoop(false);
  };
  const setLoopOn = on => { loopOn = on; if (!on) { queued = null; score.setQueuedBars(null); } applyLoop(); if (on) maybeHint(); };
  // stop looping the selected bars: back to whole-song looping if that was on before the range, else off
  const clearRange = () => { queued = null; score.setQueuedBars(null); loopRange = null; score.setLoopBars(null, false); setLoopOn(wasAll); };
  score.onBandClick = clearRange;
  const compactLoop = () => getComputedStyle(presets).position === 'absolute';   // phone: presets live in a popover
  const openLoopPop = open => { loopBox.classList.toggle('open', open); loopBtn.setAttribute('aria-expanded', String(open)); };
  loopBtn.addEventListener('click', e => { e.stopPropagation(); openLoopPop(!loopBox.classList.contains('open')); if (loopBox.classList.contains('open')) (loopRadios.find(b => b.tabIndex === 0) || popOff).focus(); });
  presets.addEventListener('keydown', e => {   // radio group: arrows move the choice
    const k = e.key;
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(k) || byPointer(presets)) return;
    e.preventDefault();
    const i = Math.max(0, loopRadios.indexOf(document.activeElement)), j = clamp(i + (k === 'ArrowRight' || k === 'ArrowDown' ? 1 : -1), 0, loopRadios.length - 1);
    loopRadios[j].click(); loopRadios[j].focus();
  });
  // n bars from the bar under the playhead (from the current range's start while the playhead is inside it). Immediate.
  const loopPreset = n => {
    const B = score.barNums || [];
    if (!B.length) return;
    const pos = engine.position, inRange = loopOn && loopRange && pos >= loopRange.a && pos < loopRange.b;
    let i = Math.max(0, B.indexOf(inRange ? loopRange.bars[0] : score.barAtTime(pos)));
    if (B[i] < score.bar1 && i + 1 < B.length) i++;   // not from the pickup
    i = Math.min(i, B.length - n < 0 ? 0 : B.length - n);
    setQueued(null);
    score.setLoopBars([B[i], B[Math.min(B.length - 1, i + n - 1)]], true);
  };
  const ranging = () => engine.playing && loopOn && loopRange;   // a range is playing: moves wait for the end of the pass
  const shifted = (r, dir) => {
    const B = score.barNums, i0 = B.indexOf(r[0]), n = B.indexOf(r[1]) - i0 + 1, i = clamp(i0 + dir, 0, Math.max(0, B.length - n));
    return [B[i], B[i + n - 1]];
  };
  const resized = (r, n) => {
    const B = score.barNums, i = Math.max(0, Math.min(B.indexOf(r[0]), B.length - n));
    return [B[i], B[Math.min(B.length - 1, i + n - 1)]];
  };
  // ← / → / [ / ]: shift the range by one bar, stopping at the song's ends; while it plays the shifts add up in the queue
  const moveLoop = dir => {
    const r = score.loopBars;
    if (!r || !score.barNums?.length) return;
    if (ranging()) return setQueued(shifted(queued || r, dir));
    const nb = shifted(r, dir);
    if (String(nb) !== String(r)) score.setLoopBars(nb, true);
  };
  // ↑ / ↓: next longer / shorter preset length, same start. Without a range: a 1-bar loop from the playhead.
  const sizeLoop = dir => {
    const r = queued || score.loopBars;
    if (!r) return loopPreset(1);
    const n = nBars(r), next = dir > 0 ? LOOP_PRESETS.find(p => p > n) : [...LOOP_PRESETS].reverse().find(p => p < n);
    if (!next) return;
    if (ranging()) return setQueued(resized(r, next));
    score.setLoopBars(resized(r, next), true);
  };
  // without a range, ← / → step one bar
  const seekBar1 = dir => {
    const C = score.cells, B = score.barNums;
    if (!C.length) return;
    const pos = engine.position, cur = score.barAtTime(pos), start = C.find(c => c.bar === cur).t;
    const i = B.indexOf(cur) + (dir > 0 ? 1 : (pos - start > 0.25 ? 0 : -1));   // ← inside a bar: to its start first
    const target = B[clamp(i, 0, B.length - 1)];
    engine.seek(C.find(c => c.bar === target).t);
  };
  // a queued range takes over at the wrap the engine has just scheduled (at the old range's end): the restart it
  // scheduled there is replaced by one at the new range's start, at the same context time, so every source and the
  // synth (which listens for 'reanchor') switch on the same sample
  engine.on((type, d) => {
    if (type !== 'wrap' || !queued || !loopOn || !loopRange) return;
    const bars = queued;
    queued = null; score.setQueuedBars(null);
    score.setLoopBars(bars, false);
    const r = score.loopRange();
    loopRange = r;
    engine.loop = { a: r.a, b: r.b };
    engine._restartAt({ ctx: d.when, pos: r.a, rate: engine.rate, wrap: true });
    applyLoop(false);
  });
  for (const b of presetBtns) b.addEventListener('click', () => { lastLen = Number(b.dataset.bars); loopPreset(lastLen); });
  popAll.addEventListener('click', () => { queued = null; score.setQueuedBars(null); loopRange = null; score.setLoopBars(null, false); setLoopOn(true); });
  popOff.addEventListener('click', () => setLoopOn(false));
  // phone popover: a pointer choice closes it (arrow keys inside it keep it open)
  for (const b of loopRadios) b.addEventListener('pointerup', () => { if (loopBox.classList.contains('open')) setTimeout(() => openLoopPop(false), 0); });
  llPrev.addEventListener('click', () => moveLoop(-1));
  llNext.addEventListener('click', () => moveLoop(1));
  llClear.addEventListener('click', clearRange);
  // typed bar numbers (display numbers: the pickup is 0) set the range at once
  const fromInputs = () => {
    const N = score.barNums, bar = v => N[clamp(N.indexOf(score.bar1) + Math.round(Number(v)) - 1, 0, N.length - 1)];
    const a = bar(llA.value), b = bar(llB.value);
    if (a != null && b != null) { setQueued(null); score.setLoopBars([a, b], true); }
  };
  for (const inp of [llA, llB]) inp.addEventListener('change', fromInputs);
  // the length a bar click loops: the current range's, else the last preset chosen (2 bars to begin with)
  let lastLen = 2;
  const onBarClick = (bar, shift) => {
    const B = score.barNums, base = queued || score.loopBars;
    if (!B?.includes(bar)) return;
    let r;
    if (shift && base) r = [Math.min(base[0], bar), Math.max(base[1], bar)];
    else {
      const n = base ? nBars(base) : lastLen, i = clamp(B.indexOf(bar), 0, Math.max(0, B.length - n));
      r = [B[i], B[Math.min(B.length - 1, i + n - 1)]];
    }
    if (ranging()) return setQueued(r);
    if (!loopOn && !score.loopBars) wasAll = false;
    score.setLoopBars(r, true);
  };
  score.onBarClick = onBarClick;
  score.onLoopSelect = r => {
    if (r && !loopRange) wasAll = loopOn;
    loopRange = r; queued = null; score.setQueuedBars(null);
    if (r) {
      const pos = engine.position;
      if (pos < r.a || pos >= r.b) engine.seek(r.a);
      setLoopOn(true);
    } else setLoopOn(wasAll);
  };
  applyLoop();

  // load: eager stems first, lazy ones (original mix) only when compared
  const synthDef = tracks.find(t => t.id === 'synth');
  for (const t of tracks) if (t.id !== 'synth') engine.addBus(t.id, t.db, t.muted);
  const synth = new Synth(engine, { db: synthDef?.db ?? -6, muted: synthDef?.muted ?? false });
  // click track on the grid's beats (louder on the downbeat), off until switched on in the mix panel
  const click = new Synth(engine, { busId: 'click', db: -8 });
  let clickOn = false;
  const clickHits = () => clickOn ? score.cells.filter(c => c.sub === 0).map(c => ({ t: c.t, lane: 'CK', vel: c.beat === 0 ? 127 : 90 })) : [];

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
  // "No drums" lifts the backing track to 0 dB (it sits at -18 dB under the drums otherwise)
  const lift = new GainNode(engine.ctx, { gain: 1 });
  lift.connect(stemsBus);
  for (const t of engine.tracks.values()) if (t.id !== 'drums' && t.id !== 'synth' && t.id !== 'mix') { t.gain.disconnect(); t.gain.connect(t.id === 'no_drums' ? lift : stemsBus); }
  let xfPos = 0, noDrums = false;   // xfPos 0 = drum stem only, 1 = transcription only; noDrums: neither, backing lifted
  const xfSlider = h('input', { type: 'range', min: 0, max: 1, step: 0.01, value: 0, class: 'dx-xfade', 'aria-label': 'Blend between the real drums and the transcription' });
  const hearing = h('span', { class: 'dx-hearing', 'aria-live': 'polite' });
  let drumsDb = 0;  // overall Drums volume, scales stem and transcription together
  const drumsVol = h('input', { type: 'range', min: -40, max: 6, step: 1, value: 0, class: 'dx-vol dx-vol-drumsgroup', 'aria-label': 'Drums volume' });
  const drumsVal = h('span', { class: 'dx-db' }, '0 dB');
  const ramp = (p, g, r) => { const now = engine.ctx.currentTime; p.cancelScheduledValues(now); p.setValueAtTime(p.value, now); p.linearRampToValueAtTime(g, now + r); };
  const setXfade = (x, rampS = 0.005) => {
    xfPos = clamp(Number(x), 0, 1);
    const a = Math.cos(xfPos * Math.PI / 2), b = Math.sin(xfPos * Math.PI / 2), v = noDrums || drumsDb <= -40 ? 0 : dbToGain(drumsDb);
    for (const [id, g] of [['drums', a * v], ['synth', b * v]]) ramp(xf[id].gain, g < 1e-4 ? 0 : g, rampS);   // equal power; 5 ms ramp avoids clicks
    const bk = engine.tracks.get('no_drums');
    ramp(lift.gain, noDrums && bk ? dbToGain(Math.max(0, -bk.db)) : 1, rampS);
    xfSlider.value = xfPos; paint(xfSlider);
    const side = noDrums ? 'none' : xfPos <= 0.02 ? 'A' : xfPos >= 0.98 ? 'B' : 'mix';
    hearing.textContent = side === 'none' ? 'Hearing the song without drums' : side === 'A' ? 'Hearing the real drums' : side === 'B' ? 'Hearing the transcription'
      : `${Math.round(100 * a * a)}% real · ${Math.round(100 * b * b)}% transcription`;
    hearing.dataset.side = side;
    for (const s of [segA, segB, segN]) { const on = s.dataset.side === side; s.setAttribute('aria-checked', String(on)); s.tabIndex = on || (side === 'mix' && s === segA) ? 0 : -1; }
    root.dataset.ab = side;
  };
  const setSide = side => { noDrums = side === 'none'; setXfade(side === 'B' ? 1 : side === 'A' ? 0 : xfPos); };
  const flipAB = () => { if (noDrums) setSide('A'); else setXfade(xfPos < 0.5 ? 1 : 0); };
  xfSlider.addEventListener('input', () => { noDrums = false; setXfade(xfSlider.value, 0.02); });
  for (const s of [segA, segB, segN]) s.addEventListener('click', () => setSide(s.dataset.side));
  seg.addEventListener('keydown', e => {   // radio group: arrows move the choice
    const k = e.key, segs = [segA, segB, segN];
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(k) || byPointer(seg)) return;
    e.preventDefault();
    const i = Math.max(0, segs.indexOf(document.activeElement)), j = (i + (k === 'ArrowRight' || k === 'ArrowDown' ? 1 : 2)) % 3;
    setSide(segs[j].dataset.side); segs[j].focus();
  });
  drumsVol.addEventListener('input', () => { drumsDb = Number(drumsVol.value); drumsVal.textContent = drumsDb <= -40 ? 'off' : `${drumsDb} dB`; setXfade(xfPos, 0.02); });
  abBox.append(h('div', { class: 'dx-blend' }, h('span', { class: 'dx-blendlbl' }, 'Blend'), xfSlider), hearing);

  // mixer: drums (stem and transcription together), backing track, and the original for comparison
  const row = (name, sub, ...kids) => h('div', { class: 'dx-mrow' }, h('span', { class: 'dx-name' }, name, ...(sub ? [h('small', {}, sub)] : [])), ...kids);
  mixer.append(row('Drums', '', h('span', { class: 'dx-mute-sp' }), drumsVol, drumsVal));
  for (const t of tracks) {
    if (t.id === 'drums' || t.id === 'synth' || t.id === 'mix') continue;
    const vol = h('input', { type: 'range', min: -40, max: 6, step: 1, value: t.db, class: `dx-vol dx-vol-${t.id}`, 'aria-label': `${t.label} volume` });
    const mute = h('button', { type: 'button', class: `dx-mute dx-mute-${t.id}`, 'aria-pressed': String(!!t.muted), title: `Mute ${t.label.toLowerCase()}`, 'aria-label': `Mute ${t.label}` }, 'M');
    const val = h('span', { class: 'dx-db' }, `${t.db} dB`);
    const r = row(t.label, t.sub || '', mute, vol, val);
    vol.addEventListener('input', () => { engine.setVolume(t.id, Number(vol.value)); val.textContent = `${vol.value} dB`; if (noDrums) setXfade(xfPos, 0.02); });
    mute.addEventListener('click', () => {
      const m = mute.getAttribute('aria-pressed') !== 'true';
      mute.setAttribute('aria-pressed', String(m)); r.classList.toggle('muted', m); engine.setMute(t.id, m);
    });
    r.classList.toggle('muted', !!t.muted);
    mixer.append(r);
  }
  const switchBtn = (cls, label, title) => h('button', { type: 'button', class: `dx-compare ${cls}`, role: 'switch', 'aria-checked': 'false', title }, h('span', { class: 'dx-switch' }), label);
  const mixDef = tracks.find(t => t.id === 'mix');
  let comparing = false;
  const compare = switchBtn('dx-mute-mix', 'Compare with original', 'Hear the untouched original recording instead of the separated tracks');
  const setCompare = on => {
    comparing = on;
    compare.setAttribute('aria-checked', String(on)); root.dataset.compare = on ? 'on' : 'off';
    for (const e of [abBox, ...mixer.querySelectorAll('.dx-mrow:not(.dx-comparerow)')]) e.inert = on;
    engine.setMute('mix', !on);
    ramp(stemsBus.gain, on ? 0 : 1, 0.01);
    if (on && mixDef?.lazy && opts.stems.mix) engine.load([stemSrc('mix')]);   // fetch on first use
  };
  const clickBtn = switchBtn('dx-click', 'Click on the beat', 'A metronome click on every beat of the grid, louder on the downbeat');
  const setClick = on => { clickOn = on; clickBtn.setAttribute('aria-checked', String(on)); click.setHits(clickHits()); };
  clickBtn.addEventListener('click', () => setClick(!clickOn));
  const switches = h('div', { class: 'dx-mrow dx-comparerow' }, clickBtn);
  if (mixDef && opts.stems.mix) { compare.addEventListener('click', () => setCompare(!comparing)); switches.prepend(compare); }
  mixer.append(switches);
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
  setView((() => { try { return localStorage.getItem(VIEW_KEY); } catch (e) { return null; } })() || 'grid', false);

  engine.on(type => {
    if (type !== 'play' && type !== 'pause' && type !== 'ended') return;
    playBtn.innerHTML = engine.playing ? ICON_PAUSE : ICON_PLAY;
    const l = engine.playing ? 'Pause' : 'Play';
    playBtn.setAttribute('aria-label', l); playBtn.title = `${l} (Space)`;
    root.dataset.playing = engine.playing ? '1' : '';
  });
  root.addEventListener('input', e => { if (e.target.type === 'range') paint(e.target); });
  root.querySelectorAll('input[type=range]').forEach(paint);
  // Display clock: the audible position, extrapolated with performance.now() at the playback rate and pulled
  // gently (15 % per frame) toward each new reading of the audio clock, which advances in audio-callback steps.
  // A large difference (seek, loop wrap, rate change) snaps.
  let sm = null;
  const smoothPos = () => {
    const raw = engine.audiblePosition(), now = performance.now();
    if (!engine.playing) { sm = null; return raw; }
    if (!sm) { sm = { pos: raw, t: now }; return raw; }
    let p = sm.pos + (now - sm.t) / 1000 * engine.rate;
    const err = raw - p;
    p = Math.abs(err) > 0.04 * Math.max(1, engine.rate) ? raw : p + 0.15 * err;
    sm = { pos: p, t: now };
    return clamp(p, 0, engine.duration);
  };
  let raf = 0, shownPos = '', shownSeek = -1, shownSec = -1;
  const frame = () => {
    engine.checkEnded();
    const pos = smoothPos();
    active().update(pos);
    // the label, the seek bar and its spoken value change a few times a second, not every frame (each write costs a
    // style / layout / accessibility update)
    const txt = `${fmt(pos)} / ${fmt(engine.duration)}`;
    if (txt !== shownPos) { posLabel.textContent = txt; shownPos = txt; }
    if (!dragging) {
      const step = (engine.duration || 1) / 1000;
      if (Math.abs(pos - shownSeek) >= step) { seekBar.value = pos; paint(seekBar); shownSeek = pos; }
      const sec = Math.floor(pos);
      if (sec !== shownSec) { seekBar.setAttribute('aria-valuetext', fmt(sec)); shownSec = sec; }
    }
    raf = requestAnimationFrame(frame);
  };
  raf = requestAnimationFrame(frame);
  // Keyboard (see SHORTCUTS). Off while typing in a text field or a select. Space always plays / pauses, also when a
  // button has focus (its default action is cancelled), except a button reached with Tab, which Space presses.
  const onKey = e => {
    if (e.defaultPrevented || !root.isConnected) return;
    const ae = document.activeElement, tag = ae?.tagName;
    if (ae?.isContentEditable || tag === 'TEXTAREA' || tag === 'SELECT' || (tag === 'INPUT' && !/^(range|checkbox|radio|button)$/.test(ae.type))) return;
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'z' && score.history.length) { e.preventDefault(); score.undo(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (keysDlg.open) { if (e.key === '?') { e.preventDefault(); keysDlg.close(); } return; }
    if (ae?.closest?.('details[open] .menu-pop, dialog[open]')) return;   // an open menu or dialog elsewhere owns the keys
    const onRange = ae?.type === 'range';   // arrows, Home on a focused slider move the slider
    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    switch (k) {
      case ' ':
        if (kbdNav && /^(BUTTON|SUMMARY|A)$/.test(tag)) return;   // keyboard user pressing a control
        engine.toggle(); break;
      case 't': flipAB(); break;
      case 'l': setLoopOn(!loopOn); break;
      case 'f': stepSpeed(1, e.shiftKey); break;
      case 's': stepSpeed(-1, e.shiftKey); break;
      case 'm': toggleMute(); break;
      case '+': case '=': setVol(Number(masterVol.value) + VOL_STEP); break;
      case '-': case '_': setVol(Number(masterVol.value) - VOL_STEP); break;
      case '?': showShortcuts(); break;
      case '.': setFollow(!score.follow); break;
      case 'n': setView(view === 'grid' ? 'notation' : 'grid'); break;
      case '[': case ']': if (!score.loopBars) return; moveLoop(k === ']' ? 1 : -1); break;
      case 'ArrowLeft': case 'ArrowRight':
        if (onRange || e.shiftKey) return;
        if (score.loopBars) moveLoop(k === 'ArrowRight' ? 1 : -1); else seekBar1(k === 'ArrowRight' ? 1 : -1);
        break;
      case 'ArrowUp': case 'ArrowDown': if (onRange || e.shiftKey) return; sizeLoop(k === 'ArrowUp' ? 1 : -1); break;
      case '0': case 'Home': if (onRange) return; engine.seek(loopOn && loopRange ? loopRange.a : 0); break;
      case 'Escape':   // the topmost thing first: a popover, a waiting loop move, the range
        if (loopBox.classList.contains('open')) { openLoopPop(false); loopBtn.focus(); }
        else if (speedBox.classList.contains('open')) { openSpeedPop(false); speedBtn.focus(); }
        else if (moreBox.classList.contains('open')) { openMore(false); moreBtn.focus(); }
        else if (mixBox.classList.contains('open') && mixBox.contains(document.activeElement)) { openMix(false); mixBtn.focus(); }
        else if (volBox.classList.contains('open')) { openVolPop(false); volBtn.focus(); }
        else if (queued) setQueued(null);
        else if (score.loopBars) clearRange();
        else return;
        break;
      default: return;
    }
    e.preventDefault();
  };
  document.addEventListener('keydown', onKey);

  return {
    engine, synth, score, nota, setView, get view() { return view; }, waveform, loadMs, get masterDb() { return engine.volumeDb; }, setXfade, flipAB, setSide, setCompare, setSpeed, get speed() { return wantRate; }, setPitchMode, get xfade() { return xfPos; }, xfGain: xf, get drumsDb() { return drumsDb; },
    get side() { return hearing.dataset.side; }, setFollow, get follow() { return score.follow; }, openMix, barClick: (bar, shift) => onBarClick(bar, shift), get muted() { return volMuted; }, get queued() { return queued; }, setClick, click, showShortcuts,
    get hits() { return hits; }, undo: () => score.undo(),
    setGrid(cells) { score.setGrid(cells); score.setHits(hits); click.setHits(clickHits()); if (loopRange) { loopRange = score.loopRange(); applyLoop(); } },   // settings change: audio untouched
    setLoop(on) { setLoopOn(on); }, setLoopBars(bars) { score.setLoopBars(bars, true); }, loopPreset, moveLoop, sizeLoop, get loop() { return engine.loop; },
    setHits(hs) { hits = hs.slice(); score.setHits(hits); synth.setHits(hits); nota.refreshHits(); },
    destroy() { window.removeEventListener('wheel', pauseFollow); window.removeEventListener('touchmove', pauseFollow); window.removeEventListener('keydown', onScrollKey); window.removeEventListener('pointerdown', onBarPointer);
      stuckIO?.disconnect(); cancelAnimationFrame(raf); cancelAnimationFrame(rateRaf); document.removeEventListener('keydown', onKey); document.removeEventListener('pointerdown', closePops); clearTimeout(hintTimer); if (keysDlg.open) keysDlg.close(); score.destroy(); nota.destroy(); synth.destroy(); click.destroy(); engine.pause(); engine.ctx.close(); root.replaceChildren(); },
  };
}
