"""Pitch mode on the static site: "Keep pitch" time-stretches the audio tracks at speeds other than 1x, "Tape" lets pitch
follow speed. Records the engine's output in the page (AudioWorklet tap with context frame times) and checks:
- pitch: the spectral peak of a sustained part at 0.5, 0.75, 1.5, 2 and 4x stays within 1.5% of the buffer's (peak bins are coarse; the spectrum scale must match within 1%) (tape shifts it);
- sync: the stretched drum stem's onsets sit on the engine clock (which drives the playhead and the synth) within 15 ms,
  across loop wraps and a speed change mid-loop, and the synth hits keep their offset to the drums from 1x;
- 1x plays the plain sources in both modes; the toggle is remembered; worklet CPU load of 3 tracks at 4x.
Usage: .venv/bin/python tests/e2e_pitch.py [base_url]   (default http://127.0.0.1:8766/)"""
import base64, sys, time
import numpy as np
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766/"
SR = 48000   # replaced by the page's context rate
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

# count AudioBufferSourceNode starts per stem buffer (to see which path plays)
INSTRUMENT = """
window.__src = [];
const st = AudioBufferSourceNode.prototype.start;
AudioBufferSourceNode.prototype.start = function (...a) { window.__src.push({ node: this, rate: this.playbackRate.value }); return st.apply(this, a); };
"""
# tap: 2 mono channels (0: drums track, 1: second node) recorded with the context frame of the first sample; anchor log
SETUP_TAP = """async (second) => {
  const e = player.engine, ctx = e.ctx;
  if (!window.__tap) {
    const code = `class Tap extends AudioWorkletProcessor {
      constructor() { super(); this.on = false;
        this.port.onmessage = ev => { if (ev.data === 'start') { this.on = true; this.c = [[], []]; this.start = currentFrame; }
          else { this.on = false; const n = this.c[0].length * 128, out = [new Float32Array(n), new Float32Array(n)];
            for (let k = 0; k < 2; k++) this.c[k].forEach((x, i) => out[k].set(x, i * 128));
            this.port.postMessage({ start: this.start, a: out[0], b: out[1] }, [out[0].buffer, out[1].buffer]); } }; }
      process(inputs) { if (this.on) for (let k = 0; k < 2; k++) this.c[k].push(inputs[0][k] ? inputs[0][k].slice() : new Float32Array(128)); return true; } }
      registerProcessor('e2e-tap', Tap);`;
    await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([code], { type: 'text/javascript' })));
    const tap = new AudioWorkletNode(ctx, 'e2e-tap', { numberOfInputs: 1, numberOfOutputs: 1, channelCount: 2, channelCountMode: 'explicit' });
    const merge = new ChannelMergerNode(ctx, { numberOfInputs: 2 });
    merge.connect(tap); const z = new GainNode(ctx, { gain: 0 }); tap.connect(z).connect(ctx.destination);
    window.__tap = { tap, merge, inputs: [] };
    window.__anchors = [];
    e.on((type, d) => { if (type === 'reanchor') { const a = e._anchors.find(x => x.ctx === d.when); if (a) window.__anchors.push({ ctx: a.ctx, pos: a.pos, rate: a.rate }); } });
  }
  const T = window.__tap;
  for (const n of T.inputs) n.disconnect(T.merge);
  T.inputs = [e.tracks.get('drums').gain, e.tracks.get(second).gain];
  T.inputs.forEach((n, i) => n.connect(T.merge, 0, i));
}"""
START = "() => { window.__anchors = player.engine._anchors.map(a => ({ ctx: a.ctx, pos: a.pos, rate: a.rate })); window.__tap.tap.port.postMessage('start'); }"
STOP = """() => new Promise(res => { const t = window.__tap.tap;
  t.port.onmessage = ev => { const b64 = x => { const u = new Uint8Array(x.buffer); let s = ''; for (let i = 0; i < u.length; i += 32768) s += String.fromCharCode.apply(null, u.subarray(i, i + 32768)); return btoa(s); };
    res({ start: ev.data.start, a: b64(ev.data.a), b: b64(ev.data.b), anchors: window.__anchors.slice(), sr: player.engine.ctx.sampleRate }); };
  t.port.postMessage('stop'); })"""
