"""Keyboard shortcuts, queued loop moves, layout stability and playhead smoothness on the static site.
Usage: .venv/bin/python tests/e2e_keys.py [base_url]   (default http://127.0.0.1:8796/)
Run at normal priority (nice is fine, `taskpolicy -b` throttles the page's timers and skews the timing checks)."""
import statistics, sys, time
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8796/"
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

INSTRUMENT = """
window.__src = [];
const st = AudioBufferSourceNode.prototype.start, sp = AudioBufferSourceNode.prototype.stop;
AudioBufferSourceNode.prototype.start = function (when = 0, offset = 0, ...r) {
  const pre = this.pre || 0, rate = this.playbackRate.value; window.__src.push({ node: this, when: when + pre, offset: offset + pre * rate, rate, stops: [] }); this.__rec = window.__src[window.__src.length - 1];
  return st.call(this, when, offset, ...r); };
AudioBufferSourceNode.prototype.stop = function (when = 0) { this.__rec?.stops.push(when); return sp.call(this, when); };
"""
STEMS = """() => { const ids = new Map([...player.engine.tracks.values()].filter(t => t.buffer).map(t => [t.buffer, t.id]));
  return window.__src.filter(r => ids.has(r.node.buffer)).map(r => ({ id: ids.get(r.node.buffer), when: r.when, offset: r.offset, rate: r.rate,
    stop: r.stops.length ? r.stops[r.stops.length - 1] : null })); }"""
# positions of every control in the transport, relative to the transport box (the range label's insides excluded: it is
# the element that changes)
BOXES = """() => { const t = document.querySelector('.dx-transport'), T = t.getBoundingClientRect();
  return [...t.querySelectorAll('button, input, output, label, .dx-pos, .dx-seg, .dx-presetrow, .dx-looplabel')]
    .filter(e => !e.closest('.dx-looplabel') || e.classList.contains('dx-looplabel'))
    .filter(e => e.offsetParent !== null && getComputedStyle(e).visibility !== 'hidden' || e.classList.contains('dx-looplabel'))
    .map(e => { const r = e.getBoundingClientRect(); return [e.className || e.tagName, +(r.left - T.left).toFixed(2), +(r.top - T.top).toFixed(2), +r.width.toFixed(2), +r.height.toFixed(2)]; })
    .concat([['transport', 0, 0, +T.width.toFixed(2), +T.height.toFixed(2)]]); }"""

