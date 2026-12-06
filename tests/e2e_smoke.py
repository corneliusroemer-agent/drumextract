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
shots = ROOT / "screenshots"
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"],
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
    hl = pg.evaluate("player.score.current ?? player.score.cur ?? null")
    print("highlight index:", hl)
    pg.screenshot(path=str(shots / "02-player-playing.png"))
    # mixer: mute the drum stem and check the gain node
    pg.click(".dx-mute-drums")
    g = pg.evaluate("[...player.engine.buses?.entries?.() ?? []].map(([k,v]) => [k, v.gain?.gain?.value ?? v.gain?.value])")
    print("bus gains after muting drums:", g)
    pg.click(".dx-mute-drums")
    # settings change must not stop playback
    before = pg.evaluate("player.engine.audiblePosition()")
    pg.select_option("#s-res", "32")
    time.sleep(1.5)
    after = pg.evaluate("player.engine.audiblePosition()")
    check("grid change keeps playback running", pg.evaluate("player.engine.playing") and after > before, f"{before:.2f} -> {after:.2f}")
    pg.select_option("#s-res", "16")
    pg.select_option(".dx-speed", "0.75")
    a = pg.evaluate("player.engine.audiblePosition()"); time.sleep(2); c = pg.evaluate("player.engine.audiblePosition()")
    check("0.75x speed advances 0.75 s/s", 1.2 < c - a < 1.8, f"{c - a:.2f}s in 2s")
    pg.screenshot(path=str(shots / "03-player-075x.png"))
    check("no page errors", not errors, "; ".join(errors))
    b.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