BUF = """([id, t0, t1]) => { const b = player.engine.tracks.get(id).buffer, sr = b.sampleRate, x = b.getChannelData(0).slice(Math.max(0, Math.round(t0 * sr)), Math.round(t1 * sr));
  const u = new Uint8Array(x.buffer); let s = ''; for (let i = 0; i < u.length; i += 32768) s += String.fromCharCode.apply(null, u.subarray(i, i + 32768)); return btoa(s); }"""

f32 = lambda s: np.frombuffer(base64.b64decode(s), dtype=np.float32)

def record(pg, seconds):
    pg.evaluate(START); time.sleep(seconds)
    r = pg.evaluate(STOP)
    anchors = []
    for a in r["anchors"]:   # a restart supersedes the ones scheduled at or after it (as in AudioEngine._restartAt)
        anchors = [x for x in anchors if x["ctx"] < a["ctx"]] + [a]
    return r["start"], f32(r["a"]), f32(r["b"]), anchors

def positions(start, n, anchors):
    """song position for every recorded sample (the engine clock), NaN before the first anchor"""
    t = (start + np.arange(n)) / SR
    pos = np.full(n, np.nan)
    for i, a in enumerate(anchors):
        end = anchors[i + 1]["ctx"] if i + 1 < len(anchors) else np.inf
        m = (t >= a["ctx"]) & (t < end)
        pos[m] = a["pos"] + (t[m] - a["ctx"]) * a["rate"]
    return pos

def peak_hz(x, lo=60, hi=4000, nfft=16384, prominence=False):
    """frequency of the strongest spectral peak (Hann-windowed, averaged power, parabolic interpolation)"""
    w = np.hanning(nfft); hop = nfft // 4
    frames = [x[i:i + nfft] * w for i in range(0, len(x) - nfft + 1, hop)]
    p = np.mean([np.abs(np.fft.rfft(f)) ** 2 for f in frames], axis=0)
    f = np.fft.rfftfreq(nfft, 1 / SR)
    band = np.where((f >= lo) & (f <= hi))[0]
    k = band[np.argmax(p[band])]
    l0, l1, l2 = np.log(p[k - 1:k + 2] + 1e-20)
    d = 0.5 * (l0 - l2) / (l0 - 2 * l1 + l2)
    hz = (k + d) * SR / nfft
    return (hz, p[k] / np.median(p[band])) if prominence else hz

