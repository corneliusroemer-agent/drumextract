"""Headless test of the static site (docs/) served without special headers, like GitHub Pages.
Usage: .venv/bin/python tests/e2e_pages.py [base_url]   (default http://127.0.0.1:8766/)"""
import os, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766/"
LIBS = str(ROOT / "data/player/syslibs/usr/lib/x86_64-linux-gnu")
shots = ROOT / "tmp/screenshots"
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"], env={**os.environ, "LD_LIBRARY_PATH": LIBS})
    ctx = b.new_context(viewport={"width": 1400, "height": 900})
    pg = ctx.new_page()
    errors, requests = [], []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("request", lambda r: requests.append(r.url))
    pg.goto(BASE)
    pg.wait_for_selector("#demos .song")
    n = pg.locator("#demos .song").count()
    check("demo list renders", n >= 1, f"{n} demos")
    check("no fake controls on the home page", pg.locator(".hero-ab, .eyebrow .dot, span.btn, label.drop").count() == 0)
    check("the song view title is the page's h1 once open; one h1 per view", pg.locator("#home h1").count() == 1)
    pg.screenshot(path=str(shots / "pages-01-home.png"))
    pg.click("#demos .song-title a")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    pg.wait_for_function("player.engine.playing", timeout=5000)   # a demo card click starts playback
    check("clicking a song title starts playback", pg.evaluate("player.engine.playing"))
    check("the song title is the focused h1 and the document title", pg.evaluate("document.activeElement.id") == "job-title"
          and pg.evaluate("document.title").startswith(pg.text_content("#job-title")), pg.evaluate("document.title"))
    pg.evaluate("player.engine.seek(20)"); time.sleep(0.3)
    t0 = pg.evaluate("player.engine.audiblePosition()"); time.sleep(2); t1 = pg.evaluate("player.engine.audiblePosition()")
    check("plays on the audio clock", 1.5 < t1 - t0 < 2.5, f"{t0:.2f} -> {t1:.2f}")
    h0 = pg.evaluate("player.score.update(player.engine.audiblePosition())"); time.sleep(1); h1 = pg.evaluate("player.score.update(player.engine.audiblePosition())")
    check("highlight advances", h1 - h0 >= 4, f"{h0} -> {h1}")
    xg = lambda: pg.evaluate("[+player.xfGain.drums.gain.value.toFixed(3), +player.xfGain.synth.gain.value.toFixed(3)]")
    pg.click("#job-title"); pg.keyboard.press("t"); time.sleep(0.1)
    check("T flips to the transcription", xg() == [0, 1], str(xg()))
    pg.screenshot(path=str(shots / "pages-02-player.png"))
    pg.keyboard.press("t")
    # speed slider: logarithmic, snaps near 0.75, the 1x button resets it
    pg.evaluate("(() => { const s = document.querySelector('.dx-speed'); s.value = Math.log(0.76 / 0.25) / Math.log(16); s.dispatchEvent(new Event('input')); })()")
    time.sleep(0.2)
    check("speed slider snaps to 0.75x", pg.evaluate("player.engine.rate") == 0.75 and pg.text_content(".dx-speedval") == "0.75×", str(pg.evaluate("[player.engine.rate, document.querySelector('.dx-speedval').textContent]")))
    a = pg.evaluate("player.engine.audiblePosition()"); time.sleep(2); c = pg.evaluate("player.engine.audiblePosition()")
    check("0.75x speed advances 0.75 s/s", 1.3 < c - a < 1.7, f"{c - a:.2f}s in 2s")
    pg.click(".dx-speedbtn"); pg.click(".dx-speedreset"); time.sleep(0.2)
    pg.keyboard.press("Escape")
    check("the 1x button resets the speed", pg.evaluate("player.engine.rate") == 1 and pg.text_content(".dx-speedval") == "1×", str(pg.evaluate("player.engine.rate")))
    u1 = pg.evaluate("+document.querySelector('.dx-speed').value")
    check("1x sits in the middle of the slider travel", 0.49 < u1 < 0.51, f"{u1:.3f}")
    before =pg.evaluate("player.engine.audiblePosition()")
    pg.click("#fixgrid-btn")   # grid controls live in the collapsed Fix grid panel
    pg.select_option("#s-res", "32"); time.sleep(1)
    check("grid change keeps playback running", pg.evaluate("player.engine.playing") and pg.evaluate("player.engine.audiblePosition()") > before)
    pg.select_option("#s-res", "16"); time.sleep(0.3)
    n0 = pg.evaluate("player.hits.length")
    ci = pg.evaluate("player.score.cells.findIndex(c => c.t > 30 && !(player.score.cellMap.get(player.score.cells.indexOf(c)) || {}).TT)")
    pg.evaluate(f"player.score.toggle({ci}, 'TT')"); time.sleep(1)
    pg.reload(); pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    n1 = pg.evaluate("player.hits.length")
    check("edit persists across reload (IndexedDB)", n1 == n0 + 1, f"{n0} -> {n1}")
    pg.once("dialog", lambda d: d.accept()); pg.click("#reset-hits"); time.sleep(0.5)
    check("reset edits restores the automatic transcription", pg.evaluate("player.hits.length") == n0, str(pg.evaluate("[player.hits.length, player.score.hits.length]")))
    foreign = sorted({u.split('/')[2] for u in requests if not u.startswith(BASE) and not u.startswith("data:") and not u.startswith("blob:")})
    check("no requests to other origins", not foreign, str(foreign))
    check("no page errors", not errors, "; ".join(errors))
    b.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
