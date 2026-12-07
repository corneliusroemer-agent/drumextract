"""Headless screenshots of home and player at 1440, 768 and 390 (touch) px, for review.
Usage: .venv/bin/python tests/screenshots.py [base_url] [out_dir]   (default http://127.0.0.1:8791/, tmp/screenshots/round2)"""
import sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8791/"
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else Path(__file__).resolve().parent.parent / "tmp/screenshots/round2")
OUT.mkdir(parents=True, exist_ok=True)
SIZES = [("1440", dict(viewport={"width": 1440, "height": 900})),
         ("768", dict(viewport={"width": 768, "height": 1024})),
         ("390", dict(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, device_scale_factor=2))]
errors = []
with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--mute-audio", "--autoplay-policy=no-user-gesture-required"])
    for name, opts in SIZES:
        ctx = b.new_context(**opts)
        pg = ctx.new_page()
        pg.on("pageerror", lambda e, n=name: errors.append(f"{n}: {e}"))
        pg.goto(BASE + "?prefetch=0")
        pg.wait_for_selector(".song")
        time.sleep(0.5)
        pg.screenshot(path=str(OUT / f"home-{name}.png"))
        pg.screenshot(path=str(OUT / f"home-{name}-full.png"), full_page=True)
        pg.goto(BASE + "?prefetch=0#demo/delay-rock")
        pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
        pg.evaluate("player.setLoopBars([9, 12]); player.engine.seek(player.loop.a + 1)")
        time.sleep(0.4)
        pg.screenshot(path=str(OUT / f"player-{name}.png"))
        pg.evaluate("window.scrollTo(0, 700)"); time.sleep(0.3)
        pg.screenshot(path=str(OUT / f"player-{name}-scrolled.png"))
        if name == "1440":   # zoomed transport and score header
            z = b.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
            zp = z.new_page(); zp.goto(BASE + "?prefetch=0#demo/delay-rock")
            zp.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
            zp.evaluate("player.setLoopBars([9, 12])"); time.sleep(0.3)
            zp.locator(".dx-transport").screenshot(path=str(OUT / "zoom-transport.png"))
            zp.evaluate("(() => { const r = player.score.rows.find(r => r.bars.some(b => b.bar === 9)); r.svg.scrollIntoView({block: 'center'}); })()"); time.sleep(0.3)
            zp.locator(".dx-row").nth(2).screenshot(path=str(OUT / "zoom-score-row.png"))
            zp.keyboard.press("?"); time.sleep(0.2)
            zp.screenshot(path=str(OUT / "zoom-shortcuts.png"))
            z.close()
        ctx.close()
    b.close()
print("\n".join(errors) or "no page errors")
print(OUT)
