"""Run adtof.js in headless Chromium (onnxruntime-web WASM) on eval demucs_drums stems.

    flock ~/work/drumextract/.heavy.lock .venv/bin/python run_browser.py [--threads N] [--coi] [--ids a,b] OUT
Writes OUT/preds/<id>.json (lane dict for evaluate.py), OUT/hits/<id>.json ([{t,lane,vel}]), OUT/timing.json.
Serves data/09-browser-adtof/www on 127.0.0.1:8775 (8776 with --coi).
"""
import argparse, json, os, subprocess, sys, time
from pathlib import Path
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = Path.home() / "work/drumextract"
IDS = ["mdb_80sRock", "mdb_Disco", "mdb_Punk", "enst_d1_108_rock-60s_sticks", "enst_d2_136_midi_disco-108_sticks",
       "enst_d3_131_funk_sticks"]
ap = argparse.ArgumentParser()
ap.add_argument("out"); ap.add_argument("--threads", type=int, default=1); ap.add_argument("--coi", action="store_true")
ap.add_argument("--ids", default=",".join(IDS))
a = ap.parse_args()
out = Path(a.out); (out / "preds").mkdir(parents=True, exist_ok=True); (out / "hits").mkdir(exist_ok=True)
port = 8776 if a.coi else 8775
srv = subprocess.Popen([sys.executable, str(HERE / "serve.py"), str(port)] + (["--coi"] if a.coi else []))
time.sleep(1)
man = {m["id"]: m for m in json.load(open(ROOT / "data/eval/manifest.json"))}
JS = """async ({url, threads}) => {
  const ort = await import('./ort/ort.wasm.min.mjs');
  ort.env.wasm.wasmPaths = new URL('./ort/', location.href).href;
  ort.env.wasm.numThreads = threads;
  const A = await import('./adtof.js'), {readWav} = await import('./wav.js');
  const {channels, sr} = readWav(await (await fetch(url)).arrayBuffer());
  const mono = A.downmix(channels);
  const marks = {}, t0 = performance.now();
  const hits = await A.transcribe(mono, {ort, modelUrl: './adtof_frame_rnn.onnx', sr,
    onProgress: (stage, f) => { if (f === 1 || f === 0) marks[stage + f] = performance.now() - t0; }});
  return {hits, ms: performance.now() - t0, marks, dur: mono.length / sr, coi: self.crossOriginIsolated};
}"""
env = {**os.environ, "LD_LIBRARY_PATH": str(ROOT / "data/player/syslibs/usr/lib/x86_64-linux-gnu")}
timing = []
try:
    with sync_playwright() as p:
        b = p.chromium.launch(env=env)
        pg = b.new_page()
        pg.on("console", lambda m: print("console:", m.text) if m.type in ("error", "warning") else None)
        pg.goto(f"http://127.0.0.1:{port}/index.html")
        for i, id_ in enumerate(a.ids.split(",")):
            rel = Path(man[id_]["demucs_drums"]).relative_to(ROOT / "data/eval/stems")
            r = pg.evaluate(JS, {"url": f"./stems/{rel}", "threads": a.threads})
            hits = r.pop("hits")
            (out / "hits" / f"{id_}.json").write_text(json.dumps(hits))
            (out / "preds" / f"{id_}.json").write_text(json.dumps({l: [h["t"] for h in hits if h["lane"] == l] for l in ("BD", "SD", "HH", "TT", "CY")}))
            r.update(id=id_, n_hits=len(hits), first=(i == 0), ms_per_min=r["ms"] / r["dur"] * 60)
            print(json.dumps(r)); timing.append(r)
        b.close()
finally:
    srv.terminate()
(out / "timing.json").write_text(json.dumps(timing, indent=1))
