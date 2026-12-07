"""Model prefetch, phone-viewport and "Running locally" checks in Chrome (Playwright).

    python -m http.server 8781 --bind 127.0.0.1 --directory docs > tmp/http8781.log 2>&1 &
    .venv/bin/python tools/e2e_prefetch.py http://127.0.0.1:8781/ tmp/http8781.log

Counts model downloads in the static server's access log (ground truth, including worker and
service-worker fetches). Each scenario uses a fresh browser profile (cold cache). Writes
screenshots and results.json to tmp/screenshots/prefetch/.
"""
import json, shutil, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

URL, LOG = sys.argv[1].rstrip("/") + "/", Path(sys.argv[2])
OUT = Path("tmp/screenshots/prefetch"); OUT.mkdir(parents=True, exist_ok=True)
ARGS = ["--enable-unsafe-webgpu", "--enable-features=WebGPU", "--mute-audio"]
results = {}


def onnx_gets():
    return sum(1 for l in LOG.read_text().splitlines() if "GET /models/" in l and ".onnx" in l)


def browser(p, name):
    prof = OUT / f"profile-{name}"
    shutil.rmtree(prof, ignore_errors=True)
    ctx = p.chromium.launch_persistent_context(str(prof), channel="chrome", headless=True, args=ARGS, viewport={"width": 1300, "height": 900})
    return ctx, ctx.pages[0] if ctx.pages else ctx.new_page()


def wait_state(pg, states, timeout=120):
    pg.wait_for_function(f"window.dxPrefetch && {json.dumps(states)}.includes(window.dxPrefetch.state)", timeout=timeout * 1000)
    return pg.evaluate("[dxPrefetch.state, dxPrefetch.reason, document.getElementById('models').textContent]")


def isolated(pg, url):
    pg.goto(url)
    pg.wait_for_function("window.crossOriginIsolated === true", timeout=20000)


def process_clip(pg):
    pg.set_input_files("#file", "tmp/delay-rock-20s.mp3"); pg.wait_for_selector("#go:not([disabled])"); pg.click("#go")
    pg.wait_for_function("document.body.dataset.ready === '1'", timeout=300000)
    return pg.evaluate("lastRun.cacheSource")


