"""End-to-end through the UI: upload a song, watch the progress view, wait for the job, open the
player, play, check the clock/highlight, then delete the test job.
Usage: .venv/bin/python tests/e2e_upload.py [base_url] [audio_file]"""
import os, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765"
SONG = Path(sys.argv[2]) if len(sys.argv) > 2 else next((ROOT / "data/demo").glob("delay_rock_excerpt20s.*"))
LIBS = str(ROOT / "data/player/syslibs/usr/lib/x86_64-linux-gnu")
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"], env={**os.environ, "LD_LIBRARY_PATH": LIBS})
    pg = b.new_page(viewport={"width": 1400, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "/")
    pg.set_input_files("#file", str(SONG))
    t0 = time.time()
    pg.click("#upload button[type=submit]")
    pg.wait_for_selector("#progress:not([hidden])", timeout=30000)
    job = pg.evaluate("location.hash.split('/')[1]")
    seen, shot = set(), False
    while time.time() - t0 < 900:
        if pg.evaluate("document.body.dataset.ready === '1'"):
            break
        st = pg.text_content("#p-stage") or ""
        seen.add(st.split(" –")[0])
        if not shot and "separate" in st and not st.endswith("0%"):
            pg.screenshot(path=str(ROOT / "tmp/e2e-progress.png")); shot = True
        if not pg.is_hidden("#p-error"):
            break
        time.sleep(1)
    check("job finished and the player opened", pg.evaluate("document.body.dataset.ready === '1'"), f"{time.time() - t0:.0f}s, stages {sorted(seen)}")
    check("progress view showed the separation stage", any("separate" in s for s in seen))
    pg.click(".dx-play"); a = pg.evaluate("player.engine.audiblePosition()"); time.sleep(2); c = pg.evaluate("player.engine.audiblePosition()")
    check("plays on the audio clock", 1.5 < c - a < 2.5, f"{a:.2f} -> {c:.2f}")
    check("score has hits from the new job", pg.evaluate("player.hits.length") > 10, str(pg.evaluate("player.hits.length")))
    pg.click(".dx-play")
    pg.goto(BASE + "/")
    pg.wait_for_selector(f"tr[data-id='{job}']")
    pg.once("dialog", lambda d: d.accept())
    pg.click(f"tr[data-id='{job}'] .del")
    pg.wait_for_selector(f"tr[data-id='{job}']", state="detached", timeout=10000)
    check("test job deleted through the UI", True)
    check("no page errors", not errors, "; ".join(errors))
    b.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
