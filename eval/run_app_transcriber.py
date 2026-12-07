"""Run the app's transcriber (drumextract.transcribe = ADTOF) or the v0.2 classifier over the eval
manifest and write one preds JSON per item for eval/evaluate.py.

    .venv/bin/python eval/run_app_transcriber.py --input mix|drums|demucs_drums --out DIR [--prefix mdb_]
"""
import argparse, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

ap = argparse.ArgumentParser()
ap.add_argument("--model", choices=["adtof"], default="adtof")
ap.add_argument("--input", default="mix")
ap.add_argument("--out", required=True)
ap.add_argument("--prefix", default="")
ap.add_argument("--manifest", default=str(ROOT / "data/eval/manifest.json"))
a = ap.parse_args()
from drumextract.transcribe import transcribe
run = lambda p: transcribe(p)
out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
n = 0
for item in json.load(open(a.manifest)):
    if not item["id"].startswith(a.prefix) or not item.get(a.input):
        continue
    hits = run(item[a.input])
    d = {l: [h.time for h in hits if h.lane == l] for l in ("BD", "SD", "HH", "TT", "CY")}
    (out / f"{item['id']}.json").write_text(json.dumps(d))
    n += 1
print(f"{n} items -> {out}")
