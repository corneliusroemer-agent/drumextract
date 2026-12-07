"""Several links at once: ?urls= with three links from another origin (two short audio files with CORS, one 404).
Both songs are processed one after another, the 404 shows its error without stopping the queue, the first song done
opens in the player, and the song switcher moves between the two.
Usage: .venv/bin/python tests/e2e_queue.py [base_url]   (default http://127.0.0.1:8796/)"""
import http.server, json, sys, threading, time, urllib.parse, urllib.request
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8796/"
fails = 0
def check(name, ok, info=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + (f" {info}" if info else ""), flush=True)
    if not ok: fails += 1

demos = json.loads(urllib.request.urlopen(BASE + "demos/index.json").read())
FILES = {"/First%20Song.ogg": urllib.request.urlopen(BASE + f"demos/{demos[0]['slug']}/preview-drums.ogg").read(),
         "/second.ogg": urllib.request.urlopen(BASE + f"demos/{demos[1]['slug']}/preview-drums.ogg").read()}
class Links(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        body = FILES.get(self.path)
        self.send_response(200 if body else 404)
        self.send_header("Content-Type", "audio/ogg" if body else "text/plain"); self.send_header("Access-Control-Allow-Origin", "*")
        body = body or b"not found"; self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Links); threading.Thread(target=srv.serve_forever, daemon=True).start()
L = f"http://127.0.0.1:{srv.server_address[1]}"
links = [L + "/First%20Song.ogg", L + "/missing.ogg", L + "/second.ogg"]

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
    ctx = b.new_context(viewport={"width": 1280, "height": 900})
    pg = ctx.new_page(); errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0&urls=" + urllib.parse.quote(",".join(links)))
    pg.wait_for_function("document.querySelectorAll('#linkq li').length === 3", timeout=30000)
    check("one queue entry per link, named after the file", pg.eval_on_selector_all("#linkq .lq-name", "es => es.map(e => e.textContent)") == ["First Song", "missing", "second"],
          str(pg.eval_on_selector_all("#linkq .lq-name", "es => es.map(e => e.textContent)")))
    check("the field shows the links one per line", pg.input_value("#url").split("\n") == links and pg.get_attribute("#url", "rows") == "3")
    states = set()
    t0 = time.time()
    while time.time() - t0 < 600:
        st = pg.evaluate("[...document.querySelectorAll('#linkq li')].map(li => [li.dataset.state, li.querySelector('.lq-state').textContent])") \
            if pg.evaluate("document.body.dataset.view") == "home" else None
        if st: states.update(s for s, _ in st)
        if pg.evaluate("location.hash.startsWith('#song/')"): break
        time.sleep(0.2)
    check("while processing the entries show their state", {"waiting", "separating"} <= states or "done" in states, str(states))
    check("the first song done opens in the player", pg.evaluate("location.hash.startsWith('#song/')"), pg.evaluate("location.hash"))
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    first_hash = pg.evaluate("location.hash")
    check("... it is the first link", "First Song" in pg.text_content("#job-title"), pg.text_content("#job-title"))
    # the rest keeps going with the player open; the song switcher lists the queued link with its state
    pg.click("#songmenu summary")
    check("the switcher lists the link still in the queue with its state", pg.locator(".menu-queued", has_text="second").count() == 1,
          pg.text_content("#songmenu-list"))
    pg.keyboard.press("Escape"); pg.evaluate("document.querySelector('#songmenu').open = false")
    pg.wait_for_function("[...document.querySelectorAll('#linkq li')].every(li => ['done', 'error'].includes(li.dataset.state))", timeout=600000)
    st = pg.evaluate("[...document.querySelectorAll('#linkq li')].map(li => [li.dataset.state, li.querySelector('.lq-state').textContent])")
    check("two links done, the 404 shows its error and did not stop the queue", [s for s, _ in st] == ["done", "error", "done"] and st[1][1] == "The server answered 404.", str(st))
    check("the player is still on the first song", pg.evaluate("location.hash") == first_hash)
    pg.click("#songmenu summary")
    pg.click("#songmenu-list a:has-text('second')")
    pg.wait_for_function("document.body.dataset.ready === '1' && document.querySelector('#job-title').textContent.includes('second')", timeout=60000)
    check("switching to the second song works", "second" in pg.text_content("#job-title"))
    pg.click("#songmenu summary"); pg.click("#songmenu-list a:has-text('First Song')")
    pg.wait_for_function("document.body.dataset.ready === '1' && document.querySelector('#job-title').textContent.includes('First Song')", timeout=60000)
    check("... and back to the first", pg.evaluate("location.hash") == first_hash)
    # cached: the same links again open at once, nothing is processed
    pg.goto(BASE + "?prefetch=0&urls=" + urllib.parse.quote(",".join(links)))
    pg.wait_for_function("location.hash.startsWith('#song/')", timeout=30000)
    pg.goto(BASE + "#songs")
    try: pg.wait_for_function("document.querySelectorAll('#mine .song-title').length === 2", timeout=10000)
    except Exception: pass
    check("in Your songs on this device both songs are kept", pg.locator("#mine .song-title").count() == 2, str(pg.locator("#mine .song-title").all_text_contents()))
    check("no page errors", not errors, str(errors[:3]))
    b.close()
print("OK" if not fails else f"FAILED {fails}")
sys.exit(1 if fails else 0)
