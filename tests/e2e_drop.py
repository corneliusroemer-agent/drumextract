"""Drop a new song on the player: overlay while dragging, playback stops, a run in progress is cancelled, the new song is
processed, opens and plays. Also Open file… in the song switcher.
Usage: .venv/bin/python tests/e2e_drop.py [base_url]   (default http://127.0.0.1:8796/; needs the models in the build)"""
import sys, time
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8796/"
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

# synthetic drag events carrying a real File (fetched from the demos)
DRAG = """async ([type, url, name, sel]) => {
  const dt = new DataTransfer();
  if (url) { const b = await (await fetch(url)).blob(); dt.items.add(new File([b], name, { type: 'audio/ogg' })); }
  else dt.items.add(new File([new Uint8Array(4)], 'x.mp3', { type: 'audio/mpeg' }));
  const t = document.querySelector(sel || 'body');
  t.dispatchEvent(new DragEvent(type, { dataTransfer: dt, bubbles: true, cancelable: true, clientX: 200, clientY: 300 }));
}"""
BOXES = """() => [...document.querySelectorAll('.dx-transport, .dx-scorebox, #job-title, .jobnav')].map(e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(v => +v.toFixed(1)); })"""

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0#demo/delay-rock")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    ev = pg.evaluate
    ev("player.engine.play()"); time.sleep(0.3)

    # --- overlay while a file is dragged over the page; nothing under it moves
    before = ev(BOXES)
    ev(DRAG, ["dragenter", None, None, ".dx-scorebox"])
    check("dragging a file over the player shows the overlay", pg.locator("#dropveil").is_visible() and pg.text_content("#dropveil").strip() == "Drop to load this song")
    check("... without moving anything", ev(BOXES) == before)
    ev(DRAG, ["dragleave", None, None, ".dx-scorebox"])
    check("dragleave hides it", pg.locator("#dropveil").is_hidden())
    check("the song keeps playing after a drag that was not dropped", ev("player.engine.playing"))

    # --- drop: playback stops, processing starts; a second drop cancels the first run and processes the new file
    ev(DRAG, ["dragenter", None, None, ".dx-scorebox"])
    ev(DRAG, ["drop", BASE + "demos/delay-rock/preview-drums.ogg", "First take.ogg", ".dx-scorebox"])
    check("drop hides the overlay", pg.locator("#dropveil").is_hidden())
    pg.wait_for_selector("#prog:not([hidden])", timeout=30000)
    check("drop stops the song and starts processing the file", ev("!window.player || !player.engine.playing") and "First take" in pg.text_content("#pk-name"))
    time.sleep(1)
    ev(DRAG, ["drop", BASE + "demos/c-funk/preview-drums.ogg", "Second take.ogg", "main"])
    pg.wait_for_function("document.querySelector('#pk-name').textContent.includes('Second take') && !document.querySelector('#prog').hidden", timeout=30000)
    check("a drop during a run cancels it and processes the new file", True)
    pg.wait_for_function("document.body.dataset.view === 'job' && document.body.dataset.ready === '1'", timeout=240000)
    check("the new song opens in the player", pg.text_content("#job-title") == "Second take", pg.text_content("#job-title"))
    check("... only the second file was kept", ev("""new Promise(res => { const rq = indexedDB.open('drumextract', 1); rq.onsuccess = () => {
      const r = rq.result.transaction('kv').objectStore('kv').getAllKeys(); r.onsuccess = () => res(r.result.filter(k => k.startsWith('song:')).length); }; })""") == 1)
    pg.click(".dx-play"); time.sleep(0.8)
    check("... and plays", ev("player.engine.playing") and ev("player.engine.position") > 0.2, str(ev("player.engine.position")))

    # --- Open file… in the song switcher: the file is the same as the open song, so it opens again without processing
    pg.click("#songmenu summary")
    check("the switcher offers Open file…", pg.locator("#menu-open").is_visible())
    with pg.expect_file_chooser() as fc:
        pg.click("#menu-open")
    ev("""fetch('demos/c-funk/preview-drums.ogg').then(r => r.blob()).then(b => { window.__f = b; })""")
    pg.wait_for_function("window.__f")
    import os, tempfile
    d = tempfile.mkdtemp(dir="tmp")
    path = os.path.join(d, "Second take.ogg")
    open(path, "wb").write(bytes(ev("window.__f.arrayBuffer().then(a => [...new Uint8Array(a)])")))
    fc.value.set_files(path)
    pg.wait_for_function("document.body.dataset.view === 'job' && document.body.dataset.ready === '1' && location.hash.startsWith('#song/')", timeout=60000)
    check("Open file… with a song transcribed before opens it straight away", pg.text_content("#job-title") == "Second take")

    check("no page errors", not errors, str(errors))
    b.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
