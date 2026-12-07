"""End-to-end test of the static site's in-browser processing in real Chrome (Playwright).

    .venv/bin/python tools/e2e_site.py AUDIO [--url http://127.0.0.1:8780/] [--backend auto|webgpu|wasm]
        [--ref site/demos/delay-rock/hits.json] [--out tmp/e2e/NAME] [--headed] [--nocoi]

Serve docs/ with a plain static server first (no special headers, as on GitHub Pages).
Uploads AUDIO through the file picker, waits for the player, checks playback and the A/B flip,
saves screenshots + hits + timings, and with --ref scores the hits against a reference hit list
with 01-eval-harness/evaluate.py (reference = --ref, window 50 ms).
"""
import argparse, json, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "investigation/2026-12-06-drumextract/01-eval-harness"))
from playwright.sync_api import sync_playwright  # noqa: E402

LANES = ("BD", "SD", "HH", "TT", "CY")


def lanes(hits):
    return {l: [h["t"] for h in hits if h["lane"] == l] for l in LANES}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("audio")
    ap.add_argument("--url", default="http://127.0.0.1:8780/")
    ap.add_argument("--backend", default="auto")
    ap.add_argument("--ref")
    ap.add_argument("--out", default=str(ROOT / "tmp/e2e/run"))
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--nocoi", action="store_true", help="add ?nocoi (no isolation service worker: single-threaded WASM)")
    ap.add_argument("--timeout", type=float, default=1800, help="seconds to wait for processing")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    qs = [f"backend={a.backend}"] + (["nocoi"] if a.nocoi else [])
    url = a.url + "?" + "&".join(qs)
    logs = []
    with sync_playwright() as p:
        br = p.chromium.launch(channel="chrome", headless=not a.headed, args=[
            "--enable-unsafe-webgpu", "--enable-features=WebGPU", "--autoplay-policy=no-user-gesture-required"])
        ctx = br.new_context(viewport={"width": 1400, "height": 1000})
        pg = ctx.new_page()
        pg.on("console", lambda m: logs.append(f"[{m.type}] {m.text}"))
        pg.on("pageerror", lambda e: logs.append(f"[pageerror] {e}"))
        pg.goto(url)
        if not a.nocoi:   # first visit: coi-serviceworker reloads the page once
            pg.wait_for_function("window.crossOriginIsolated === true", timeout=20000)
        pg.wait_for_function("!document.getElementById('dev').textContent.startsWith('checking')", timeout=20000)
        dev = pg.text_content("#dev"); models = pg.text_content("#models")
        print("device:", dev); print("models:", models)
        pg.set_input_files("#file", a.audio)
        pg.wait_for_selector("#go:not([disabled])", timeout=60000)
        print("picked:", pg.text_content("#pk-info"))
        pg.screenshot(path=str(out / "1-picked.png"))
        t0 = time.time()
        pg.click("#go")
        shot_mid = False
        while True:
            if pg.evaluate("document.body.dataset.ready === '1'"):
                break
            err = pg.locator("#pr-err")
            if err.is_visible():
                print("ERROR:", err.text_content()); print("\n".join(logs[-30:])); sys.exit(1)
            if not shot_mid and time.time() - t0 > 3:
                pg.screenshot(path=str(out / "2-progress.png")); shot_mid = True
            if time.time() - t0 > a.timeout:
                print("TIMEOUT"); print("\n".join(logs[-30:])); sys.exit(1)
            time.sleep(0.5)
        run = pg.evaluate("window.lastRun")
        hits = run.pop("hitsList"); analysis = run.pop("analysis")
        (out / "hits.json").write_text(json.dumps(hits))
        (out / "analysis.json").write_text(json.dumps(analysis))
        print("run:", json.dumps(run))
        pg.screenshot(path=str(out / "3-player.png"))
        # score layout: every cell as wide as a full bar's cell, also in a bar cut by the song start/end
        lay = pg.evaluate("""(() => { const s = player.score, w = Array.from(s.cellW);
            return {min: Math.min(...w), max: Math.max(...w), first: [s.cells[0].t, s.cells[0].bar, s.cells[0].beat, s.cells[0].sub, s.cellX[0] - s.labelW]}; })()""")
        layout_ok = lay["max"] / lay["min"] < 1.01
        print(f"score cell widths {lay['min']:.2f}..{lay['max']:.2f} px, first cell {lay['first']} -> {'OK' if layout_ok else 'FAIL'}")
        # playback: position must advance
        pg.click(".dx-play")
        time.sleep(2.5)
        pos = pg.evaluate("window.player.engine.position")
        state = pg.evaluate("window.player.engine.ctx.state")
        play_ok = pos > 1.5 and state == "running"
        print(f"playback: position {pos:.2f} s after 2.5 s, ctx {state} -> {'OK' if play_ok else 'FAIL'}")
        # A/B: T flips to the transcription, again back to the stem
        pg.click("body", position={"x": 5, "y": 5})
        pg.keyboard.press("t"); time.sleep(0.3)
        b = pg.evaluate("[document.querySelector('#player').dataset.ab, player.xfGain.drums.gain.value, player.xfGain.synth.gain.value]")
        pg.screenshot(path=str(out / "4-ab-transcription.png"))
        pg.click(".dx-ab"); time.sleep(0.3)
        a_ = pg.evaluate("[document.querySelector('#player').dataset.ab, player.xfGain.drums.gain.value, player.xfGain.synth.gain.value]")
        ab_ok = b[0] == "B" and b[2] > 0.9 and b[1] < 0.01 and a_[0] == "A" and a_[1] > 0.9 and a_[2] < 0.01
        print(f"A/B: after T {b}, after click {a_} -> {'OK' if ab_ok else 'FAIL'}")
        pg.click(".dx-play")
        (out / "console.log").write_text("\n".join(logs))
        br.close()
    res = {"run": run, "playback_ok": play_ok, "ab_ok": ab_ok, "layout_ok": layout_ok, "layout": lay}
    if a.ref:
        from evaluate import evaluate, aggregate
        ref = json.loads(Path(a.ref).read_text())
        dur = run["duration"]
        ref = [h for h in ref if h["t"] <= dur + 0.05]
        per = evaluate(lanes(hits), lanes(ref))
        agg = aggregate({"song": per})
        res["eval"] = {"per_lane": per, "aggregate": agg, "n_ref": len(ref), "n_est": len(hits)}
        print(f"hits: browser {len(hits)} vs reference {len(ref)}")
        print("per lane F:", {l: round(v["f"], 4) for l, v in per.items()})
        print("aggregate:", json.dumps(agg))
    (out / "result.json").write_text(json.dumps(res, indent=1, default=str))
    if not (play_ok and ab_ok and layout_ok):
        sys.exit(1)


if __name__ == "__main__":
    main()
