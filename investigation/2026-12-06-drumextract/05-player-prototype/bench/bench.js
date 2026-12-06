// Benchmarks driven by bench_run.py through Playwright. Not part of the player.
const sleep = ms => new Promise(r => setTimeout(r, ms));
let ctx = null;
const held = [];  // keeps decoded buffers alive for the memory measurement

window.bench = {
  async init(sampleRate) {
    ctx = sampleRate ? new AudioContext({ sampleRate }) : new AudioContext();
    await ctx.resume();
    return { sampleRate: ctx.sampleRate, baseLatency: ctx.baseLatency, outputLatency: ctx.outputLatency, state: ctx.state };
  },

  async fetchOnly(url) {
    const t0 = performance.now();
    const ab = await (await fetch(url)).arrayBuffer();
    held.push(ab);
    return { bytes: ab.byteLength, fetchMs: performance.now() - t0 };
  },

  // decode from an already fetched buffer (so we time decoding alone)
  async decode(url, keep) {
    const ab = await (await fetch(url)).arrayBuffer();
    const bytes = ab.byteLength;
    const t0 = performance.now();
    const buf = await ctx.decodeAudioData(ab);
    const decodeMs = performance.now() - t0;
    if (keep) held.push(buf);
    // first sample above 0.5 = position of the marker click written at exactly 1.000 s
    const x = buf.getChannelData(0);
    let first = -1;
    for (let i = 0; i < x.length; i++) if (Math.abs(x[i]) > 0.5) { first = i; break; }
    return { bytes, decodeMs, duration: buf.duration, sampleRate: buf.sampleRate, channels: buf.numberOfChannels,
             pcmMB: buf.length * buf.numberOfChannels * 4 / 1e6, markerSec: first / buf.sampleRate };
  },

  dropHeld() { held.length = 0; if (window.gc) { gc(); gc(); } },

  peaksMs(url) {  // time to compute 200 peaks/s from a decoded buffer (waveform-in-browser cost)
    return (async () => {
      const buf = await ctx.decodeAudioData(await (await fetch(url)).arrayBuffer());
      const t0 = performance.now();
      const per = Math.round(buf.sampleRate / 200), n = Math.ceil(buf.length / per);
      const mn = new Float32Array(n), mx = new Float32Array(n);
      const chans = [...Array(buf.numberOfChannels)].map((_, c) => buf.getChannelData(c));
      for (let p = 0; p < n; p++) {
        let lo = 0, hi = 0;
        for (const x of chans) for (let i = p * per, e = Math.min(buf.length, i + per); i < e; i++) { const v = x[i]; if (v < lo) lo = v; else if (v > hi) hi = v; }
        mn[p] = lo; mx[p] = hi;
      }
      return { ms: performance.now() - t0, peaks: n };
    })();
  },

  async _detector(nch) {
    const src = `class Det extends AudioWorkletProcessor{constructor(){super();this.last=new Array(${nch}).fill(-1e12);}
      process(inputs){const inp=inputs[0];for(let c=0;c<inp.length;c++){const x=inp[c];for(let i=0;i<x.length;i++){
      const f=currentFrame+i;if(Math.abs(x[i])>0.3&&f-this.last[c]>0.2*sampleRate){this.last[c]=f;this.port.postMessage([c,f]);}}}return true;}}
      registerProcessor('det',Det);`;
    await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([src], { type: 'application/javascript' })));
    const det = new AudioWorkletNode(ctx, 'det', { numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1],
                                                    channelCount: nch, channelCountMode: 'explicit', channelInterpretation: 'discrete' });
    const clicks = [];
    det.port.onmessage = e => clicks.push(e.data);
    const sink = new GainNode(ctx, { gain: 0 });
    det.connect(sink).connect(ctx.destination);
    const merger = new ChannelMergerNode(ctx, { numberOfInputs: nch });
    merger.connect(det);
    return { merger, clicks };
  },

  // N <audio> elements -> MediaElementAudioSourceNode -> one channel each; click frames in ctx time.
  async driftMedia({ url, n = 3, rate = 1, seconds = 180, seeks = 5, seekTo = null }) {
    const { merger, clicks } = await this._detector(n);
    const els = [];
    for (let k = 0; k < n; k++) {
      const a = new Audio(); a.src = `${url}?el=${k}`; a.preload = 'auto'; a.preservesPitch = true;
      a.playbackRate = rate;
      await new Promise((res, rej) => { a.oncanplaythrough = res; a.onerror = rej; });
      new MediaElementAudioSourceNode(ctx, { mediaElement: a }).connect(merger, 0, k);
      els.push(a);
    }
    const t0 = ctx.currentTime;
    els.forEach(a => a.play());
    const samples = [];  // element clocks as JS sees them
    const ctxStart = ctx.currentTime;
    const end = performance.now() + seconds * 1000;
    while (performance.now() < end) {
      await sleep(1000);
      samples.push({ ctx: ctx.currentTime, el: els.map(a => a.currentTime) });
    }
    const seekLog = [];
    const positions = seekTo || [...Array(seeks)].map((_, s) => 10 + 23.3 * s);
    for (const pos of positions) {   // seek phase: all elements to the same position, 8 s each
      const tSeek = ctx.currentTime;
      els.forEach(a => { a.currentTime = pos; });
      await Promise.all(els.map(a => new Promise(r => a.addEventListener('seeked', r, { once: true }))));
      seekLog.push({ pos, ctxSeek: tSeek, ctxSeeked: ctx.currentTime });
      await sleep(8000);
    }
    els.forEach(a => a.pause());
    return { sampleRate: ctx.sampleRate, rate, ctxStart: t0, samples, clicks: clicks.slice(), seekLog };
  },

  // control: N AudioBufferSourceNodes started at the same ctx time
  async driftBuffer({ url, n = 3, rate = 1, seconds = 180 }) {
    const { merger, clicks } = await this._detector(n);
    const buf = await ctx.decodeAudioData(await (await fetch(url)).arrayBuffer());
    const t0 = ctx.currentTime + 0.1;
    const srcs = [];
    for (let k = 0; k < n; k++) {
      const s = new AudioBufferSourceNode(ctx, { buffer: buf, playbackRate: rate });
      s.connect(merger, 0, k); s.start(t0, 0); srcs.push(s);
    }
    await sleep(seconds * 1000);
    srcs.forEach(s => s.stop());
    return { sampleRate: ctx.sampleRate, rate, ctxStart: t0, clicks: clicks.slice() };
  },
};