def pitch_ratio(x, ref, nfft=16384, bins_per_oct=1200):
    """frequency scale of x relative to ref: shift that best aligns their log-power spectra on a log-frequency axis"""
    def spec(y):
        w = np.hanning(nfft)
        return np.mean([np.abs(np.fft.rfft(y[i:i + nfft] * w)) ** 2 for i in range(0, len(y) - nfft + 1, nfft // 4)], axis=0)
    f = np.fft.rfftfreq(nfft, 1 / SR)
    g = 40 * 2 ** (np.arange(int(np.log2(8000 / 40) * bins_per_oct)) / bins_per_oct)
    def white(y):   # log spectrum minus its 1/3-octave moving average: the peaks, not the overall tilt
        l = np.interp(g, f, np.log(spec(y) + 1e-12)); k = bins_per_oct // 3
        return l - np.convolve(np.pad(l, k, mode='edge'), np.ones(2 * k + 1) / (2 * k + 1), mode='same')[k:-k]
    lx, lr = white(x), white(ref)
    best = (-np.inf, 0)
    for k in range(-int(2.2 * bins_per_oct), int(2.2 * bins_per_oct) + 1):
        a, b = (lx[k:], lr[:len(lr) - k]) if k >= 0 else (lx[:k], lr[-k:])
        c = np.dot(a, b) / len(a)
        if c > best[0]: best = (c, k)
    return 2 ** (best[1] / bins_per_oct)

def rms_env(x, win):
    """RMS over a centred window of `win` samples, at every sample"""
    c = np.concatenate([[0], np.cumsum(x.astype(np.float64) ** 2)])
    i = np.arange(len(x)); a = np.clip(i - win // 2, 0, len(x)); b = np.clip(i + win // 2, 0, len(x))
    return np.sqrt((c[b] - c[a]) / np.maximum(1, b - a))

def half_peak(env, lo, hi):
    """first index in [lo, hi) where env reaches half its maximum there"""
    w = env[lo:hi]
    return lo + int(np.argmax(w >= 0.5 * w.max()))

def drum_errors(d, exp, mask, w=0.04):
    """per hit: onset in the recording minus onset in the reference (both at half the local peak of a 2 ms RMS), ms;
    hits = rises of the reference through half its 99.5th percentile, >= 50 ms apart"""
    ed, ee = rms_env(d, int(0.002 * SR)), rms_env(exp, int(0.002 * SR))
    th = 0.5 * np.percentile(ee[mask], 99.5)
    ups = np.where((ee[1:] >= th) & (ee[:-1] < th) & mask[1:])[0]
    errs, last, n = [], -10 ** 9, int(w * SR)
    for u in ups:
        if u - last < 0.05 * SR: continue
        last = u
        if u - n < 0 or u + n > len(d) or not mask[u - n:u + n].all(): continue
        errs.append((half_peak(ed, u - n, u + n) - half_peak(ee, u - n, u + n)) / SR * 1000)
    return np.array(errs)

def synth_errors(s, start, log):
    """per synth hit (>= 60 ms after the previous one): recorded onset (half the local peak of a 1 ms RMS) minus its scheduled time, ms"""
    es, errs, prev = rms_env(s, int(0.001 * SR)), [], -1.0
    for e in sorted(log, key=lambda e: e["when"]):
        if e["when"] - prev < 0.06: prev = e["when"]; continue
        prev = e["when"]
        i = int(round(e["when"] * SR)) - start
        lo, hi = i - int(0.01 * SR), i + int(0.025 * SR)
        if lo < 0 or hi > len(s): continue
        errs.append((half_peak(es, lo, hi) - i) / SR * 1000)
    return np.array(errs)

stats = lambda e: f"median {np.median(e):+.1f} ms, |err| p90 {np.percentile(np.abs(e), 90):.1f} ms, n={len(e)}" if len(e) else "no hits"

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    ctx.add_init_script(INSTRUMENT)
    pg = ctx.new_page()
    errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("console", lambda m: m.type in ("error", "warning") and "No available adapters" not in m.text and errors.append(m.text))   # (headless WebGPU probe)
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)

    # --- toggle: default Keep pitch, remembered across reloads
    pressed = lambda: pg.evaluate("[...document.querySelectorAll('.dx-pitchmode button')].filter(b => b.getAttribute('aria-checked') === 'true').map(b => b.dataset.mode)")
    check("Keep pitch is the default", pressed() == ["keep"] and pg.evaluate("player.engine.pitchMode") == "keep", str(pressed()))
    pg.click(".dx-speedbtn"); pg.click(".dx-pitchmode [data-mode=tape]"); pg.keyboard.press("Escape")
    check("Tape switches the engine", pg.evaluate("player.engine.pitchMode") == "tape" and pressed() == ["tape"])
    pg.reload(); pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    check("the choice is remembered", pg.evaluate("player.engine.pitchMode") == "tape" and pressed() == ["tape"], str(pressed()))
    pg.click(".dx-speedbtn"); pg.click(".dx-pitchmode [data-mode=keep]"); pg.keyboard.press("Escape")
    check("Keep pitch switches back", pg.evaluate("player.engine.pitchMode") == "keep")
    pg.evaluate(SETUP_TAP, "no_drums")
    SR = pg.evaluate("player.engine.ctx.sampleRate")
    dur = pg.evaluate("player.engine.duration")

    # --- pitch: the most sustained 3 s of the backing track in the first 60 s (one stable spectral peak)
    W = 3.0
    ref_all = f32(pg.evaluate(BUF, ["no_drums", 0, min(60, dur)]))
    best = None
    for t0 in np.arange(2, min(60, dur) - W, 1.0):
        seg = ref_all[int(t0 * SR):int((t0 + W) * SR)]
        if np.sqrt(np.mean(seg ** 2)) < 0.01: continue
        (pa, prom), p0, p1 = peak_hz(seg, prominence=True), peak_hz(seg[:len(seg) // 2]), peak_hz(seg[len(seg) // 2:])
        if abs(p0 - p1) / pa < 0.002 and (best is None or prom > best[2]):   # same peak in both halves; the most prominent one
            best = (t0, pa, prom)
    check("found a sustained part in the backing track", best is not None, str(best))
    a0, f_ref = float(best[0]), best[1]
    print(f"     section {a0:.1f}-{a0 + W:.1f} s, buffer peak {f_ref:.2f} Hz")
    ref_sec = ref_all[int(a0 * SR):int((a0 + W) * SR)]
    pg.evaluate(f"player.engine.setLoop({{ a: {a0}, b: {a0 + W} }}); player.engine.seek({a0})")
    pg.evaluate("player.engine.play()")
    first = True
    for mode, rates in (("keep", [0.5, 0.75, 1, 1.5, 2, 4]), ("tape", [0.5, 2])):
        pg.evaluate(f"player.setPitchMode('{mode}')")
        for r in rates:
            t0 = time.time(); pg.evaluate(f"player.setSpeed({r})")
            if first:   # first speed change: the stretchers are created (the tracks play tape-style meanwhile)
                pg.wait_for_function("[...player.engine.tracks.values()].filter(t => t.buffer).every(t => t.st && t.st.node)", timeout=10000)
                print(f"INFO  stretchers ready {1000 * (time.time() - t0):.0f} ms after the first speed change")
                first = False
            time.sleep(0.9)
            start, _, x, anchors = record(pg, max(2.0, W / r) + 0.3)
            pos = positions(start, len(x), anchors)
            x = x[~np.isnan(pos)]
            ratio = pitch_ratio(x, ref_sec)
            if mode == "keep":
                f = peak_hz(x)
                check(f"keep pitch {r}x: spectral peak within 1.5% and spectrum scale within 1% of the buffer's", abs(f / f_ref - 1) < 0.015 and abs(ratio - 1) < 0.01,
                      f"{f:.2f} Hz vs {f_ref:.2f} ({100 * (f / f_ref - 1):+.2f}%); spectrum scale {ratio:.4f}")
            else:
                check(f"tape {r}x: pitch follows speed", abs(ratio / r - 1) < 0.01, f"spectrum scale {ratio:.4f}")
    pg.evaluate("player.engine.pause(); player.setPitchMode('keep'); player.setSpeed(1)")

    # --- 1x: plain sources in both modes; other speeds in keep mode: no stem sources
    stem_starts = "(() => { const bufs = new Set([...player.engine.tracks.values()].map(t => t.buffer).filter(Boolean)); return window.__src.filter(r => bufs.has(r.node.buffer)).map(r => r.rate); })()"
    pg.evaluate("window.__src.length = 0; player.engine.seek(10); player.engine.play()"); time.sleep(0.4)
    check("1x in keep mode plays the sources", len(pg.evaluate(stem_starts)) >= 2, str(pg.evaluate(stem_starts)))
    pg.evaluate("window.__src.length = 0; player.setSpeed(0.5)"); time.sleep(0.5)
    check("0.5x in keep mode starts no stem sources", pg.evaluate(stem_starts) == [], str(pg.evaluate(stem_starts)))
    pg.evaluate("window.__src.length = 0; player.setSpeed(1)"); time.sleep(0.3)
    check("back at 1x the sources play again", len(pg.evaluate(stem_starts)) >= 2 and all(abs(r - 1) < 1e-9 for r in pg.evaluate(stem_starts)))
    pg.evaluate("player.engine.pause()")

    # --- sync: drum stem onsets on the engine clock (reference: the stem buffer read at the clock's position), and
    # the synth's offset to the drums compared with 1x
    pg.evaluate(SETUP_TAP, "synth")
    pg.evaluate("player.setLoopBars([10, 11])")
    la, lb = pg.evaluate("[player.loop.a, player.loop.b]")
    drum_ref = f32(pg.evaluate(BUF, ["drums", 0, lb + 1]))
    def drum_expected(pos):
        return np.interp(np.nan_to_num(pos, nan=0.0) * SR, np.arange(len(drum_ref)), drum_ref) * ~np.isnan(pos)
    def sync(start, d, s, anchors, log, t_from=-np.inf, t_to=np.inf):
        pos = positions(start, len(d), anchors)
        t = (start + np.arange(len(d))) / SR
        m = ~np.isnan(pos) & (t >= t_from) & (t < t_to)
        return drum_errors(d, drum_expected(pos), m), synth_errors(s, start, [e for e in log if t_from <= e["when"] < t_to])
    def rec_sync(seconds):
        pg.evaluate("player.synth.log = []")
        start, d, s, anchors = record(pg, seconds)
        return start, d, s, anchors, pg.evaluate("player.synth.log")
    pg.evaluate(f"player.engine.seek({la})")
    pg.evaluate("player.setSpeed(1); player.engine.play()"); time.sleep(0.6)
    ed, es = sync(*rec_sync(3.0))
    base = np.median(ed) - np.median(es)
    check("1x (sources): drum stem on the clock", len(ed) > 5 and abs(np.median(ed)) < 2, f"drums {stats(ed)}; synth {stats(es)}")
    for r in [0.5, 0.75, 1.5, 2, 4]:
        pg.evaluate(f"player.setSpeed({r})"); time.sleep(0.8)
        rec = rec_sync(max(2.5, 2.2 * (lb - la) / r))
        wraps = sum(1 for a in rec[3] if abs(a["pos"] - la) < 1e-9)
        ed, es = sync(*rec)
        check(f"keep pitch {r}x: drum stem on the clock within 15 ms ({wraps} wraps)", len(ed) > 5 and abs(np.median(ed)) < 10 and np.percentile(np.abs(ed), 90) < 15, stats(ed))
        check(f"keep pitch {r}x: synth hits vs drum stem as at 1x, within 15 ms", len(es) > 3 and abs(np.median(ed) - np.median(es) - base) < 15,
              f"{np.median(ed) - np.median(es):+.1f} ms vs {base:+.1f} at 1x (synth on its schedule: {stats(es)})")
    # speed change mid-loop: 1.5x -> 0.75x while recording; the 2.5 s after the change
    pg.evaluate("player.setSpeed(1.5)"); time.sleep(0.8)
    pg.evaluate("player.synth.log = []"); pg.evaluate(START); time.sleep(1.0)
    t_change = pg.evaluate("(player.setSpeed(0.75), player.engine.ctx.currentTime)")
    time.sleep(3.5)
    r = pg.evaluate(STOP)
    anchors = []
    for a in r["anchors"]: anchors = [x for x in anchors if x["ctx"] < a["ctx"]] + [a]
    ed, es = sync(r["start"], f32(r["a"]), f32(r["b"]), anchors, pg.evaluate("player.synth.log"), t_change, t_change + 2.5)
    check("speed change mid-loop (1.5x -> 0.75x): drum stem on the clock after the change", len(ed) > 3 and abs(np.median(ed)) < 10 and np.percentile(np.abs(ed), 90) < 15, stats(ed))
    pg.evaluate("player.engine.pause(); player.setSpeed(1)")

    # --- CPU: 3 stretchers (drums, backing, original) at 4x, rendered offline; load = render time / audio time
    load = pg.evaluate("""async () => {
      const { default: create } = await import('./vendor/signalsmith-stretch/SignalsmithStretch.mjs');
      const e = player.engine, sr = e.ctx.sampleRate, T = 20;
      const run = async (n, active = true) => {
        const oc = new OfflineAudioContext(2, T * sr, sr);
        for (const id of ['drums', 'no_drums', 'drums'].slice(0, n)) {
          const node = await create(oc), b = e.tracks.get(id).buffer, ms = e.stretchBlockMs[id];
          if (ms && id === 'drums') await node.configure({ blockMs: ms, intervalMs: ms / 4 });
          await node.addBuffers([b.getChannelData(0).slice(0, Math.min(b.length, 90 * sr)), b.getChannelData(Math.min(1, b.numberOfChannels - 1)).slice(0, Math.min(b.length, 90 * sr))]);
          await node.schedule({ active, input: 1, rate: 4, output: 0, outputTime: 0 });
          node.connect(oc.destination);
        }
        const t0 = performance.now(); await oc.startRendering(); return (performance.now() - t0) / 1000 / T;
      };
      const base = await run(0);
      return { one: await run(1) - base, three: await run(3) - base, idle: await run(3, false) - base };
    }""")
    print(f"INFO  worklet load at 4x: 1 track {100 * load['one']:.1f}% of a core, 3 tracks {100 * load['three']:.1f}%")
    check("3 stretchers at 4x use well under one core", load["three"] < 0.5, f"{100 * load['three']:.1f}%")
    check("idle stretchers (1x, Tape) cost next to nothing", load["idle"] < 0.02, f"{100 * load['idle']:.1f}% for 3")
    check("no page errors or warnings", not errors, str(errors[:3]))
    b.close()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
