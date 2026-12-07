"""Loop playback on the static site: sample-accurate, gapless wraps on every track, speed changes while looping,
bar-range selection by mouse drag, long-press on touch, L / Esc.
Usage: .venv/bin/python tests/e2e_loop.py [base_url]   (default http://127.0.0.1:8766/)"""
import sys, time
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766/"
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

# log every AudioBufferSourceNode start/stop with its context times
INSTRUMENT = """
window.__src = [];
const st = AudioBufferSourceNode.prototype.start, sp = AudioBufferSourceNode.prototype.stop;
AudioBufferSourceNode.prototype.start = function (when = 0, offset = 0, ...r) {
  window.__src.push({ node: this, when, offset, rate: this.playbackRate.value, stops: [] }); this.__rec = window.__src[window.__src.length - 1];
  return st.call(this, when, offset, ...r); };
AudioBufferSourceNode.prototype.stop = function (when = 0) { this.__rec?.stops.push(when); return sp.call(this, when); };
"""
# stem sources only (not the synth voices' noise buffers): [{id, when, offset, rate, stop}]
STEMS = """() => { const ids = new Map([...player.engine.tracks.values()].filter(t => t.buffer).map(t => [t.buffer, t.id]));
  return window.__src.filter(r => ids.has(r.node.buffer)).map(r => ({ id: ids.get(r.node.buffer), when: r.when, offset: r.offset, rate: r.rate,
    stop: r.stops.length ? r.stops[r.stops.length - 1] : null })); }"""

