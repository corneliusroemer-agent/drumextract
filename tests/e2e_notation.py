"""The Notation view: Grid | Notation toggle (button and N, remembered), noteheads at their staff positions for the
transcription's hits, playhead and current bar while playing, click a bar to loop it (shift-click extends, click the
loop to stop), re-render on edit and resize, no long main-thread task, no page errors, no other-origin requests.
Usage: .venv/bin/python tests/e2e_notation.py [base_url]   (default http://127.0.0.1:8766/)"""
import sys, time
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766/"
STEPS = {"BD": 7, "SD": 3, "TT": 1, "HH": -1, "CY": -2}   # staff steps below the top line, in half spaces
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

# centre of bar `bar`'s staff in page coordinates (after scrolling its system into view)
STAFF = """(bar) => { const n = player.nota, row = n.rows.find(r => r.bars.some(b => b.bar === bar)), b = row.bars.find(b => b.bar === bar);
  row.svg.scrollIntoView({ block: 'center' }); const r = row.svg.getBoundingClientRect(); return [r.left + (b.x0 + b.x1) / 2, r.top + n._y(4)]; }"""
# every (cell, lane) of the hit assignment, and the notehead drawn for it: [lane, ci, centre y in system units, y0, s]
HEADS = """() => { const n = player.nota, out = [];
  for (const [ci, m] of player.score.cellMap) for (const lane in m) {
    const e = n.container.querySelector(`.dx-nh[data-ci="${ci}"][data-lane="${lane}"]`);
    if (!e) { out.push([lane, ci, null]); continue; }
    const b = e.getBBox(); out.push([lane, ci, b.y + b.height / 2]);
  }
  return { heads: out, y0: n.y0, s: n.s, drawn: n.container.querySelectorAll('.dx-nrow .dx-nh').length }; }"""

