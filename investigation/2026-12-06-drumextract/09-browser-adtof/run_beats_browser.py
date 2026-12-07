"""Run beats.js in headless Chromium (WASM) on demo tracks: beat_this small0/final0 ONNX and the JS fallback.
Scores against Python beat_this final0 (py_reference.py beats) with mir_eval.

    flock ~/work/drumextract/.heavy.lock .venv/bin/python run_beats_browser.py [--names a,b] [--modes small0,final0,fallback]
Writes data/09-browser-adtof/beats/<name>.js_<mode>.json and 09-browser-adtof/results/beats.json.
"""
import argparse, json, os, subprocess, sys, time
from pathlib import Path
import numpy as np
import mir_eval
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / "work/drumextract"
D = ROOT / "data/09-browser-adtof/beats"
ap = argparse.ArgumentParser()
ap.add_argument("--names", default="delay-rock,c-funk,acid-jazz"); ap.add_argument("--modes", default="small0,final0,fallback")
ap.add_argument("--threads", type=int, default=1)
a = ap.parse_args()
JS = """async ({url, model, hits, threads}) => {
  const ort = await import('./ort/ort.wasm.min.mjs');
  ort.env.wasm.wasmPaths = new URL('./ort/', location.href).href;
  ort.env.wasm.numThreads = threads;
  const B = await import('./beats.js'), A = await import('./adtof.js'), {readWav} = await import('./wav.js');
  const {channels, sr} = readWav(await (await fetch(url)).arrayBuffer());
  const mono = A.downmix(channels);
  const t0 = performance.now();
  const r = await B.track(mono, sr, model ? {ort, modelUrl: model} : {hits});
  return {...r, ms: performance.now() - t0, dur: mono.length / sr};
}"""


def score(ref, est):
    f = lambda r, e: float(mir_eval.beat.f_measure(mir_eval.beat.trim_beats(np.array(r)), mir_eval.beat.trim_beats(np.array(e))))
    return {"beat_f": f(ref["beats"], est["beats"]), "downbeat_f": f(ref["downbeats"], est["downbeats"]) if len(est["downbeats"]) else 0.0}


srv = subprocess.Popen([sys.executable, str(HERE / "serve.py"), "8777"]); time.sleep(1)
env = {**os.environ, "LD_LIBRARY_PATH": str(ROOT / "data/player/syslibs/usr/lib/x86_64-linux-gnu")}
rows = []
try:
    with sync_playwright() as p:
        b = p.chromium.launch(env=env)
        pg = b.new_page()
        pg.on("console", lambda m: print("console:", m.text) if m.type == "error" else None)
        pg.goto("http://127.0.0.1:8777/index.html")
        for n in a.names.split(","):
            hits = json.loads((ROOT / f"data/demos/build/{n}/hits.json").read_text()) if (ROOT / f"data/demos/build/{n}/hits.json").exists() else []
            for mode in a.modes.split(","):
                model = f"./beat_this_{mode}.onnx" if mode != "fallback" else None
                r = pg.evaluate(JS, {"url": f"./beatwav/{n}.wav", "model": model, "hits": hits, "threads": a.threads})
                (D / f"{n}.js_{mode}.json").write_text(json.dumps(r))
                row = {"name": n, "mode": mode, "n_beats": len(r["beats"]), "n_down": len(r["downbeats"]),
                       "s": round(r["ms"] / 1000, 2), "s_per_min": round(r["ms"] / 1000 / r["dur"] * 60, 2), "dur": round(r["dur"], 1)}
                for ck in ("final0", "small0"):
                    ref = json.loads((D / f"{n}.{ck}.json").read_text())
                    row.update({f"{k}_vs_py_{ck}": round(v, 4) for k, v in score(ref, r).items()})
                print(json.dumps(row), flush=True); rows.append(row)
        b.close()
finally:
    srv.terminate()
(HERE / "results").mkdir(exist_ok=True)
(HERE / "results/beats.json").write_text(json.dumps(rows, indent=1))
