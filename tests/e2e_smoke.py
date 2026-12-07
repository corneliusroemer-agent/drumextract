"""Headless-browser smoke test against a running server: open a finished job, play, check
the playhead/highlight advances with the audio clock, mixer works, settings keep playback.
Usage: .venv/bin/python tests/e2e_smoke.py [base_url] [job_id]"""
import os, sys, time, json, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
ROOT = Path(__file__).resolve().parent.parent
LIBS = str(ROOT / "data/player/syslibs/usr/lib/x86_64-linux-gnu")
jobs = json.load(urllib.request.urlopen(BASE + "/api/jobs"))
JOB = sys.argv[2] if len(sys.argv) > 2 else next(j["id"] for j in jobs if j["status"] == "done")
shots = ROOT / "tmp/screenshots"
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"],
                           env={**os.environ, "LD_LIBRARY_PATH": LIBS})
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.wait_for_selector(f"tr[data-id='{JOB}']")
    pg.screenshot(path=str(shots / "01-job-list.png"))
    pg.click(f"tr[data-id='{JOB}'] a")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    pg.evaluate("player.engine.seek(20)")
    pg.click(".dx-play")
    t0 = pg.evaluate("player.engine.audiblePosition()")
    time.sleep(3)
    t1 = pg.evaluate("player.engine.audiblePosition()")
    check("playhead advances with audio clock", 2.0 < t1 - t0 < 4.0, f"{t0:.2f} -> {t1:.2f}")
    hl0 = pg.evaluate("player.score.update(player.engine.audiblePosition())"); time.sleep(1)
    hl1 = pg.evaluate("player.score.update(player.engine.audiblePosition())")
    check("highlighted cell advances (~7 cells/s at 16ths)", hl1 - hl0 >= 4, f"{hl0} -> {hl1}")
    pg.screenshot(path=str(shots / "02-player-playing.png"))
    # mixer: default levels, mute, and lazy-loading the original mix on unmute
    gains = lambda: pg.evaluate("Object.fromEntries([...player.engine.tracks].map(([k,t]) => [k, +t.gain.gain.value.toFixed(4)]))")
    g0 = gains()
    check("default mix: drums 0 dB, rest -18 dB, original muted", abs(g0["drums"] - 1) < 1e-3 and abs(g0["no_drums"] - 0.1259) < 2e-3 and g0["mix"] == 0, str(g0))
    xg = lambda: pg.evaluate("[+player.xfGain.drums.gain.value.toFixed(3), +player.xfGain.synth.gain.value.toFixed(3)]")
    check("A/B starts on the drum stem", xg() == [1, 0] and "real drums" in pg.text_content(".dx-hearing"), f"{xg()} {pg.text_content('.dx-hearing')}")
    pg.evaluate("window._src = player.engine.tracks.get('drums').src")
    p0 = pg.evaluate("player.engine.audiblePosition()")
    pg.evaluate("player.flipAB()"); time.sleep(0.1)
    p1 = pg.evaluate("player.engine.audiblePosition()")
    check("A/B flips to the transcription without restarting sources",
          xg() == [0, 1] and "transcription" in pg.text_content(".dx-hearing") and pg.evaluate("player.engine.tracks.get('drums').src === window._src") and 0 < p1 - p0 < 0.6,
          f"{xg()} {pg.text_content('.dx-hearing')} pos {p0:.2f}->{p1:.2f}")
    pg.screenshot(path=str(shots / "04-ab-transcription.png"))
    pg.click("#job-title"); pg.keyboard.press("t"); time.sleep(0.1)
    check("T flips back to the drum stem", xg() == [1, 0] and pg.evaluate("document.querySelector('#player').dataset.ab") == "A", str(xg()))
    pg.fill(".dx-xfade", "0.5"); pg.dispatch_event(".dx-xfade", "input"); time.sleep(0.1)
    check("crossfader centre is equal power (0.707 each)", all(abs(x - 0.707) < 0.01 for x in xg()), f"{xg()} {pg.text_content('.dx-hearing')}")
    pg.fill(".dx-vol-drumsgroup", "-6"); pg.dispatch_event(".dx-vol-drumsgroup", "input"); time.sleep(0.1)
    check("Drums volume scales stem and transcription together", all(abs(x - 0.354) < 0.01 for x in xg()), str(xg()))
    pg.fill(".dx-vol-drumsgroup", "0"); pg.dispatch_event(".dx-vol-drumsgroup", "input")
    pg.evaluate("player.flipAB()"); time.sleep(0.1)
    check("A/B from the centre snaps to an end", xg() in ([1, 0], [0, 1]), str(xg()))
    if xg() != [1, 0]:
        pg.click(".dx-seg-a")
    check("drum stem and transcription have no separate volume sliders", pg.locator(".dx-vol-drums, .dx-vol-synth").count() == 0)
    pg.click(".dx-mute-mix")
    pg.wait_for_function("player.engine.tracks.get('mix').buffer !== null", timeout=30000)
    time.sleep(0.2)
    check("unmuting the original loads and plays it", gains()["mix"] > 0.9, str(gains()))
    pg.click(".dx-mute-mix")
    pg.fill(".dx-vol-no_drums", "-6"); pg.dispatch_event(".dx-vol-no_drums", "input"); time.sleep(0.2)
    check("rest-of-song fader to -6 dB", abs(gains()["no_drums"] - 0.501) < 0.01, str(gains()))
    pg.fill(".dx-vol-no_drums", "-18"); pg.dispatch_event(".dx-vol-no_drums", "input")
    # hit editing: toggle a tom into an empty cell, check the server saved it, toggle back
    n0 = len(json.load(urllib.request.urlopen(f"{BASE}/api/jobs/{JOB}/result"))["hits"])
    ci = pg.evaluate("player.score.cells.findIndex(c => c.t > 30 && !(player.score.cellMap.get(player.score.cells.indexOf(c)) || {}).TT)")
    pg.evaluate(f"player.score.toggle({ci}, 'TT')"); time.sleep(1.2)
    n1 = len(json.load(urllib.request.urlopen(f"{BASE}/api/jobs/{JOB}/result"))["hits"])
    check("adding a hit in the score is saved on the server", n1 == n0 + 1, f"{n0} -> {n1}")
    tab = urllib.request.urlopen(f"{BASE}/api/jobs/{JOB}/export/tab").read().decode()
    pg.evaluate(f"player.score.toggle({ci}, 'TT')"); time.sleep(1.2)
    n2 = len(json.load(urllib.request.urlopen(f"{BASE}/api/jobs/{JOB}/result"))["hits"])
    tab2 = urllib.request.urlopen(f"{BASE}/api/jobs/{JOB}/export/tab").read().decode()
    check("removing it again restores the hit count and changes the tab export", n2 == n0 and tab != tab2, f"{n2}")
    for kind in ("midi", "midi-quantized", "tab", "musicxml"):
        r = urllib.request.urlopen(f"{BASE}/api/jobs/{JOB}/export/{kind}")
        check(f"export {kind}", r.status == 200 and len(r.read()) > 100)
    # bar-line shift re-renders without stopping audio
    fd0 = pg.evaluate("player.score.cells.find(c => c.bar === 1 && c.beat === 0 && c.sub === 0).t")
    pg.click("#s-ph\\+"); time.sleep(0.8)
    fd1 = pg.evaluate("player.score.cells.find(c => c.bar === 1 && c.beat === 0 && c.sub === 0).t")
    check("bar shift moves bar lines one beat later", 0.3 < fd1 - fd0 < 0.8, f"{fd0:.3f} -> {fd1:.3f}")
    pg.click("#s-ph-"); time.sleep(0.5)
    # settings change must not stop playback
    before = pg.evaluate("player.engine.audiblePosition()")
    pg.select_option("#s-res", "32")
    time.sleep(1.5)
    after = pg.evaluate("player.engine.audiblePosition()")
    check("grid change keeps playback running", pg.evaluate("player.engine.playing") and after > before, f"{before:.2f} -> {after:.2f}")
    pg.select_option("#s-res", "16")
    pg.evaluate("player.setSpeed(0.75)")
    a = pg.evaluate("player.engine.audiblePosition()"); time.sleep(2); c = pg.evaluate("player.engine.audiblePosition()")
    check("0.75x speed advances 0.75 s/s", 1.2 < c - a < 1.8, f"{c - a:.2f}s in 2s")
    vis = pg.evaluate("""(() => { const c = player.score.container, i = player.score._cur, svg = player.score.rows[player.score.cellRow[i]].svg;
        const r = svg.getBoundingClientRect(), b = c.getBoundingClientRect(); return r.top >= b.top - 1 && r.bottom <= b.bottom + 1; })()""")
    dbg = pg.evaluate("(() => { const c = player.score.container, i = player.score._cur, svg = player.score.rows[player.score.cellRow[i]].svg; return [i, player.score.cellRow[i], svg.offsetTop, c.scrollTop, c.clientHeight, svg.clientHeight, svg.offsetParent === c, player.score.follow, getComputedStyle(c).position]; })()")
    check("follow keeps the highlighted row visible after a grid change", vis, str(dbg))
    pg.screenshot(path=str(shots / "03-player-075x.png"))
    check("no page errors", not errors, "; ".join(errors))
    b.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
