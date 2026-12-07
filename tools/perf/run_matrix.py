"""Memory and speed profile of the static site's in-browser processing (Chrome on macOS, Playwright).

    python -m http.server 8781 --bind 127.0.0.1 --directory docs &
    .venv/bin/python tools/perf/run_matrix.py --label before --songs tmp/perf/songs/10s.mp3 ... \\
        --backends webgpu,wasm,wasm1 [--second tmp/perf/songs/10s.mp3] [--out tmp/perf]

One fresh browser profile per (backend, song). Per run, every ~250 ms: footprint (phys_footprint) of each
Chrome process type (tools/memprobe.py), CDP Performance.getMetrics (JS heap of the page), and the active
pipeline stage. After processing: 5 s of idle playback, then measureUserAgentSpecificMemory (per-context
breakdown, includes worker heaps and WASM memories), then (with --second) a second song in the same tab,
to see whether memory is released and whether it grows from song to song.
Writes OUT/<label>/<backend>-<song>.json; summarise with tools/perf/summarise.py.
wasm1 = WASM single-threaded (?nocoi, no isolation).
"""
import argparse, json, shutil, sys, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from memprobe import ChromeMem  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

ARGS = ["--enable-unsafe-webgpu", "--enable-features=WebGPU", "--autoplay-policy=no-user-gesture-required",
        "--enable-blink-features=ForceEagerMeasureMemory"]


def run_one(p, url, backend, song, second, out, label):
    prof = out / "profiles" / f"{backend}-{song.stem}"
    shutil.rmtree(prof, ignore_errors=True)
    ctx = p.chromium.launch_persistent_context(str(prof), channel="chrome", headless=True, args=ARGS, viewport={"width": 1400, "height": 1000})
    pg = ctx.pages[0] if ctx.pages else ctx.new_page()
    cdp = ctx.new_cdp_session(pg); cdp.send("Performance.enable")
    probe = ChromeMem(prof.resolve())
    qs = {"webgpu": "backend=webgpu", "wasm": "backend=wasm", "wasm1": "backend=wasm&nocoi"}[backend] + "&prefetch=0"
    pg.goto(f"{url}?{qs}")
    if backend != "wasm1":
        pg.wait_for_function("window.crossOriginIsolated === true", timeout=20000)
    pg.wait_for_function("!document.getElementById('dev').textContent.startsWith('checking')", timeout=20000)
    timeline, t0 = [], time.time()

    def sample(phase):
        m = probe.sample()
        js = {x["name"]: x["value"] for x in cdp.send("Performance.getMetrics")["metrics"]}
        try:
            st = pg.evaluate("document.querySelector('#stages li.active')?.dataset.stage || ''")
        except Exception:  # noqa: BLE001
            st = ""
        timeline.append({"t": round(time.time() - t0, 2), "phase": phase, "stage": st or phase,
                         **{k: round(v, 1) for k, v in m.items()}, "jsHeapMB": round(js.get("JSHeapUsedSize", 0) / 1e6, 1)})

    def process(path, phase):
        pg.evaluate("location.hash = ''"); pg.wait_for_selector("#home:not([hidden])")
        pg.evaluate("document.body.dataset.ready = ''")
        sample(phase + ":idle")
        pg.set_input_files("#file", str(path))
        while not pg.is_enabled("#go"):
            sample(phase + ":decode"); time.sleep(0.25)
        pg.click("#go")
        while not pg.evaluate("document.body.dataset.ready === '1'"):
            if pg.locator("#pr-err").is_visible():
                raise RuntimeError(pg.text_content("#pr-err"))
            sample(phase); time.sleep(0.25)
        run = pg.evaluate("(({hitsList, analysis, ...r}) => ({...r, nHits: hitsList.length, hits: hitsList}))(window.lastRun)")
        pg.click(".dx-play")
        for _ in range(20):
            sample(phase + ":playback"); time.sleep(0.25)
        pg.click(".dx-play")
        return run

    run1 = process(song, "song1")
    for _ in range(8):
        sample("song1:after"); time.sleep(0.25)
    uasm = None
    try:
        uasm = pg.evaluate("performance.measureUserAgentSpecificMemory ? performance.measureUserAgentSpecificMemory() : null")
    except Exception as e:  # noqa: BLE001
        uasm = {"error": str(e)}
    run2 = None
    if second:
        run2 = process(second, "song2")
        for _ in range(8):
            sample("song2:after"); time.sleep(0.25)
    ctx.close()
    hits = run1.pop("hits")
    if run2:
        run2.pop("hits")
    res = {"label": label, "backend": backend, "song": song.name, "run1": run1, "run2": run2, "peak": probe.peak,
           "timeline": timeline, "uasm": uasm}
    (out / label).mkdir(parents=True, exist_ok=True)
    (out / label / f"{backend}-{song.stem}.json").write_text(json.dumps(res))
    (out / label / f"{backend}-{song.stem}.hits.json").write_text(json.dumps(hits))
    pk = probe.peak
    print(f"{label} {backend:6} {song.stem:6} total {run1['wallMs'] / 1000:6.1f} s  sep {run1['timings']['separate'] / 1000:6.1f} s  "
          f"peak total {pk['total'] / 1e3:5.2f} GB renderer {pk.get('renderer', 0) / 1e3:5.2f} GB gpu {pk.get('gpu-process', 0) / 1e3:5.2f} GB  hits {run1['nHits']}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8781/")
    ap.add_argument("--label", required=True)
    ap.add_argument("--songs", nargs="+", required=True)
    ap.add_argument("--backends", default="webgpu,wasm,wasm1")
    ap.add_argument("--second")
    ap.add_argument("--skip", default="", help="comma list of backend:songstem to skip, e.g. wasm1:8min")
    ap.add_argument("--out", default="tmp/perf")
    a = ap.parse_args()
    out = Path(a.out)
    skip = set(filter(None, a.skip.split(",")))
    with sync_playwright() as p:
        for song in map(Path, a.songs):
            for b in a.backends.split(","):
                if f"{b}:{song.stem}" in skip:
                    continue
                try:
                    run_one(p, a.url, b, song, Path(a.second) if a.second else None, out, a.label)
                except Exception as e:  # noqa: BLE001
                    print(f"{a.label} {b} {song.stem} FAILED: {str(e)[:300]}", flush=True)


if __name__ == "__main__":
    main()