def moved(a, b, skip=()):
    out = []
    for x, y in zip(a, b):
        if x[0] in skip or any(s in str(x[0]) for s in skip):
            continue
        if any(abs(p - q) > 0.5 for p, q in zip(x[1:], y[1:])):
            out.append((x, y))
    return out if len(a) == len(b) else [("count", len(a), len(b))]

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    ctx.add_init_script(INSTRUMENT)
    pg = ctx.new_page()
    errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    ev = pg.evaluate
    key = lambda k: (pg.keyboard.press(k), time.sleep(0.12))

    # --- Space after a mouse click on a button plays (the button is not pressed again)
    pg.click(".dx-seg-b"); key("Space")
    check("Space after clicking a button plays, and does not re-press it", ev("player.engine.playing") and ev("player.side") == "B", str([ev("player.engine.playing"), ev("player.side")]))
    key("t"); check("T: real drums ↔ transcription", ev("player.side") == "A")
    key("t"); key("t")
    pg.click(".dx-seg-n"); time.sleep(0.15); check("No drums: drums and transcription silent", ev("player.side") == "none" and ev("[player.xfGain.drums.gain.value, player.xfGain.synth.gain.value]") == [0, 0], str(ev("[player.side, player.xfGain.drums.gain.value, player.xfGain.synth.gain.value]")))
    key("t"); check("T from No drums goes to the real drums", ev("player.side") == "A")
    key("Space"); check("Space pauses", not ev("player.engine.playing"))
    # speed
    speeds = []
    for k in ["f", "f", "s", "s", "s"]: key(k); speeds.append(ev("player.speed"))
    check("F / S step by 0.05×", speeds == [1.05, 1.1, 1.05, 1, 0.95], str(speeds))
    check("... with a brief readout", pg.text_content(".dx-speedtoast") == "0.95×" and ev("document.querySelector('.dx-speedtoast').classList.contains('on')"))
    time.sleep(1.1); check("... that goes away", not ev("document.querySelector('.dx-speedtoast').classList.contains('on')"))
    ev("player.setSpeed(0.873)"); key("f"); a = ev("player.speed"); ev("player.setSpeed(0.873)"); key("s"); b2 = ev("player.speed")
    check("off-grid speeds snap to the 0.05 grid", (a, b2) == (0.9, 0.85), str((a, b2)))
    pg.keyboard.down("Shift"); key("F"); pg.keyboard.up("Shift")
    check("Shift+F steps by 0.25× (on the 0.25 grid: 0.85 -> 1.00)", ev("player.speed") == 1.0, str(ev("player.speed")))
    pg.keyboard.down("Shift"); key("F"); pg.keyboard.up("Shift")
    check("... and again to 1.25", ev("player.speed") == 1.25, str(ev("player.speed")))
    ev("player.setSpeed(1)")
    for _ in range(5): pg.keyboard.down("f"); time.sleep(0.04)   # a held key: repeated keydowns (repeat = true)
    pg.keyboard.up("f")
    check("holding F repeats: 5 keydowns, 1.25×", ev("player.speed") == 1.25, str(ev("player.speed")))
    ev("player.setSpeed(0.35)"); key("s"); key("s"); key("s"); check("S stops at 0.25×", ev("player.speed") == 0.25, str(ev("player.speed")))
    ev("player.setSpeed(3.9)"); key("f"); key("f"); check("F stops at 4×", ev("player.speed") == 4, str(ev("player.speed")))
    check("the slider thumb follows", abs(float(ev("document.querySelector('.dx-speed').value")) - 1) < 1e-3, ev("document.querySelector('.dx-speed').value"))
    pg.click(".dx-speedbtn"); pg.click(".dx-speedreset"); pg.keyboard.press("Escape"); time.sleep(0.1)
    check("1× in the speed popover resets the speed", ev("player.speed") == 1, str(ev("player.speed")))
    # volume
    db0 = ev("player.masterDb"); key("m"); m1 = ev("player.muted"); key("m")
    check("M mutes and unmutes", m1 and not ev("player.muted"))
    key("+"); key("+"); up = ev("player.masterDb"); key("-"); key("-")
    check("+ / - change the volume by 3 dB", up == min(6, db0 + 6) and ev("player.masterDb") == db0, f"{db0} -> {up} -> {ev('player.masterDb')}")
    # loop
    key("l"); check("L loops the whole song", ev("player.loop && player.loop.a === 0"))
    key("l"); check("L turns looping off", ev("player.loop") is None)
    nb = lambda: ev("player.score.loopBars ? player.score.barNums.indexOf(player.score.loopBars[1]) - player.score.barNums.indexOf(player.score.loopBars[0]) + 1 : 0")
    ev("player.engine.seek(player.score.cells.find(c => c.bar === 10).t + 0.1)")
    lens = []
    for k in ["ArrowUp", "ArrowUp", "ArrowUp", "ArrowUp", "ArrowUp", "ArrowDown"]: key(k); lens.append(nb())
    check("↑ / ↓ cycle the loop length through 1, 2, 4, 8 (paused: at once)", lens == [1, 2, 4, 8, 8, 4], str(lens))
    check("... keeping the start bar", ev("player.score.loopBars[0]") == 10, str(ev("player.score.loopBars")))
    ev("player.engine.seek(player.loop.a + 1)"); key("0")
    check("0 goes back to the loop start", abs(ev("player.engine.position") - ev("player.loop.a")) < 1e-6)
    ev("player.engine.seek(player.loop.a + 1)"); key("Home")
    check("Home too", abs(ev("player.engine.position") - ev("player.loop.a")) < 1e-6)
    key("Escape"); check("Esc stops looping the bars", ev("player.score.loopBars") is None and ev("player.loop") is None)
    ev("player.engine.seek(player.score.cells.find(c => c.bar === 20).t + 0.5)"); key("ArrowLeft")
    check("← without a loop: to the start of the bar", abs(ev("player.engine.position") - ev("player.score.cells.find(c => c.bar === 20).t")) < 1e-6)
    key("ArrowLeft"); check("← again: the bar before", abs(ev("player.engine.position") - ev("player.score.cells.find(c => c.bar === 19).t")) < 1e-6)
    key("ArrowRight"); check("→: the next bar", abs(ev("player.engine.position") - ev("player.score.cells.find(c => c.bar === 20).t")) < 1e-6)
    key("0"); check("0 without a loop: the start of the song", ev("player.engine.position") == 0)
    # help
    key("?"); check("? opens the shortcuts list", ev("document.querySelector('.dx-keys').open"))
    check("... listing every shortcut", ev("document.querySelectorAll('.dx-keys dt').length") >= 12)
    key("?"); check("? closes it", not ev("document.querySelector('.dx-keys').open"))
    key("?"); key("Escape"); check("Esc closes it", not ev("document.querySelector('.dx-keys').open"))
    pg.click(".dx-morebtn"); pg.click(".dx-moreitem"); time.sleep(0.1); check("⋯ > Keyboard shortcuts opens it", ev("document.querySelector('.dx-keys').open")); key("Escape")
    check("the ⋯ menu also offers the grid and the export", [x.strip() for x in ev("[...document.querySelectorAll('.dx-moreitem')].map(b => b.textContent)")][1:] == ["Fix grid…", "Export…"])
    # not while typing
    ev("player.setLoopBars([10, 13])"); pg.click(".dx-lla"); side = ev("player.side"); key("t"); key("l")
    check("no shortcuts while typing in a field", ev("player.side") == side and ev("player.loop") is not None)
    pg.click("#job-title")
    # discoverable: tooltips and keycaps
    check("tooltips name the keys", "(Space)" in pg.get_attribute(".dx-play", "title") and "S slower" in pg.get_attribute(".dx-speed", "title")
          and "(M)" in pg.get_attribute(".dx-volbtn", "title") and "(.)" in pg.get_attribute(".dx-follow", "title"))
    check("keycaps in the transport on a wide screen", pg.locator(".dx-transport .dx-kc").first.is_visible())
    # the switch-song menu offers the shortcuts too (the way in on a phone)
    pg.click("#songmenu summary"); pg.click("#shortcuts-item"); time.sleep(0.1)
    check("the Switch song menu opens the shortcuts", ev("document.querySelector('.dx-keys').open")); key("Escape")
    # Ctrl+Z undoes the last edit
    n0 = ev("player.hits.length"); ev("player.score.toggle(200, 'TT')"); pg.keyboard.press("Control+z"); time.sleep(0.1)
    check("Ctrl+Z undoes the last edit", ev("player.hits.length") == n0, str([n0, ev("player.hits.length")]))
    time.sleep(0.6)

    # --- queued loop moves: → while a range plays waits for the end of the pass, then wraps into the range one bar later
    ev("player.setLoopBars([10, 11])"); C = lambda bar: ev(f"player.score.cells.find(c => c.bar === {bar}).t")
    a0, b0, a1, b1 = C(10), C(12), C(11), C(13)
    ev(f"player.engine.seek({a0} + 0.05)"); ev("player.engine.play()"); time.sleep(0.4)
    while ev("player.engine.position") > (a0 + b0) / 2 or ev("player.engine.position") < a0 + 0.3: time.sleep(0.05)
    t_press = ev("player.engine.ctx.currentTime")
    key("ArrowRight")
    check("→ while playing queues the range one bar later", ev("player.queued") == [11, 12] and abs(ev("player.loop.a") - a0) < 1e-9, str(ev("player.queued")))
    check("... drawn as an outline in the score", ev("document.querySelectorAll('.dx-loopnext').length") >= 1)
    check("... and named in the label", "→ next" in ev("document.querySelector('.dx-lllong').textContent"), ev("document.querySelector('.dx-lllong').textContent"))
    t_end = time.time() + (b0 - a0) + 1
    while ev("player.queued") is not None and time.time() < t_end: time.sleep(0.05)
    time.sleep(0.3)
    log = ev(STEMS)
    played = lambda r: r["stop"] is None or r["stop"] > r["when"]   # sources cancelled before they start never sound
    new = [r for r in log if abs(r["offset"] - a1) < 1e-9 and played(r)]
    back = [r for r in log if abs(r["offset"] - a0) < 1e-9 and played(r) and r["when"] > t_press]
    check("the wrap goes to the new range's start, not back to the old one", new and not back, f"{len(new)} new, {len(back)} back")
    if new:
        when = new[0]["when"]
        check("every stem switches at the same context time", len({round(r["when"], 9) for r in new}) == 1 and len(new) >= 2, str([r["when"] for r in new]))
        outgoing = [r for r in log if r["when"] < when and r["stop"] is not None and abs(r["stop"] - when) < 1e-9]
        lands = [r["offset"] + (when - r["when"]) * r["rate"] for r in outgoing]
        check("the outgoing sources stop exactly then, at the old loop's end", outgoing and all(abs(x - b0) < 1e-6 for x in lands), f"{lands} vs {b0}")
    check("the loop is now the new range", abs(ev("player.loop.a") - a1) < 1e-9 and abs(ev("player.loop.b") - b1) < 1e-9 and ev("player.score.loopBars") == [11, 12])
    p = ev("player.engine.position"); check("playback continues inside it", a1 <= p < b1, f"{p:.2f}")
    key("ArrowRight"); key("ArrowRight"); check("presses add up: → → queues two bars later", ev("player.queued") == [13, 14], str(ev("player.queued")))
    key("ArrowLeft"); check("the opposite key adjusts it", ev("player.queued") == [12, 13], str(ev("player.queued")))
    key("Escape"); check("Esc cancels the queue (the loop stays)", ev("player.queued") is None and ev("player.score.loopBars") == [11, 12])
    key("ArrowUp"); check("↑ while playing queues a longer loop", ev("player.queued") == [11, 14] and ev("player.score.loopBars") == [11, 12], str(ev("player.queued")))
    t_end = time.time() + (b1 - a1) + 1
    while ev("player.queued") is not None and time.time() < t_end: time.sleep(0.05)
    check("... applied at the end of the pass", ev("player.score.loopBars") == [11, 14], str(ev("player.score.loopBars")))
    pg.click(".dx-preset[data-bars='2']"); time.sleep(0.1)
    check("a preset applies at once", ev("player.score.loopBars") == [11, 12] and ev("player.queued") is None, str(ev("player.score.loopBars")))

    # --- playhead: moved with a transform every frame, smooth
    ev("player.score.clearLoop(); player.setLoop(false); player.engine.seek(30)"); time.sleep(0.5)
    xs = ev("""() => new Promise(res => { const out = [], t0 = performance.now();
      const f = () => { const s = player.score, row = s.rows[s.cellRow[Math.max(0, s._cur)]];
        out.push([s.cellRow[Math.max(0, s._cur)], s.phX, performance.now()]);
        if (performance.now() - t0 < 5000) requestAnimationFrame(f); else res(out); };
      requestAnimationFrame(f); })""")
    d = [(y[1] - x[1]) / ((y[2] - x[2]) / (1000 / 60)) for x, y in zip(xs, xs[1:]) if x[0] == y[0] and x[1] is not None and y[1] is not None and y[1] > 0 and x[1] > 0]
    d = [v for v in d if v > -1]   # drop the row change
    mean, sd = statistics.mean(d), statistics.pstdev(d)
    stalls = sum(1 for p_, q_ in zip(d, d[1:]) if abs(p_) < 1e-6 and q_ > 1.5 * mean)
    print(f"INFO playhead: {len(xs)} frames, {mean:.3f} px per 60 Hz frame, sd {sd:.3f} ({100 * sd / mean:.1f} %), {stalls} stalls followed by a double step")
    check("playhead: one HTML element over the score, moved with translate3d", ev("document.querySelectorAll('.dx-playhead').length") == 1
          and ev("document.querySelector('.dx-playhead').tagName") == "DIV" and "translate3d" in ev("document.querySelector('.dx-playhead').style.transform"))
    check("playhead steps are even (sd < 15 % of the mean, no stall + double step)", sd < 0.15 * mean and stalls == 0, f"sd {sd:.3f}, mean {mean:.3f}, {stalls} stalls")
    check("no grey cell highlight", ev("document.querySelectorAll('.dx-hl').length") == 0)
    ev("player.engine.pause()")

    # --- offset: the music slides under bar lines that stay put
    pg.click("#fixgrid-btn")
    bars_x = lambda: ev("player.score.rows.slice(1, 6).map(r => r.bars.map(b => +b.x0.toFixed(2)))")
    bx0, hits0 = bars_x(), ev("[...document.querySelectorAll('.dx-row')].slice(1, 4).map(r => r.querySelectorAll('.dx-hit').length)")
    sy = ev("scrollY"); pg.click("#s-nudge\\+"); time.sleep(0.1)
    check("offset + : bar lines keep their x positions", bars_x() == bx0)
    check("... the rows keep their bars", ev("player.score.rows.slice(1, 6).map(r => r.bars.length)") == [len(x) for x in bx0])
    check("... the page does not scroll", abs(ev("scrollY") - sy) < 1)
    check("... with a short ghost of the hits' old place", ev("document.querySelectorAll('.dx-ghost').length") >= 1)
    time.sleep(0.4); check("... gone after 300 ms", ev("document.querySelectorAll('.dx-ghost').length") == 0)
    pg.click("#s-nudge-"); time.sleep(0.1)
    check("the offset reads in ms", pg.input_value("#s-nudge") == "0")
    check("no page errors", not errors, "; ".join(errors))
    ctx.close()

    # --- layout stability: no transport control moves when a state changes, at 1440, 768 and 390
    for w, h_, extra in [(1440, 900, {}), (768, 1024, {}), (390, 844, dict(is_mobile=True, has_touch=True))]:
        ctx = b.new_context(viewport={"width": w, "height": h_}, **extra)
        pg = ctx.new_page(); errors = []; pg.on("pageerror", lambda e: errors.append(str(e))); ev = pg.evaluate
        pg.goto(BASE + "?prefetch=0#demo/delay-rock")
        pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
        base = ev(BOXES)
        steps = [("loop on", "player.setLoop(true)"), ("loop off", "player.setLoop(false)"), ("range set", "player.setLoopBars([9, 12])"),
                 ("queued", "player.engine.play().then(() => player.moveLoop(1))"), ("range cleared", "player.score.clearLoop(); player.setLoop(false)"),
                 ("playing", "player.engine.play()"), ("paused", "player.engine.pause()"), ("follow off", "document.querySelector('.dx-follow').click()"),
                 ("speed 0.75", "player.setSpeed(0.75)"), ("speed 1.5", "player.setSpeed(1.5)"), ("speed 1", "player.setSpeed(1)"),
                 ("muted", "player.engine.setMasterVolume(-60)"), ("transcription", "player.setSide('B')"), ("no drums", "player.setSide('none')")]
        bad = []
        for name, js in steps:
            ev(js); time.sleep(0.15)
            m = moved(base, ev(BOXES), skip=("dx-looplabel",))
            if m: bad.append((name, m[:2]))
        check(f"{w}px: no transport control moves when loop, range, play, follow, speed, mute or A/B change", not bad, str(bad)[:600])
        if w > 700:   # sticky: nothing jumps when the block sticks
            before = ev(BOXES); ev("window.scrollTo(0, 900)"); time.sleep(0.3)
            stuck = ev("document.querySelector('.dx-transport').classList.contains('stuck')")
            top = ev("document.querySelector('.dx-transport').getBoundingClientRect().top")
            check(f"{w}px: the transport sticks to the top, with its shadow", stuck and abs(top) < 1, f"top {top}")
            check(f"{w}px: nothing in it moves when it sticks", not moved(before, ev(BOXES), skip=("dx-looplabel",)), str(moved(before, ev(BOXES))[:2]))
            check(f"{w}px: one page scroll (no nested score scroller)", ev("getComputedStyle(player.score.container).overflowY") == "visible")
        else:
            check(f"{w}px: no keycaps on a phone", not pg.locator(".dx-transport .dx-kc").first.is_visible())
            check(f"{w}px: the transport is fixed to the bottom", ev("getComputedStyle(document.querySelector('.dx-transport')).position") == "fixed")
        check(f"{w}px: no page errors", not errors, "; ".join(errors))
        ctx.close()
    b.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
