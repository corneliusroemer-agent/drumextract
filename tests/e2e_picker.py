"""Home page: hero mini-player, song picker rows with previews, this browser's own songs, the song switcher, open from a link.
Usage: .venv/bin/python tests/e2e_picker.py [base_url]   (default http://127.0.0.1:8796/)"""
import json, sys, time
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8796/"
ok = True

def check(name, cond, info=""):
    global ok
    ok &= bool(cond)
    print(("PASS" if cond else "FAIL"), name, info)

# a processed song as site.js keeps it (metadata only: listing and switcher do not read the audio)
OWN = {"hash": "ab12cd34", "title": "My practice song", "duration": 185, "created": 1765000000000, "bpm": 101.6,
       "preview": {"cells": [{"t": i * 0.15, "bar": i // 16, "beat": (i // 4) % 4, "sub": i % 4} for i in range(32)],
                   "hits": [{"t": i * 0.3, "lane": "hh"} for i in range(16)]}}
PUT = """async song => { await new Promise((res, rej) => { const rq = indexedDB.open('drumextract', 1);
  rq.onupgradeneeded = () => rq.result.createObjectStore('kv');
  rq.onsuccess = () => { const t = rq.result.transaction('kv', 'readwrite'); t.objectStore('kv').put(song, 'song:' + song.hash);
    t.oncomplete = () => { rq.result.close(); res(); }; t.onerror = () => rej(t.error); }; rq.onerror = () => rej(rq.error); }); }"""

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio"])
    pg = b.new_page(viewport={"width": 1440, "height": 900})
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(BASE + "?prefetch=0")
    pg.wait_for_selector("#demos .song")
    demos = json.loads(pg.evaluate("fetch('demos/index.json').then(r => r.text())"))
    ev = pg.evaluate

    # --- hero
    check("hero shows the first demo", pg.text_content("#hp-title") == demos[0]["name"], pg.text_content("#hp-title"))
    check("hero has a live groove grid with lane labels", pg.locator("#hp-grid svg .groove-head").count() == 1 and "Kick" in pg.text_content("#hp-grid"))
    pg.click("#hp-play")
    pg.wait_for_function("document.querySelector('#hp-play').getAttribute('aria-label') === 'Stop'")
    time.sleep(0.6)
    head = lambda sel: ev(f"document.querySelector('{sel} .groove-head').getAttribute('transform')")
    h1 = head("#hp-grid"); time.sleep(0.25); h2 = head("#hp-grid")
    check("hero play moves the playhead", h1 != h2 and "-10" not in h2, f"{h1} -> {h2}")
    pg.click(".hp-seg [data-side=B]")
    check("hero A/B is a radiogroup and switches", ev("document.querySelector('.hp-seg').getAttribute('role')") == "radiogroup"
          and ev("document.querySelector('.hp-seg [data-side=B]').getAttribute('aria-checked')") == "true")
    pg.click("#hp-play")
    check("hero play toggles to stop", ev("document.querySelector('#hp-play').getAttribute('aria-label')") == "Play these two bars")

    # --- demo rows: one per demo in index.json, title link, tags, groove, Preview
    rows = pg.locator("#demos .song")
    check("one row per demo in index.json", rows.count() == len(demos), str(rows.count()))
    check("row titles are links into the song", [rows.nth(i).locator(".song-title a").get_attribute("href") for i in range(rows.count())]
          == [f"#demo/{d['slug']}" for d in demos])
    check("rows show the tags and blurb from index.json", all(t in rows.nth(0).text_content() for t in demos[0].get("tags", [])) and demos[0].get("blurb", "") in rows.nth(0).text_content())
    check("rows have a groove preview", rows.nth(1).locator(".song-groove svg").count() == 1)
    pv = rows.nth(1).locator(".song-preview")
    pv.click()
    pg.wait_for_function("document.querySelectorAll('.song-preview')[1].getAttribute('aria-pressed') === 'true'")
    time.sleep(0.6)
    g1 = ev("document.querySelectorAll('#demos .song-groove .groove-head')[1].getAttribute('transform')"); time.sleep(0.25)
    g2 = ev("document.querySelectorAll('#demos .song-groove .groove-head')[1].getAttribute('transform')")
    check("Preview plays two bars, with a moving playhead", g1 != g2, f"{g1} -> {g2}")
    check("Preview reads Stop while playing", pv.text_content().strip() == "Stop")
    rows.nth(2).locator(".song-preview").click()
    time.sleep(0.3)
    check("starting another preview stops the first", ev("[...document.querySelectorAll('.song-preview')].map(b => b.getAttribute('aria-pressed'))") == ["false", "false", "true"][:len(demos)])
    rows.nth(2).locator(".song-preview").click()
    check("Preview toggles off", ev("document.querySelectorAll('.song-preview')[2].getAttribute('aria-pressed')") == "false")

    # --- own songs from IndexedDB
    check("no 'Your songs' block when none are kept", pg.locator("#mine-block").is_hidden())
    ev(PUT, OWN)
    pg.reload(); pg.wait_for_selector("#mine .song")
    mine = pg.locator("#mine .song")
    check("a processed song kept in this browser is listed", mine.count() == 1 and OWN["title"] in mine.text_content(), mine.text_content())
    check("... linked to its player", mine.locator(".song-title a").get_attribute("href") == f"#song/{OWN['hash']}")
    check("... with its groove", mine.locator(".song-groove svg").count() == 1)

    # --- song switcher in the player
    pg.click(f"#demos .song-title a[href='#demo/{demos[0]['slug']}']")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=60000)
    pg.click("#songmenu summary")
    links = ev("[...document.querySelectorAll('#songmenu-list a')].map(a => [a.getAttribute('href'), a.getAttribute('aria-current')])")
    check("switcher lists every demo and own song", [h for h, _ in links] == [f"#demo/{d['slug']}" for d in demos] + [f"#song/{OWN['hash']}"], str(links))
    check("... marking the current one", links[0][1] == "page")
    pg.click(f"#songmenu-list a[href='#demo/{demos[1]['slug']}']")
    pg.wait_for_function(f"document.body.dataset.ready === '1' && document.title.startsWith({json.dumps(demos[1]['name'])})", timeout=60000)
    check("switching opens the other song and closes the menu", not ev("document.querySelector('#songmenu').open"))
    check("the shortcuts list is in the menu", pg.locator("#shortcuts-item").count() == 1)

    # --- delete an own song
    pg.goto(BASE + "?prefetch=0"); pg.wait_for_selector("#mine .song")
    pg.once("dialog", lambda d: d.accept())
    pg.click("#mine .song-delete")
    pg.wait_for_function("document.querySelector('#mine-block').hidden")
    check("Delete removes the song from this browser", ev("document.querySelectorAll('#mine .song').length") == 0)

    # --- open from a link
    pg.fill("#url", "not a link"); pg.click("#url-go")
    pg.wait_for_function("document.querySelector('#url-msg').textContent !== ''")
    check("a non-address is refused", pg.text_content("#url-msg") == "That is not a web address (it should start with https://).", pg.text_content("#url-msg"))
    pg.fill("#url", BASE + "no-such-file.mp3"); pg.click("#url-go")
    pg.wait_for_function("document.querySelector('#url-msg').textContent.startsWith('The server')")
    check("a link that fails says what the server answered", pg.text_content("#url-msg") == "The server answered 404: Couldn't load that link. Download the file and drop it here instead.", pg.text_content("#url-msg"))
    pg.fill("#url", BASE + f"demos/{demos[0]['slug']}/preview-drums.ogg"); pg.click("#url-go")
    pg.wait_for_selector("#picked:not([hidden])")
    check("a working link picks the file", "preview-drums" in pg.text_content("#picked"), pg.text_content("#picked")[:80])
    pg.goto(BASE + "?prefetch=0&url=" + BASE + "nothing-here.mp3")
    pg.wait_for_function("document.querySelector('#url-msg').textContent.startsWith('The server')")
    check("?url= loads the link on its own", True)
    check("the page names no platforms", not any(w in pg.content().lower() for w in ("youtube", "spotify", "soundcloud")))

    check("no page errors", not errors, str(errors))
    b.close()
print("OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