with sync_playwright() as p:
    # A: cold cache, normal connection -> idle prefetch; processing then reads from the cache
    ctx, pg = browser(p, "a"); n0 = onnx_gets()
    isolated(pg, URL)
    st1 = wait_state(pg, ["downloading", "ready"], 30)
    pg.screenshot(path=str(OUT / "a-downloading.png"))
    st2 = wait_state(pg, ["ready", "error"], 180)
    n1 = onnx_gets()
    src = process_clip(pg)
    n2 = onnx_gets()
    results["A_cold_prefetch"] = {"first": st1, "final": st2, "downloads_prefetch": n1 - n0, "downloads_processing": n2 - n1, "processing_model_source": src,
                                  "ok": st2[0] == "ready" and n1 - n0 == 2 and n2 == n1 and src == "cache"}
    ctx.close()

    # B: data saver (CDP override) -> no prefetch
    ctx, pg = browser(p, "b"); n0 = onnx_gets()
    cdp = ctx.new_cdp_session(pg)
    try:
        cdp.send("Emulation.setDataSaverOverride", {"dataSaverEnabled": True}); how = "Emulation.setDataSaverOverride"
    except Exception as e:  # noqa: BLE001
        how = f"init script (CDP: {e})"
        ctx.add_init_script("Object.defineProperty(navigator, 'connection', {get: () => ({saveData: true, effectiveType: '4g'})})")
    isolated(pg, URL + "?prefetchDelay=0")
    st = wait_state(pg, ["lazy", "downloading", "ready"], 30); time.sleep(4)
    st = pg.evaluate("[dxPrefetch.state, dxPrefetch.reason, document.getElementById('models').textContent, navigator.connection && navigator.connection.saveData]")
    pg.screenshot(path=str(OUT / "b-savedata.png"))
    results["B_savedata"] = {"how": how, "state": st, "downloads": onnx_gets() - n0, "ok": st[0] == "lazy" and onnx_gets() == n0}
    ctx.close()

    # C: cellular / slow network emulation -> no prefetch
    ctx, pg = browser(p, "c"); n0 = onnx_gets()
    cdp = ctx.new_cdp_session(pg)
    cdp.send("Network.enable")
    cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 400, "downloadThroughput": 400 * 1024 / 8 * 1.0,
                                                   "uploadThroughput": 400 * 1024 / 8, "connectionType": "cellular3g"})
    isolated(pg, URL + "?prefetchDelay=0")
    wait_state(pg, ["lazy", "downloading", "ready"], 60); time.sleep(4)
    st = pg.evaluate("[dxPrefetch.state, dxPrefetch.reason, document.getElementById('models').textContent, navigator.connection && [navigator.connection.type, navigator.connection.effectiveType]]")
    results["C_cellular3g"] = {"state": st, "downloads": onnx_gets() - n0, "ok": st[0] == "lazy" and onnx_gets() == n0}
    ctx.close()

    # D: user cancel mid-download -> nothing cached, stays off after reload; "download now" resumes
    ctx, pg = browser(p, "d"); n0 = onnx_gets()
    cdp = ctx.new_cdp_session(pg); cdp.send("Network.enable")
    cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 5, "downloadThroughput": 20e6 / 8, "uploadThroughput": 20e6 / 8})  # 20 Mbit/s: ~37 s for the models
    pg.goto(URL + "?prefetchDelay=0&nocoi")   # no service worker, so the CDP throttle applies to the model fetch
    wait_state(pg, ["downloading"], 30); time.sleep(2)
    pg.click("#mbtn")
    st = wait_state(pg, ["cancelled"], 10)
    cached = pg.evaluate("(async () => { const c = await caches.open('drumextract-models-v1'); return (await c.keys()).length; })()")
    pg.reload()
    st_reload = wait_state(pg, ["lazy", "downloading", "ready"], 30); time.sleep(3)
    st_reload = pg.evaluate("[dxPrefetch.state, dxPrefetch.reason]")
    cdp.send("Network.emulateNetworkConditions", {"offline": False, "latency": 0, "downloadThroughput": -1, "uploadThroughput": -1})
    pg.click("#mbtn")
    st_manual = wait_state(pg, ["ready", "error"], 120)
    pg.screenshot(path=str(OUT / "d-ready.png"))
    results["D_cancel"] = {"after_cancel": st, "cache_entries_after_cancel": cached, "after_reload": st_reload, "after_download_now": st_manual,
                           "ok": cached == 0 and st_reload[0] == "lazy" and st_manual[0] == "ready"}
    ctx.close()

    # E: start processing while the prefetch runs -> one download per file, processing waits for it
    ctx, pg = browser(p, "e"); n0 = onnx_gets()
    isolated(pg, URL + "?prefetchDelay=0")
    wait_state(pg, ["downloading"], 30)
    src = process_clip(pg)
    results["E_process_during_prefetch"] = {"downloads": onnx_gets() - n0, "processing_model_source": src, "ok": onnx_gets() - n0 == 2 and src == "cache"}
    ctx.close()

    # F: portrait phone viewport 390x844 with touch -> no prefetch, phone warning on pick; info box contents
    prof = OUT / "profile-f"; shutil.rmtree(prof, ignore_errors=True)
    ctx = p.chromium.launch_persistent_context(str(prof), channel="chrome", headless=True, args=ARGS, viewport={"width": 390, "height": 844},
                                               has_touch=True, is_mobile=False)
    pg = ctx.pages[0] if ctx.pages else ctx.new_page(); n0 = onnx_gets()
    isolated(pg, URL + "?prefetchDelay=0")
    wait_state(pg, ["lazy", "downloading", "ready"], 30); time.sleep(3)
    st = pg.evaluate("[dxPrefetch.state, dxPrefetch.reason]")
    pg.set_input_files("#file", "tmp/delay-rock-20s.mp3"); pg.wait_for_selector("#go:not([disabled])")
    warn = pg.text_content("#pk-warn") if pg.is_visible("#pk-warn") else ""
    pg.click("#local-info summary"); info = pg.text_content("#li-body")
    pg.screenshot(path=str(OUT / "f-portrait.png"), full_page=True)
    results["F_portrait_390x844"] = {"state": st, "downloads": onnx_gets() - n0, "warning": warn, "dev": pg.text_content("#dev"),
                                     "ok": st[0] == "lazy" and onnx_gets() == n0 and "phone" in warn}
    ctx.close()

    # G: info box on desktop after a run
    ctx, pg = browser(p, "g")
    isolated(pg, URL + "?prefetch=0")
    pg.wait_for_function("document.getElementById('li-body').textContent.length > 0")
    process_clip(pg)
    pg.evaluate("location.hash = ''"); pg.wait_for_selector("#home:not([hidden])")
    pg.click("#local-info summary"); time.sleep(0.3)
    info = pg.text_content("#li-body")
    pg.screenshot(path=str(OUT / "g-info.png"))
    results["G_info_box_after_run"] = {"text": info, "ok": "Last run" in info and "crossOriginIsolated: yes" in info and "never uploaded" in info}
    ctx.close()

print(json.dumps(results, indent=1))
(OUT / "results.json").write_text(json.dumps(results, indent=1))
bad = [k for k, v in results.items() if not v.get("ok")]
print("FAILED:" if bad else "all ok", *bad)
sys.exit(1 if bad else 0)
