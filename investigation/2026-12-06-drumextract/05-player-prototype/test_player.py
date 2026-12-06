"""End-to-end test of proto/ in headless Chromium (Playwright).

Serves proto/ with `python -m http.server` on 127.0.0.1:8771 (stopped afterwards), then checks:
playhead/highlight follow the audio clock, speed change, seek, mute (measured at the master output),
lazy load of the original, grid re-render while playing, hit toggle + POST, synth-vs-stem sync
(onset-envelope cross-correlation at 1.0x and 0.75x), and timing of 5-min score render / offline synth.
Writes results/test_player.json and screenshots/*.png. Exit code 1 on failure.
Run: ~/work/drumextract/.venv/bin/python test_player.py   (python make_test_audio.py first)
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
PORT = 8771
LIBS = str(Path.home() / "work/drumextract/data/player/syslibs/usr/lib/x86_64-linux-gnu")
(HERE / "screenshots").mkdir(exist_ok=True)
(HERE / "results").mkdir(exist_ok=True)
results, failures = {}, []


def check(name, ok, detail):
    results[name] = {"ok": bool(ok), **detail}
    print(("PASS " if ok else "FAIL ") + name, json.dumps(detail)[:300])
    if not ok:
        failures.append(name)


# 2-channel envelope recorder: max |x| per 32-sample block for (drums bus, synth bus)
RECORDER = """
async () => {
  const p = window.player, ctx = p.engine.ctx;
  const src = `class Env extends AudioWorkletProcessor{constructor(){super();this.on=false;this.buf=[];
    this.port.onmessage=e=>{this.on=e.data;if(!e.data){this.port.postMessage(this.buf);this.buf=[];}};}
    process(inp){const x=inp[0];if(!this.on||x.length<2)return true;for(let o=0;o<128;o+=32){let a=0,b=0;
    for(let i=o;i<o+32;i++){a=Math.max(a,Math.abs(x[0][i]));b=Math.max(b,Math.abs(x[1][i]));}this.buf.push(currentFrame+o,a,b);}return true;}}
    registerProcessor('env',Env);`;
  await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([src], {type: 'application/javascript'})));
  const node = new AudioWorkletNode(ctx, 'env', {numberOfInputs: 1, numberOfOutputs: 1, outputChannelCount: [1],
                                                 channelCount: 2, channelCountMode: 'explicit', channelInterpretation: 'discrete'});
  const m = new ChannelMergerNode(ctx, {numberOfInputs: 2});
  p.engine.tracks.get('drums').gain.connect(m, 0, 0);
  p.engine.tracks.get('synth').gain.connect(m, 0, 1);
  m.connect(node).connect(new GainNode(ctx, {gain: 0})).connect(ctx.destination);
  window.__rec = node;
  window.__an = new AnalyserNode(ctx, {fftSize: 2048});
  p.engine.master.connect(window.__an);
}
"""
REC_START = "() => window.__rec.port.postMessage(true)"
REC_STOP = "() => new Promise(r => { window.__rec.port.onmessage = e => r(e.data); window.__rec.port.postMessage(false); })"
RMS = """async () => { const a = window.__an, x = new Float32Array(a.fftSize); let m = 0;
  for (let k = 0; k < 8; k++) { a.getFloatTimeDomainData(x); let s = 0; for (const v of x) s += v * v; m = Math.max(m, Math.sqrt(s / x.length)); await new Promise(r => setTimeout(r, 40)); }
  return m; }"""
# position + highlighted cell + expected cell, all read in the same JS turn
SAMPLE = """() => { const p = window.player, e = p.engine, s = p.score;
  const pos = e.audiblePosition(); const cells = s.cells; let exp = -1;
  for (let i = 0; i < cells.length; i++) if (cells[i].t <= pos) exp = i;
  return {ctx: e.ctx.currentTime, perf: performance.now(), pos, clock: e.position, cell: Number(s.container.dataset.cell), exp}; }"""


def lag_ms(env, sr, rate_note):
    """cross-correlate onset envelopes (positive diff) of drums vs synth; returns lag in ms (synth - drums)."""
    a = np.array(env, float).reshape(-1, 3)
    d, s = np.maximum(np.diff(a[:, 1]), 0), np.maximum(np.diff(a[:, 2]), 0)
    d, s = d - d.mean(), s - s.mean()
    blk = 32 / sr * 1000
    max_lag = int(40 / blk)
    lags = range(-max_lag, max_lag + 1)
    cc = [np.dot(d[max_lag:-max_lag], np.roll(s, -k)[max_lag:-max_lag]) for k in lags]
    k = list(lags)[int(np.argmax(cc))]
    return {"lag_ms": round(k * blk, 2), "resolution_ms": round(blk, 2), "blocks": len(a), "note": rate_note}


def main():
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1", "--directory", str(HERE / "proto")],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(0.7)
    try:
        with sync_playwright() as pw:
            b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"], env={**os.environ, "LD_LIBRARY_PATH": LIBS})
            page = b.new_page(viewport={"width": 1280, "height": 860})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            posts = []

            def on_post(route):
                posts.append(json.loads(route.request.post_data))
                route.fulfill(status=200, body="{}", content_type="application/json")
            page.route("**/api/hits", on_post)
            t0 = time.time()
            page.goto(f"http://127.0.0.1:{PORT}/index.html")
            page.wait_for_selector("body[data-ready='1']", timeout=60000)
            info = page.evaluate("() => ({loadMs: player.loadMs, sr: player.engine.ctx.sampleRate, dur: player.engine.duration,"
                                 " tracks: [...player.engine.tracks.values()].map(t => [t.id, !!t.buffer, t.db, t.muted]),"
                                 " renderMs: player.score.renderMs, rows: player.score.rows.length, outLat: player.engine.ctx.outputLatency,"
                                 " baseLat: player.engine.ctx.baseLatency})")
            check("load", info["dur"] > 29 and not errors, {**info, "wall_s": round(time.time() - t0, 2), "errors": errors})
            page.evaluate(RECORDER)
            sr = info["sr"]

            # --- play at 1.0x
            page.click(".dx-play")
            time.sleep(0.4)
            page.evaluate(REC_START)
            samples = []
            for _ in range(25):
                samples.append(page.evaluate(SAMPLE))
                time.sleep(0.2)
            env1 = page.evaluate(REC_STOP)
            S = samples
            slope_ctx = (S[-1]["clock"] - S[0]["clock"]) / (S[-1]["ctx"] - S[0]["ctx"])
            slope_wall = (S[-1]["pos"] - S[0]["pos"]) / ((S[-1]["perf"] - S[0]["perf"]) / 1000)
            match = np.mean([s["cell"] == s["exp"] for s in S])
            maxoff = max(abs(s["cell"] - s["exp"]) for s in S)
            check("highlight_follows_clock_1x", abs(slope_ctx - 1) < 1e-6 and match >= 0.8 and maxoff <= 1 and S[-1]["cell"] > S[0]["cell"] + 15,
                  {"slope_pos_per_ctx_s": slope_ctx, "slope_pos_per_wall_s": round(slope_wall, 4), "cell_match_frac": float(match),
                   "max_cell_offset": int(maxoff), "cells": [S[0]["cell"], S[-1]["cell"]]})
            page.screenshot(path=str(HERE / "screenshots/01-playing-1x.png"))

            # --- speed 0.75 via the UI
            page.select_option(".dx-speed", "0.75")
            time.sleep(0.4)
            page.evaluate(REC_START)
            samples = []
            for _ in range(25):
                samples.append(page.evaluate(SAMPLE))
                time.sleep(0.2)
            env2 = page.evaluate(REC_STOP)
            S = samples
            slope_ctx = (S[-1]["clock"] - S[0]["clock"]) / (S[-1]["ctx"] - S[0]["ctx"])
            slope_wall = (S[-1]["pos"] - S[0]["pos"]) / ((S[-1]["perf"] - S[0]["perf"]) / 1000)
            match = np.mean([s["cell"] == s["exp"] for s in S])
            check("speed_075", abs(slope_ctx - 0.75) < 1e-6 and match >= 0.8,
                  {"slope_pos_per_ctx_s": slope_ctx, "slope_pos_per_wall_s": round(slope_wall, 4), "cell_match_frac": float(match)})
            page.screenshot(path=str(HERE / "screenshots/02-playing-075x.png"))

            # --- synth vs stem sync (cross-correlation of onset envelopes) + scheduler log
            l1, l2 = lag_ms(env1, sr, "1.0x"), lag_ms(env2, sr, "0.75x")
            sched = page.evaluate("() => { const p = player; p.synth.log = []; return new Promise(r => setTimeout(() => r(p.synth.log.map(x => x.when - p.engine.ctxTimeOf(x.t))), 1500)); }")
            check("synth_sync", abs(l1["lag_ms"]) <= 2 and abs(l2["lag_ms"]) <= 2,
                  {"at_1x": l1, "at_075x": l2, "sched_err_max_s": max(map(abs, sched)) if sched else None, "n_sched": len(sched)})

            # --- seek
            page.evaluate("() => player.engine.seek(20)")
            time.sleep(0.3)
            s = page.evaluate(SAMPLE)
            check("seek", 20 <= s["pos"] <= 20 + 0.3 * 0.75 + 0.05 and abs(s["cell"] - s["exp"]) <= 1, s)
            page.select_option(".dx-speed", "1")

            # --- mute: all four muted -> silence at master; unmute drums -> signal
            for tid in ["drums", "no_drums", "synth"]:
                page.click(f".dx-mute-{tid}")
            time.sleep(0.25)
            rms_muted = page.evaluate(RMS)
            page.click(".dx-mute-drums")
            time.sleep(0.25)
            rms_drums = page.evaluate(RMS)
            gains = page.evaluate("() => Object.fromEntries([...player.engine.tracks.values()].map(t => [t.id, t.gain.gain.value]))")
            check("mute", rms_muted < 1e-4 and rms_drums > 0.01, {"rms_all_muted": rms_muted, "rms_drums_only": rms_drums, "gains": gains})
            for tid in ["no_drums", "synth"]:
                page.click(f".dx-mute-{tid}")

            # --- lazy original: unmute -> fetched, decoded, started in sync with the running clock
            page.click(".dx-mute-mix")
            page.wait_for_function("() => !!player.engine.tracks.get('mix').buffer && !!player.engine.tracks.get('mix').src", timeout=20000)
            check("lazy_original", True, {"mix_loaded_while_playing": True})
            page.click(".dx-mute-mix")

            # --- grid change while playing: audio not restarted, position continuous
            a = page.evaluate(SAMPLE)
            srcs_before = page.evaluate("() => (window.__src = player.engine.tracks.get('drums').src, 1)")
            page.fill("#bpm", "100")
            page.dispatch_event("#bpm", "change")
            time.sleep(0.3)
            bnow = page.evaluate(SAMPLE)
            same_src = page.evaluate("() => window.__src === player.engine.tracks.get('drums').src && player.engine.playing")
            ncells = page.evaluate("() => player.score.cells.length")
            adv = bnow["clock"] - a["clock"]
            dt = bnow["ctx"] - a["ctx"]
            check("regrid_keeps_audio", same_src and abs(adv - dt) < 1e-6 and ncells != 236,
                  {"same_source_node": same_src, "pos_advance": adv, "ctx_advance": dt, "cells_after": ncells})
            page.fill("#bpm", "120")
            page.dispatch_event("#bpm", "change")

            # --- edit: toggle a TT hit on cell 10 by clicking it, then remove it again
            page.evaluate("() => { player.engine.pause(); player.engine.seek(0); }")
            n0 = page.evaluate("() => player.hits.length")
            xy = page.evaluate("""() => { const s = player.score, ci = 10, row = s.rows[s.cellRow[ci]], b = row.svg.getBoundingClientRect();
                const l = s.lanes.indexOf('TT'); row.svg.scrollIntoView();
                const b2 = row.svg.getBoundingClientRect();
                return [b2.left + s.cellX[ci] + s.cellW[ci] / 2, b2.top + s.head + (l + 0.5) * s.laneH]; }""")
            page.mouse.click(*xy)
            page.wait_for_timeout(700)
            n1 = page.evaluate("() => player.hits.length")
            synth_has = page.evaluate("() => player.synth.hits.some(h => h.lane === 'TT' && h.src === 'user')")
            drawn = page.locator("rect.dx-hit.dx-TT.dx-user").count()
            page.screenshot(path=str(HERE / "screenshots/03-after-edit.png"))
            page.mouse.click(*xy)
            page.wait_for_timeout(700)
            n2 = page.evaluate("() => player.hits.length")
            check("edit_toggle_and_post", n1 == n0 + 1 and n2 == n0 and synth_has and drawn == 1 and len(posts) >= 2
                  and len(posts[0]["hits"]) == n0 + 1 and len(posts[-1]["hits"]) == n0,
                  {"hits": [n0, n1, n2], "synth_updated": synth_has, "drawn_user_hits": drawn, "posts": [len(p["hits"]) for p in posts]})

            # --- scale: 5-minute grid render, 5-minute offline synth render, waveform peaks
            perf = page.evaluate("""() => {
                const p = player, base = p.hits, out = {};
                const cells = makeCells(120, 0.5, 4, 300); const hits = [];
                for (let k = 0; k < 10; k++) for (const h of base) hits.push({...h, t: h.t + 30 * k});
                window.__hits300 = hits;
                let t = performance.now(); p.setHits(hits); p.setGrid(cells); out.score_render_ms = performance.now() - t;
                out.cells = cells.length; out.hits = hits.length; out.svg_nodes = p.score.container.querySelectorAll('*').length;
                t = performance.now(); for (let k = 0; k < 20; k++) p.score.update(17.3 + k * 0.37); out.update_ms_per_frame = (performance.now() - t) / 20;
                p.setHits(base); p.setGrid(makeCells(120, 0.5, 4, p.engine.duration));
                return out; }""")
            print("score timing", perf, flush=True)
            perf["offline_synth_ms"] = page.evaluate("""async () => { const { renderHits } = await import('./player.js');
                const out = {};
                for (const d of [30, 300]) { const hs = window.__hits300.filter(h => h.t < d);
                  const t = performance.now(); await renderHits(hs, d, 44100); out[d + 's_' + hs.length + 'hits'] = performance.now() - t; }
                return out; }""")
            check("scale_5min", perf["score_render_ms"] < 2000, perf)
            check("no_page_errors", not errors, {"errors": errors})
            b.close()
    finally:
        srv.terminate()
        srv.wait()
    results["loadavg"] = os.getloadavg()
    (HERE / "results/test_player.json").write_text(json.dumps(results, indent=1))
    print("FAILED:" if failures else "ALL PASSED", failures)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
