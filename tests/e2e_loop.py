"""Loop playback on the static site: sample-accurate, gapless wraps on every track, speed changes while looping,
bar-range selection by mouse drag, long-press on touch, L / Esc; presets, edge handles across rows, [ / ], drag auto-scroll,
a click on the shaded band to stop looping the bars.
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
  const pre = this.pre || 0, rate = this.playbackRate.value; window.__src.push({ node: this, when: when + pre, offset: offset + pre * rate, rate, stops: [] }); this.__rec = window.__src[window.__src.length - 1];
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
    # the checks below read the AudioBufferSourceNodes, which play speeds other than 1x only in Tape mode
    # (Keep pitch, the default, plays them through time-stretchers: tests/e2e_pitch.py)
    ctx.add_init_script("localStorage.setItem('drumextract.pitchMode', 'tape')")
    pg = ctx.new_page()
    errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)

    # --- loop one bar, play through several wraps
    pg.evaluate("player.setLoopBars([10, 10])")
    lp = pg.evaluate("player.loop"); a, bb = lp["a"], lp["b"]
    cells = pg.evaluate("[player.score.cells.find(c => c.bar === 10).t, player.score.cells.find(c => c.bar === 11).t]")
    check("selecting bars sets the loop to their time range", abs(a - cells[0]) < 1e-9 and abs(bb - cells[1]) < 1e-9, f"{lp} vs {cells}")
    check("selecting bars turns looping on", pg.evaluate("player.loop !== null") and pg.get_attribute(".dx-loopoff", "aria-checked") == "false", pg.text_content(".dx-loop"))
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
    # the engine schedules wraps only 60 ms ahead here, less than the synth's lookahead: the synth must not run past the loop end
    pg.evaluate("player.engine.loopLookahead = 0.06; window.__src.length = 0; player.synth.log = []; player.setSpeed(4)")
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
    pg.evaluate("player.setSpeed(1); player.engine.loopLookahead = 0.25")

    # --- Esc stops looping the bars (like the label's x: loop off, as before the range); L loops the whole song
    pg.click("#job-title"); pg.keyboard.press("Escape"); time.sleep(0.1)
    check("Esc stops looping the bars (loop back off)", pg.evaluate("player.score.loopBars") is None and pg.evaluate("player.loop") is None, str(pg.evaluate("player.loop")))
    pg.keyboard.press("l"); time.sleep(0.1)
    check("L loops the whole song", pg.evaluate("player.loop && player.loop.a === 0 && Math.abs(player.loop.b - player.engine.duration) < 1e-9"), str(pg.evaluate("player.loop")))
    pg.evaluate("player.engine.seek(player.engine.duration - 1)"); time.sleep(1.6)
    p = pg.evaluate("player.engine.position")
    check("whole-song loop wraps from the end to the start", pg.evaluate("player.engine.playing") and 0 < p < 1.0, f"{p:.2f}")
    pg.keyboard.press("l"); time.sleep(0.1)
    check("L turns looping off", pg.evaluate("player.loop") is None and pg.get_attribute(".dx-loopoff", "aria-checked") == "true")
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
    check("the band explains itself on hover", pg.evaluate("document.querySelector('.dx-loophead title').textContent").startswith("Click to stop looping"))
    xb, yb = pt(6); pg.mouse.click(xb, yb); time.sleep(0.1)
    check("a click on the band stops looping the bars (back to the whole song: Loop was on)", pg.evaluate("player.score.loopBars") is None
          and pg.evaluate("player.loop && player.loop.a === 0"), str(pg.evaluate("player.loop")))
    pg.mouse.move(x0, y0); pg.mouse.down(); pg.mouse.move(x1, y1, steps=6); pg.mouse.up(); time.sleep(0.2)
    xb, yb = pt(6); pg.mouse.move(xb, yb); pg.mouse.down(); pg.mouse.move(xb + 6, yb, steps=3); pg.mouse.up(); time.sleep(0.1)
    check("a press on the band that moves more than 4 px is a drag, not a click", pg.evaluate("player.score.loopBars") is not None, str(pg.evaluate("player.score.loopBars")))
    pg.evaluate("player.score.clearLoop()")
    in_bar = lambda bar: pg.evaluate(f"(() => {{ const p = player.engine.position, C = player.score.cells; return p >= C.find(c => c.bar === {bar}).t && p < C.find(c => c.bar === {bar + 1}).t; }})()")
    xa, ya = pt(3); pg.mouse.click(xa, ya); time.sleep(0.1)
    check("a plain click on a bar number still seeks", in_bar(3), f"{pg.evaluate('player.engine.position'):.2f}")

    # --- presets: n bars from the bar under the playhead (from the range start while the playhead is inside it)
    bars = lambda: pg.evaluate("player.score.loopBars")
    loop_matches = lambda: pg.evaluate("""(() => { const r = player.score.loopRange(); return !!r && player.loop && player.loop.a === r.a && player.loop.b === r.b; })()""")
    pg.evaluate("player.engine.seek(player.score.cells.find(c => c.bar === 6).t + 0.01)"); time.sleep(0.1)
    pg.click(".dx-preset[data-bars='4']"); time.sleep(0.2)
    check("preset 4: four bars from the playhead's bar", bars() == [6, 9] and loop_matches(), str(bars()))
    check("preset 4: looping", pg.evaluate("player.loop !== null"))
    check("preset 4: its radio is checked", pg.get_attribute(".dx-preset[data-bars='4']", "aria-checked") == "true")
    lbl = lambda: pg.evaluate("document.querySelector('.dx-looplabel').classList.contains('off') ? null : document.querySelector('.dx-lllong').textContent")
    b1 = pg.evaluate("player.score.bar1")
    check("the transport labels the range", lbl() == f"Looping bars {6 - b1 + 1}–{9 - b1 + 1}", str(lbl()))
    pg.click(".dx-preset[data-bars='2']"); time.sleep(0.2)
    check("preset 2 with the playhead inside the range keeps its start", bars() == [6, 7] and loop_matches(), str(bars()))
    pg.click(".dx-preset[data-bars='8']"); time.sleep(0.2)
    check("preset 8", bars() == [6, 13] and loop_matches(), str(bars()))
    pg.click(".dx-preset[data-bars='1']"); time.sleep(0.2)
    check("preset 1", bars() == [6, 6] and loop_matches(), str(bars()))

    # --- [ and ] (and the arrow keys) move the range by one bar (paused: at once; playing: see the queue test)
    pg.evaluate("player.engine.pause()")
    pg.click(".dx-preset[data-bars='4']"); time.sleep(0.2)
    pg.keyboard.press("]"); time.sleep(0.15)
    check("] moves the range one bar later", bars() == [7, 10] and loop_matches(), str(bars()))
    check("... and the playhead follows into it", in_bar(7) or pg.evaluate("(() => { const r = player.loop, p = player.engine.position; return p >= r.a && p < r.b; })()"))
    pg.keyboard.press("]"); time.sleep(0.15)
    check("] again", bars() == [8, 11], str(bars()))
    pg.keyboard.press("["); time.sleep(0.15)
    check("[ moves it back", bars() == [7, 10], str(bars()))
    pg.keyboard.press("ArrowLeft"); time.sleep(0.15)
    check("← moves it back too", bars() == [6, 9], str(bars()))
    for _ in range(12): pg.keyboard.press("ArrowLeft"); time.sleep(0.03)
    first = pg.evaluate("player.score.barNums[0]"); check("it stops at the start of the song", bars()[0] == first, str(bars()))
    pg.fill(".dx-lla", str(6 - b1 + 1)); pg.press(".dx-lla", "Enter"); pg.fill(".dx-llb", str(9 - b1 + 1)); pg.press(".dx-llb", "Enter"); time.sleep(0.15)
    pg.click(".dx-llnext"); time.sleep(0.15)
    check("the label's › button moves it one bar later", bars() == [7, 10], str(bars()))
    pg.fill(".dx-lla", str(5 - b1 + 1)); pg.press(".dx-lla", "Enter"); pg.fill(".dx-llb", str(8 - b1 + 1)); pg.press(".dx-llb", "Enter"); time.sleep(0.15)
    check("typing bar numbers into the label sets the range", bars() == [5, 8], str(bars()))

    # --- handles: drag the end edge across a row boundary, then out to a 12-bar range; drag the start edge up a row
    pg.evaluate("player.setLoopBars([5, 6])"); time.sleep(0.1)
    row_of = lambda bar: pg.evaluate(f"player.score.rows.findIndex(r => r.bars.some(b => b.bar === {bar}))")
    pg.evaluate(f"(() => {{ const r = player.score.rows[{row_of(5)}].svg.getBoundingClientRect(); window.scrollBy(0, r.top - 110); }})()"); time.sleep(0.3)
    handle = lambda edge: pg.evaluate(f"""(() => {{ const r = document.querySelector('.dx-handle-{edge} .dx-handle-hit').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()""")
    line = lambda bar, edge: pg.evaluate(f"""(() => {{ const s = player.score; for (const row of s.rows) for (const b of row.bars) if (b.bar === {bar}) {{
        const r = row.svg.getBoundingClientRect(); return [r.left + ('{edge}' === 'a' ? b.x0 : b.x1), r.top + s.head / 2]; }} }})()""")
    def drag(frm, to, steps=12):
        pg.mouse.move(*frm); pg.mouse.down()
        for k in range(1, steps + 1): pg.mouse.move(frm[0] + (to[0] - frm[0]) * k / steps, frm[1] + (to[1] - frm[1]) * k / steps); time.sleep(0.01)
        pg.mouse.up(); time.sleep(0.15)
    check("handles sit on both edges", pg.evaluate("document.querySelectorAll('.dx-handle-a').length === 1 && document.querySelectorAll('.dx-handle-b').length === 1"))
    check("handles show a resize cursor", pg.evaluate("getComputedStyle(document.querySelector('.dx-handle-b .dx-handle-hit')).cursor") == "ew-resize")
    check("bar 6 and bar 9 are on different rows", row_of(6) != row_of(9), f"{row_of(6)} vs {row_of(9)}")
    p0 = pg.evaluate("player.engine.position")
    x, y = line(9, "b"); drag(handle("b"), (x - 6, y + 3))
    check("dragging the end handle across a row boundary snaps to the bar line", bars() == [5, 9] and loop_matches(), str(bars()))
    check("a handle drag does not seek", abs(pg.evaluate("player.engine.position") - p0) < 0.05 or pg.evaluate("(() => { const r = player.loop, p = player.engine.position; return p >= r.a && p < r.b; })()"))
    x, y = line(16, "b"); drag(handle("b"), (x + 5, y + 40))   # released in the grid below the strip: the row still counts
    check("the end handle extends the range to 12 bars over several rows", bars() == [5, 16] and loop_matches(), str(bars()))
    check("12-bar range is labelled", lbl() == f"Looping bars {5 - b1 + 1}–{16 - b1 + 1}", str(lbl()))
    check("the range is shaded on every row it covers", pg.evaluate("document.querySelectorAll('.dx-loophead').length") == len({row_of(k) for k in range(5, 17)}))
    x, y = line(2, "a"); drag(handle("a"), (x + 4, y))
    check("dragging the start handle up a row", bars() == [2, 16], str(bars()))
    x, y = line(18, "a"); drag(handle("a"), (x, y))
    check("the start handle cannot pass the end", bars() == [16, 16], str(bars()))

    # --- dragging past the bottom edge scrolls the page so the range can grow beyond what is visible
    pg.evaluate("player.setLoopBars([5, 6])"); time.sleep(0.1)
    pg.evaluate(f"(() => {{ const r = player.score.rows[{row_of(5)}].svg.getBoundingClientRect(); window.scrollBy(0, r.top - 110); }})()"); time.sleep(0.3)
    y0 = pg.evaluate("scrollY")
    hx, hy = handle("b"); pg.mouse.move(hx, hy); pg.mouse.down(); pg.mouse.move(hx, 880, steps=10); time.sleep(1.2); pg.mouse.up(); time.sleep(0.2)
    check("holding a handle at the bottom edge scrolls and keeps extending", pg.evaluate("scrollY") > y0 + 200 and bars()[1] >= 20, f"scroll {y0} -> {pg.evaluate('scrollY')}, {bars()}")
    check("no page errors", not errors, "; ".join(errors))
    ctx.close()

    # --- touch: long-press a bar number, then drag
    ctx = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=2)
    pg = ctx.new_page(); errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    pg.evaluate("player.score.container.scrollIntoView({block: 'start'}); player.score.container.scrollTop = 0"); time.sleep(0.3)
    # bars 1 and 2 both on screen (one bar per row here; a drag into the bottom edge zone would scroll on)
    pg.evaluate("(() => { const s = player.score, row = s.rows.find(r => r.bars.some(b => b.bar === 1)); window.scrollBy(0, row.svg.getBoundingClientRect().top - 10); })()"); time.sleep(0.3)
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
    check("touch: a short tap on a bar number loops from it", pg.evaluate("player.score.loopBars") == [1, 2] and in_bar(1), str(pg.evaluate("player.score.loopBars")))
    check("touch: the first loop shows the edge tip", pg.evaluate("document.querySelector('.dx-loophint').textContent") == "Tip: drag the edges to change the loop")
    pg.evaluate("player.score.clearLoop(); player.setLoop(false)"); time.sleep(0.3)
    # one bar per row here: a long-press drag held at the bottom edge scrolls the score and keeps selecting
    pg.evaluate("(() => { const s = player.score, row = s.rows.find(r => r.bars.some(b => b.bar === 1)); window.scrollBy(0, row.svg.getBoundingClientRect().top - 10); })()"); time.sleep(0.3)
    y_before = pg.evaluate("scrollY")
    box = pg.evaluate("(() => { const r = player.score.container.getBoundingClientRect(); return [r.top, Math.min(r.bottom, innerHeight)]; })()")
    x0, y0 = pt(1); yb = min(box[1], pg.evaluate("document.querySelector('.dx-transport').getBoundingClientRect().top")) - 10
    touch("touchStart", x0, y0); time.sleep(0.7)
    for k in range(1, 11): touch("touchMove", x0, y0 + (yb - y0) * k / 10); time.sleep(0.03)
    for k in range(20): touch("touchMove", x0 + (k % 2), yb); time.sleep(0.05)
    touch("touchEnd", x0, yb); time.sleep(0.2)
    lb = pg.evaluate("player.score.loopBars")
    check("touch: dragging to the bottom edge scrolls on and selects past the visible bars", lb and lb[0] == 1 and lb[1] >= 6 and pg.evaluate("scrollY") > y_before + 200, f"{lb}, scroll {y_before} -> {pg.evaluate('scrollY')}")
    # handles: 32 px touch targets that drag at once (no long-press)
    pg.evaluate("player.setLoopBars([3, 3])"); time.sleep(0.1)
    pg.evaluate("(() => { const s = player.score, row = s.rows.find(r => r.bars.some(b => b.bar === 3)); window.scrollBy(0, row.svg.getBoundingClientRect().top - 20); })()"); time.sleep(0.3)
    hb = pg.evaluate("(() => { const r = document.querySelector('.dx-handle-b .dx-handle-hit').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2, r.width, r.height]; })()")
    check("touch: handles are at least 32 px", hb[2] >= 32 and hb[3] >= 32, str(hb[2:]))
    xe, ye = pg.evaluate("(() => { const s = player.score; for (const row of s.rows) for (const b of row.bars) if (b.bar === 4) { const r = row.svg.getBoundingClientRect(); return [r.left + b.x1 - 4, r.top + s.head / 2]; } })()")
    touch("touchStart", hb[0], hb[1]); time.sleep(0.05)
    for k in range(1, 11): touch("touchMove", hb[0] + (xe - hb[0]) * k / 10, hb[1] + (ye - hb[1]) * k / 10); time.sleep(0.03)
    touch("touchEnd", xe, ye); time.sleep(0.2)
    check("touch: dragging the end handle onto the next row", pg.evaluate("player.score.loopBars") == [3, 4], str(pg.evaluate("player.score.loopBars")))
    # presets in the Loop popover, label above the bottom bar
    pg.tap(".dx-loop"); time.sleep(0.2)
    check("touch: Loop opens the presets popover", pg.is_visible(".dx-preset[data-bars='4']"))
    sz = pg.evaluate("(() => { const r = document.querySelector('.dx-preset').getBoundingClientRect(); return [r.width, r.height]; })()")
    check("touch: preset buttons are at least 32 px", sz[0] >= 32 and sz[1] >= 32, str(sz))
    pg.tap(".dx-preset[data-bars='4']"); time.sleep(0.3)
    lb = pg.evaluate("player.score.loopBars")
    check("touch: a preset sets a 4-bar range and closes the popover", lb and pg.evaluate(f"player.score.barNums.indexOf({lb[1]}) - player.score.barNums.indexOf({lb[0]})") == 3 and not pg.is_visible(".dx-preset[data-bars='4']"), str(lb))
    lr = pg.evaluate("(() => { const r = document.querySelector('.dx-looplabel').getBoundingClientRect(), t = document.querySelector('.dx-transport').getBoundingClientRect(); return [r.left, r.right, r.bottom, t.top, innerWidth]; })()")
    check("touch: the label sits above the bottom bar, on screen", lr[0] >= 0 and lr[1] <= lr[4] and lr[2] <= lr[3], str(lr))
    pg.tap(".dx-llnext"); time.sleep(0.2)
    lb2 = pg.evaluate("player.score.loopBars")
    check("touch: › moves the range one bar later", lb2 == [lb[0] + 1, lb[1] + 1], f"{lb} -> {lb2}")
    pg.tap(".dx-llclear"); time.sleep(0.2)
    check("touch: × stops looping the bars", pg.evaluate("player.score.loopBars") is None and pg.evaluate("player.loop") is None and pg.evaluate("document.querySelector('.dx-looplabel').classList.contains('off')"))
    check("touch: no page errors", not errors, "; ".join(errors))
    b.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
