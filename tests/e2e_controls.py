"""The sticky control bar: click a bar to loop it (shift-click extends, click the loop to stop), Follow (toggle, paused by a
manual scroll, Back to playhead), Mix as a remembered popover that works from the bottom of the song, speed popover,
two rows on a wide screen.
Usage: .venv/bin/python tests/e2e_controls.py [base_url]   (default http://127.0.0.1:8796/)"""
import sys, time
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8796/"
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

# centre of bar `bar`'s number in the ruler, in page coordinates (after scrolling its row into view)
RULER = """(bar) => { const s = player.score, row = s.rows.find(r => r.bars.some(b => b.bar === bar)), b = row.bars.find(b => b.bar === bar);
  row.svg.scrollIntoView({ block: 'center' }); const r = row.svg.getBoundingClientRect(); return [r.left + (b.x0 + b.x1) / 2, r.top + s.head / 2]; }"""

with sync_playwright() as pw:
    br = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
    ctx = br.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    ev = pg.evaluate
    b1 = ev("player.score.bar1")
    def click_bar(bar, shift=False):
        x, y = ev(RULER, bar)
        if shift: pg.keyboard.down("Shift")
        pg.mouse.click(x, y)
        if shift: pg.keyboard.up("Shift")
        time.sleep(0.15)
    bars = lambda: ev("player.score.loopBars")

    # --- click a bar: loops from it
    check("every bar has a whole-bar target in the ruler", ev("document.querySelectorAll('.dx-barhit').length") == ev("player.score.barNums.length"))
    check("... with a pointer cursor", ev("getComputedStyle(document.querySelector('.dx-barhit')).cursor") == "pointer")
    click_bar(20)
    check("clicking a bar loops from it (2 bars to begin with)", bars() == [20, 21] and ev("!!player.loop"), str(bars()))
    p = ev("player.engine.position"); check("... and the playhead goes there", ev("player.loop.a") <= p < ev("player.loop.b"))
    click_bar(20)
    check("clicking inside the loop stops looping", bars() is None and ev("player.loop") is None, str(bars()))
    pg.click(".dx-preset[data-bars='4']"); time.sleep(0.1)
    click_bar(30)
    check("a bar click loops the chosen length (after the 4 preset)", bars() == [30, 33], str(bars()))
    click_bar(36, shift=True)
    check("shift-click extends the loop to cover both", bars() == [30, 36], str(bars()))
    click_bar(26, shift=True)
    check("... also backwards", bars() == [26, 36], str(bars()))
    click_bar(30)
    check("clicking inside the extended loop stops it", bars() is None, str(bars()))
    # while a range plays, a bar click waits for the end of the pass
    click_bar(12); pg.click(".dx-preset[data-bars='1']"); time.sleep(0.1)
    ev("player.engine.play()"); time.sleep(0.3)
    click_bar(16)
    check("while a range plays, a bar click is queued", ev("player.queued") == [16, 16] and bars() == [12, 12], str([ev("player.queued"), bars()]))
    t_end = time.time() + 4
    while ev("player.queued") is not None and time.time() < t_end: time.sleep(0.05)
    check("... and applied at the end of the pass", bars() == [16, 16], str(bars()))
    ev("player.engine.pause(); player.score.setLoopBars(null, true)")

    # --- Follow
    check("Follow is a toggle button, on by default", ev("document.querySelector('.dx-follow').getAttribute('aria-pressed')") == "true" and ev("player.follow"))
    pg.keyboard.press("."); time.sleep(0.1)
    check(". turns it off", ev("document.querySelector('.dx-follow').getAttribute('aria-pressed')") == "false" and not ev("player.follow"))
    pg.reload(); pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    check("... remembered", not ev("player.follow"))
    pg.keyboard.press("."); time.sleep(0.1); check(". turns it back on", ev("player.follow"))
    ev("player.engine.seek(40); player.engine.play()"); time.sleep(0.8)
    pg.mouse.move(700, 600); pg.mouse.wheel(0, 400); time.sleep(0.3)
    check("a manual scroll pauses Follow at once", not ev("player.follow") and ev("document.querySelector('.dx-follow').getAttribute('aria-pressed')") == "false")
    check("... and shows Back to playhead", pg.locator(".dx-followpill").is_visible())
    y0 = ev("scrollY"); time.sleep(4)
    check("... and the page is not scrolled back while paused", abs(ev("scrollY") - y0) < 1, f"{y0} -> {ev('scrollY')}")
    pg.click(".dx-followpill"); time.sleep(0.8)
    check("Back to playhead turns Follow on and hides itself", ev("player.follow") and pg.locator(".dx-followpill").is_hidden())
    row_top = ev("(() => { const s = player.score, r = s.rows[s._curRow].svg.getBoundingClientRect(); return r.top; })()")
    check("... with the playhead's row on screen", 0 < row_top < 900, str(row_top))
    pg.reload(); pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    check("a pause by scrolling is not remembered as off", ev("player.follow"))
    # a loop that is on screen whole: no follow scrolling while it plays
    x, y = ev(RULER, 24); pg.mouse.click(x, y); time.sleep(0.2)
    ev("player.engine.play()"); time.sleep(0.5)
    y0 = ev("scrollY"); time.sleep(2 * (ev("player.loop.b") - ev("player.loop.a")) + 0.3)
    check("no follow scrolling while a loop on screen plays", abs(ev("scrollY") - y0) < 1, f"{y0} -> {ev('scrollY')}")
    ev("player.engine.pause(); player.score.setLoopBars(null, true)")

    # --- Mix: collapsed, a popover from the sticky bar, remembered; usable from the bottom of the song
    check("Mix is collapsed by default", pg.locator(".dx-listen").is_hidden() and ev("document.querySelector('.dx-mixbtn').getAttribute('aria-expanded')") == "false")
    ev("window.scrollTo(0, document.documentElement.scrollHeight)"); time.sleep(0.3)
    check("at the bottom of a long song the bar is still on screen", 0 <= ev("document.querySelector('.dx-transport').getBoundingClientRect().top") < 2)
    score_top = ev("document.querySelector('.dx-scorebox').getBoundingClientRect().top"); th = ev("document.querySelector('.dx-transport').getBoundingClientRect().height")
    pg.click(".dx-mixbtn"); time.sleep(0.2)
    box = ev("(() => { const r = document.querySelector('.dx-listen').getBoundingClientRect(); return [r.top, r.bottom, r.height]; })()")
    check("Mix opens hanging from the bar, on screen", pg.locator(".dx-listen").is_visible() and box[0] > 0 and box[1] <= 900, str(box))
    check("... over the score: nothing moves", ev("document.querySelector('.dx-scorebox').getBoundingClientRect().top") == score_top and ev("document.querySelector('.dx-transport').getBoundingClientRect().height") == th)
    vol = pg.locator(".dx-mrow", has_text="Backing").locator("input[type=range]")
    db0 = ev("player.engine.tracks.get('no_drums').db")
    vol.focus(); [pg.keyboard.press("ArrowRight") for _ in range(3)]; time.sleep(0.1)
    check("... and a track volume changes from there", ev("player.engine.tracks.get('no_drums').db") > db0, str([db0, ev("player.engine.tracks.get('no_drums').db")]))
    pg.reload(); pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    check("Mix open is remembered", pg.locator(".dx-listen").is_visible())
    pg.click(".dx-mixbtn"); time.sleep(0.1)
    check("Mix closes again", pg.locator(".dx-listen").is_hidden())

    # --- speed popover; two rows
    pg.click(".dx-speedbtn"); time.sleep(0.1)
    check("Speed opens a popover with the slider and Keep pitch | Tape", pg.locator(".dx-speedpop .dx-speed").is_visible() and pg.locator(".dx-speedpop .dx-pitchmode").is_visible())
    pg.keyboard.press("Escape"); time.sleep(0.1); check("Esc closes it", pg.locator(".dx-speedpop").is_hidden())
    tops = ev("[...document.querySelectorAll('.dx-cluster')].map(c => Math.round(c.getBoundingClientRect().top))")
    check("1440 px: the bar has two rows (all clusters on the second)", len(set(tops)) == 1, str(tops))
    check("no page errors", not errors, str(errors))
    ctx.close()

    # --- touch: a tap on a bar number loops it
    ctx = br.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    pg = ctx.new_page(); errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    x, y = pg.evaluate(RULER, 20); pg.touchscreen.tap(x, y); time.sleep(0.3)
    check("phone: tapping a bar number loops from it", pg.evaluate("player.score.loopBars") == [20, 21], str(pg.evaluate("player.score.loopBars")))
    x, y = pg.evaluate(RULER, 20); pg.touchscreen.tap(x, y); time.sleep(0.3)
    check("phone: tapping the loop stops it", pg.evaluate("player.score.loopBars") is None)
    pg.click(".dx-mixbtn"); time.sleep(0.2)
    r = pg.evaluate("(() => { const r = document.querySelector('.dx-listen').getBoundingClientRect(); return [r.top, r.bottom]; })()")
    check("phone: Mix opens above the bottom bar, on screen", r[0] >= 0 and r[1] <= pg.evaluate("document.querySelector('.dx-transport').getBoundingClientRect().top") + 1, str(r))
    check("phone: no page errors", not errors, str(errors))
    br.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