def wraps(log, a):
    """context times of the restarts at the loop start, per track"""
    out = {}
    for r in log:
        if abs(r["offset"] - a) < 1e-9: out.setdefault(r["id"], []).append(r["when"])
    return out

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    ctx.add_init_script(INSTRUMENT)
    pg = ctx.new_page()
    errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)

    # --- loop one bar, play through several wraps
    pg.evaluate("player.setLoopBars([10, 10])")
    lp = pg.evaluate("player.loop"); a, bb = lp["a"], lp["b"]
    cells = pg.evaluate("[player.score.cells.find(c => c.bar === 10).t, player.score.cells.find(c => c.bar === 11).t]")
    check("selecting bars sets the loop to their time range", abs(a - cells[0]) < 1e-9 and abs(bb - cells[1]) < 1e-9, f"{lp} vs {cells}")
    check("selecting bars turns looping on", pg.get_attribute(".dx-loop", "aria-pressed") == "true", pg.text_content(".dx-loop"))
    pg.evaluate("window.__src.length = 0; player.synth.log = []")
    pg.click(".dx-play")
    pos = []
    for _ in range(55): pos.append(pg.evaluate("player.engine.position")); time.sleep(0.1)
    check("position stays inside the loop", all(a - 1e-6 <= p <= bb + 1e-6 for p in pos[5:]), f"[{min(pos):.3f}, {max(pos):.3f}] vs [{a:.3f}, {bb:.3f}]")
    log = pg.evaluate(STEMS)
    w = wraps(log, a)
    ids = sorted(w)
    check("every stem restarts at the loop start", len(ids) >= 2 and all(len(w[i]) >= 2 for i in ids), str({i: len(v) for i, v in w.items()}))
    check("all stems wrap at the same context times", len({tuple(round(x, 9) for x in w[i]) for i in ids}) == 1, str(w))
    W = w[ids[0]]
    gaps = [y - x for x, y in zip(W, W[1:])]
    check("wraps are exactly one loop length apart", all(abs(g - (bb - a)) < 1e-6 for g in gaps), f"{gaps} vs {bb - a:.6f}")
    # gapless: the source that was playing when a wrap happens is stopped exactly at the wrap time
    seamless = all(any(r["id"] == i and r["when"] < t and r["stop"] is not None and abs(r["stop"] - t) < 1e-9 for r in log) for i in ids for t in W[1:])
    check("the outgoing source stops exactly when the new one starts", seamless)
    slog = pg.evaluate("player.synth.log")
    nloop = pg.evaluate(f"player.hits.filter(h => h.t >= {a} && h.t < {bb}).length")
    per_pass = [sum(1 for e in slog if t <= e["when"] < t + (bb - a) - 1e-9) for t in W[:-1]]
    check("transcription plays the loop's hits on every pass", nloop > 0 and all(n == nloop for n in per_pass), f"{per_pass} vs {nloop}")
    on_clock = all(abs(e["when"] - (t + (e["t"] - a))) < 1e-6 for t in W for e in slog if t <= e["when"] < t + (bb - a) - 1e-9)
    check("transcription hits sit on the wrapped clock", on_clock)

    # --- speed change while looping
    pg.evaluate("window.__src.length = 0; player.setSpeed(0.75)")
    time.sleep(0.3)
    pos = []
    for _ in range(70): pos.append(pg.evaluate("player.engine.position")); time.sleep(0.1)
    check("0.75x while looping: position stays inside the loop", all(a - 1e-6 <= p <= bb + 1e-6 for p in pos), f"[{min(pos):.3f}, {max(pos):.3f}]")
    log = pg.evaluate(STEMS)
    w = wraps(log, a); W = w.get(ids[0], [])
    gaps = [y - x for x, y in zip(W, W[1:])]
    check("0.75x while looping: wraps one loop length / 0.75 apart, at 0.75x", len(W) >= 2 and all(abs(g - (bb - a) / 0.75) < 1e-6 for g in gaps)
          and all(abs(r["rate"] - 0.75) < 1e-6 for r in log if abs(r["offset"] - a) < 1e-9), f"{gaps}")
    check("0.75x while looping: stems stay aligned", len({tuple(round(x, 9) for x in w[i]) for i in ids}) == 1)
    # --- 4x (top of the range) while looping: wraps, stem alignment and synth hits on the same clock
    pg.evaluate("window.__src.length = 0; player.synth.log = []; player.setSpeed(4)")
    time.sleep(0.3)
    pos = []
    for _ in range(30): pos.append(pg.evaluate("player.engine.position")); time.sleep(0.1)
    check("4x while looping: position stays inside the loop", all(a - 1e-6 <= p <= bb + 1e-6 for p in pos), f"[{min(pos):.3f}, {max(pos):.3f}]")
    log = pg.evaluate(STEMS)
    w = wraps(log, a); W = w.get(ids[0], [])
    gaps = [y - x for x, y in zip(W, W[1:])]
    check("4x while looping: wraps one loop length / 4 apart, at 4x", len(W) >= 3 and all(abs(g - (bb - a) / 4) < 1e-6 for g in gaps)
          and all(abs(r["rate"] - 4) < 1e-6 for r in log if abs(r["offset"] - a) < 1e-9), f"{len(W)} wraps, {gaps[:3]}")
    check("4x while looping: stems stay aligned", len({tuple(round(x, 9) for x in w[i]) for i in ids}) == 1)
    slog = [e for e in pg.evaluate("player.synth.log") if W and e["when"] >= W[0] - 1e-9]
    def expected(e):
        start = max(x for x in W if x <= e["when"] + 1e-9)
        return start + (e["t"] - a) / 4
    off = [abs(e["when"] - expected(e)) for e in slog]
    check("4x while looping: synth hits land on the stems' clock", len(slog) >= 4 and max(off) < 1e-6, f"{len(slog)} hits, max off {max(off) if off else None}")
    pg.evaluate("player.setSpeed(1)")

    # --- whole song: wraps from the end to 0; Esc clears the range, L toggles looping
    pg.click("#job-title"); pg.keyboard.press("Escape"); time.sleep(0.1)
    check("Esc clears the bar range (loop stays on, whole song)", pg.evaluate("player.score.loopBars") is None
          and pg.evaluate("player.loop && player.loop.a === 0 && Math.abs(player.loop.b - player.engine.duration) < 1e-9"), str(pg.evaluate("player.loop")))
    pg.evaluate("player.engine.seek(player.engine.duration - 1)"); time.sleep(1.6)
    p = pg.evaluate("player.engine.position")
    check("whole-song loop wraps from the end to the start", pg.evaluate("player.engine.playing") and 0 < p < 1.0, f"{p:.2f}")
    pg.keyboard.press("l"); time.sleep(0.1)
    check("L turns looping off", pg.evaluate("player.loop") is None and pg.get_attribute(".dx-loop", "aria-pressed") == "false")
    pg.keyboard.press("l"); time.sleep(0.1)
    check("L turns it back on", pg.evaluate("player.loop") is not None)
    pg.click(".dx-play")

    # --- mouse: drag across bar numbers selects a range; click in the empty header area clears it
    pg.evaluate("player.score.container.scrollTop = 0"); time.sleep(0.2)
    pt = lambda bar: pg.evaluate(f"""(() => {{ const s = player.score; for (const row of s.rows) for (const b of row.bars) if (b.bar === {bar}) {{
        const r = row.svg.getBoundingClientRect(); return [r.left + (b.x0 + b.x1) / 2, r.top + 6]; }} }})()""")
    x0, y0 = pt(5); x1, y1 = pt(7)
    pg.mouse.move(x0, y0); pg.mouse.down(); pg.mouse.move((x0 + x1) / 2, y1, steps=4); pg.mouse.move(x1, y1, steps=4); pg.mouse.up(); time.sleep(0.2)
    check("dragging across bar numbers selects the bars", pg.evaluate("player.score.loopBars") == [5, 7], str(pg.evaluate("player.score.loopBars")))
    check("the range is shaded in the score", pg.evaluate("document.querySelectorAll('.dx-loophead').length") >= 1)
    check("loop follows the selection", abs(pg.evaluate("player.loop.a") - pg.evaluate("player.score.cells.find(c => c.bar === 5).t")) < 1e-9)
    pg.keyboard.down("Shift"); xs, ys = pt(9); pg.mouse.click(xs, ys); pg.keyboard.up("Shift"); time.sleep(0.1)
    check("shift-click extends the range", pg.evaluate("player.score.loopBars") == [5, 9], str(pg.evaluate("player.score.loopBars")))
    lx = pg.evaluate("(() => { const r = player.score.rows[0].svg.getBoundingClientRect(); return [r.left + 10, r.top + 6]; })()")
    pg.mouse.click(*lx); time.sleep(0.1)
    check("click on the empty bar-number area clears the range", pg.evaluate("player.score.loopBars") is None)
    in_bar = lambda bar: pg.evaluate(f"(() => {{ const p = player.engine.position, C = player.score.cells; return p >= C.find(c => c.bar === {bar}).t && p < C.find(c => c.bar === {bar + 1}).t; }})()")
    xa, ya = pt(3); pg.mouse.click(xa, ya); time.sleep(0.1)
    check("a plain click on a bar number still seeks", in_bar(3), f"{pg.evaluate('player.engine.position'):.2f}")
    check("no page errors", not errors, "; ".join(errors))
    ctx.close()

    # --- touch: long-press a bar number, then drag
    ctx = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=2)
    pg = ctx.new_page(); errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    pg.evaluate("player.score.container.scrollIntoView({block: 'start'}); player.score.container.scrollTop = 0"); time.sleep(0.3)
    x0, y0 = pt(1); x1, y1 = pt(2)
    cdp = ctx.new_cdp_session(pg)
    touch = lambda typ, x, y: cdp.send("Input.dispatchTouchEvent", {"type": typ, "touchPoints": [] if typ == "touchEnd" else [{"x": x, "y": y}]})
    touch("touchStart", x0, y0); time.sleep(0.7)
    for k in range(1, 9): touch("touchMove", x0 + (x1 - x0) * k / 8, y0 + (y1 - y0) * k / 8); time.sleep(0.03)
    touch("touchEnd", x1, y1); time.sleep(0.2)
    check("touch: long-press and drag selects bars", pg.evaluate("player.score.loopBars") == [1, 2], str(pg.evaluate("player.score.loopBars")))
    check("touch: looping is on", pg.evaluate("player.loop") is not None)
    pg.evaluate("player.score.clearLoop()"); time.sleep(0.5)
    xs, ys = pt(1); touch("touchStart", xs, ys); time.sleep(0.1); touch("touchEnd", xs, ys); time.sleep(0.3)
    check("touch: a short tap on a bar number seeks, no selection", pg.evaluate("player.score.loopBars") is None and in_bar(1), f"{pg.evaluate('player.engine.position'):.2f}")
    check("touch: no page errors", not errors, "; ".join(errors))
    b.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