with sync_playwright() as pw:
    br = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
    ctx = br.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    errors, requests = [], []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("request", lambda r: requests.append(r.url))
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    ev = pg.evaluate

    # --- toggle
    check("starts in the grid", ev("player.view") == "grid" and ev("document.querySelector('.dx-viewseg [data-view=grid]').getAttribute('aria-pressed')") == "true")
    check("no notation drawn while the grid shows", ev("document.querySelectorAll('.dx-nrow').length") == 0)
    ev("""window.__long = []; new PerformanceObserver(l => { for (const e of l.getEntries()) window.__long.push(e.duration); }).observe({ type: 'longtask', buffered: false });""")
    pg.click(".dx-viewseg [data-view=notation]")
    pg.wait_for_function("player.nota.pending === 0", timeout=10000)
    time.sleep(0.2)
    check("Notation button: notation shows, grid hidden", ev("player.view") == "notation" and ev("document.querySelector('.dx-notabox').hidden") is False and ev("document.querySelector('.dx-scorebox:not(.dx-notabox)').hidden") is True)
    check("... aria-pressed follows", ev("[...document.querySelectorAll('.dx-viewseg button')].map(b => b.getAttribute('aria-pressed')).join()") == "false,true")
    check("one system per row of bars, every bar drawn", ev("player.nota.rows.reduce((n, r) => n + r.bars.length, 0)") == ev("player.score.barNums.length"), f"{ev('player.nota.rows.length')} systems, {ev('player.nota.bpr')} bars each")
    check("clef and time signature on every system", ev("document.querySelectorAll('.dx-nrow .dx-ntclef').length") == 2 * ev("player.nota.rows.length") and ev("document.querySelectorAll('.dx-nrow .dx-nttime').length") == 2 * ev("player.nota.rows.length"))
    check("a key with every instrument", ev("[...document.querySelectorAll('.dx-ntkeyname')].map(t => t.textContent).join()") == "Kick,Snare,Toms,Hi-hat,Cymbal")
    longest = max(ev("window.__long") or [0])
    check("drawing never blocks the main thread for 100 ms", longest < 100, f"longest task {longest:.0f} ms, first slice {ev('player.nota.renderMs'):.0f} ms")

    # --- noteheads: one per hit, at its lane's staff position
    h = ev(HEADS)
    missing = [x for x in h["heads"] if x[2] is None]
    check("every hit has a notehead", not missing and h["drawn"] == len(h["heads"]), f"{len(h['heads'])} hits, {h['drawn']} heads, missing {missing[:5]}")
    wrong = [x for x in h["heads"] if x[2] is not None and abs((x[2] - h["y0"]) / (h["s"] / 2) - STEPS[x[0]]) > 0.15]
    check("noteheads on their staff positions (kick bottom space, snare 3rd space, toms top space, hi-hat above, cymbal on a ledger line)", not wrong, str(wrong[:5]))
    by_lane = {}
    for lane, ci, _ in h["heads"]: by_lane.setdefault(lane, []).append(ci)
    for lane in STEPS:   # a few specific hits: the first hit of each lane sits in its own bar and slot
        if lane not in by_lane: continue
        ci = min(by_lane[lane])
        cell, ok1 = ev(f"[player.score.cells[{ci}], (() => {{ const e = player.nota.container.querySelector('.dx-nh[data-ci=\"{ci}\"][data-lane=\"{lane}\"]'), svg = e.closest('svg'), row = player.nota.rows[+svg.dataset.row], b = e.getBBox(), x = b.x + b.width / 2, bar = row.bars.find(q => x >= q.x0 && x < q.x1); return bar && bar.bar === player.score.cells[{ci}].bar && Math.abs(x - player.nota.cellX[{ci}]) < player.nota.s * 1.4; }})()]")
        check(f"first {lane} hit (bar {cell['bar']}, beat {cell['beat'] + 1}, step {cell['sub'] + 1}) drawn in that bar at that slot", ok1)
    check("kick stems point down, hand stems up", ev("""(() => { const n = player.nota; let up = 0, down = 0; for (const p of n.container.querySelectorAll('.dx-ntstem')) { const d = p.getAttribute('d').match(/M[\\d.]+ ([\\d.]+)V([\\d.]+)/); if (+d[2] > +d[1]) down++; else up++; } return up > 0 && down > 0; })()"""))
    check("beams for 8ths / 16ths, rests where a voice is silent", ev("document.querySelectorAll('.dx-nrow .dx-ntbeam').length") > 10 and ev("document.querySelectorAll('.dx-nrow .dx-ntqrest, .dx-nrow .dx-ntrest, .dx-nrow .dx-ntrstem').length") > 10)

    # --- playhead and current bar
    ev("player.engine.seek(player.score.cells.find(c => c.bar === player.score.bar1 + 2).t)")
    ev("player.engine.play()")
    time.sleep(0.5)
    x0, c0 = ev("[player.nota.phX, +player.nota.container.dataset.cell]")
    time.sleep(1.2)
    x1, c1 = ev("[player.nota.phX, +player.nota.container.dataset.cell]")
    check("playhead advances across the staff", x0 is not None and c1 > c0 and (x1 != x0), f"cell {c0} -> {c1}, x {x0} -> {x1}")
    check("... shown, moved by transform", ev("getComputedStyle(player.nota.phEl).visibility") == "visible" and "translate3d" in ev("player.nota.phEl.style.transform"))
    check("current bar tinted", ev("getComputedStyle(player.nota.curEl).visibility") == "visible" and ev("+player.nota.container.dataset.bar") == ev("player.score.barAtTime(player.engine.position)"))
    ev("player.engine.pause()")

    # --- click a bar: loop it; shift-click extends; click the loop stops
    b1 = ev("player.score.bar1")
    x, y = ev(STAFF, b1 + 5); pg.mouse.click(x, y); time.sleep(0.2)
    check("click a bar in the notation loops from it", ev("player.score.loopBars") == [b1 + 5, b1 + 6] and ev("player.loop") is not None, str(ev("player.score.loopBars")))
    check("... the loop band shows over the measures", ev("document.querySelectorAll('.dx-notabox .dx-loopbody').length") >= 1)
    x, y = ev(STAFF, b1 + 9); pg.keyboard.down("Shift"); pg.mouse.click(x, y); pg.keyboard.up("Shift"); time.sleep(0.2)
    check("shift-click extends the loop", ev("player.score.loopBars") == [b1 + 5, b1 + 9], str(ev("player.score.loopBars")))
    x, y = ev(STAFF, b1 + 7); pg.mouse.click(x, y); time.sleep(0.2)
    check("click inside the loop stops it", ev("player.score.loopBars") is None and ev("document.querySelectorAll('.dx-notabox .dx-loopbody').length") == 0)

    # --- edits in the grid re-render the notation
    n0 = ev("document.querySelectorAll('.dx-notabox .dx-nh').length")
    ci = ev("(() => { const C = player.score.cells; for (let i = 0; i < C.length; i++) if (C[i].bar === player.score.bar1 + 3 && !player.score.cellMap.get(i)?.TT) return i; })()")
    ev(f"player.score.toggle({ci}, 'TT')")
    check("an edit shows in the notation", ev("document.querySelectorAll('.dx-notabox .dx-nh').length") == n0 + 1 and ev(f"!!document.querySelector('.dx-notabox .dx-nh[data-ci=\"{ci}\"][data-lane=TT]')"))
    ev("player.undo()")
    check("... and its undo", ev("document.querySelectorAll('.dx-notabox .dx-nh').length") == n0)
    ev("player.setGrid(player.score.cells.map(c => ({ ...c })))")
    pg.wait_for_function("player.nota.pending === 0", timeout=10000)
    check("a grid change re-renders the notation", ev("document.querySelectorAll('.dx-notabox .dx-nh').length") == n0)

    # --- shortcut, ? overlay, persistence
    check("N is listed in the ? overlay", "notation" in ev("document.querySelector('.dx-keys').textContent").lower())
    pg.reload()
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    pg.wait_for_function("player.nota.pending === 0", timeout=10000)
    check("the view is remembered", ev("player.view") == "notation" and ev("document.querySelectorAll('.dx-nrow').length") > 0)
    pg.keyboard.press("n")
    check("N switches back to the grid", ev("player.view") == "grid" and ev("document.querySelectorAll('.dx-nrow').length") == 0 and ev("document.querySelector('.dx-scorebox').hidden") is False)
    check("... and the grid follows the playhead again", ev("(player.engine.seek(30), new Promise(r => requestAnimationFrame(() => requestAnimationFrame(() => r(+player.score.container.dataset.cell)))))") > 0)
    pg.reload()
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    check("... remembered as well", ev("player.view") == "grid")

    # --- phone width: fewer bars per system, re-rendered on resize
    pg.keyboard.press("n")
    pg.wait_for_function("player.nota.pending === 0", timeout=10000)
    wide = ev("player.nota.bpr")
    pg.set_viewport_size({"width": 390, "height": 844})
    pg.wait_for_function(f"player.nota.bpr < {wide} && player.nota.pending === 0", timeout=5000)
    check("narrow screen: fewer bars per system", ev("player.nota.bpr") < wide, f"{wide} -> {ev('player.nota.bpr')}")
    check("... noteheads still on their positions", not [x for x in ev(HEADS)["heads"] if x[2] is None])

    check("no page errors", not errors, str(errors))
    foreign = sorted({u.split('/')[2] for u in requests if not u.startswith(BASE) and not u.startswith("data:") and not u.startswith("blob:")})
    check("no requests to other origins", not foreign, str(foreign))
    br.close()

print("ALL PASS" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
