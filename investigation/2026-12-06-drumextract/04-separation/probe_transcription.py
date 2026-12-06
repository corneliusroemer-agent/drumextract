"""Does the stem variant change downstream transcription? v0.2 classifier on each stem set.

    probe_transcription.py <stems_name> [<stems_name> ...]
reads data/eval/stems/<stems_name>/<id>/drums.wav, writes preds to results/preds_<stems_name>/,
then scores with topic 01's evaluate.py (micro totals over tracks, 50 ms window).
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path.home() / "work/drumextract"
sys.path.insert(0, str(ROOT / "v02-original"))
import engine  # noqa: E402

HERE = Path(__file__).resolve().parent
HARNESS = ROOT / "investigation/2026-12-06-drumextract/01-eval-harness/evaluate.py"

for name in sys.argv[1:]:
    out = HERE / "results" / f"preds_{name}"
    out.mkdir(parents=True, exist_ok=True)
    ids = []
    for d in sorted((ROOT / "data/eval/stems" / name).iterdir()):
        if not (d / "drums.wav").exists():
            continue
        hits, _, _ = engine.analyze(d / "drums.wav")
        pred = {"BD": [], "SD": [], "HH": []}
        for h in hits:
            pred[h.lane].append(h.time)
        (out / f"{d.name}.json").write_text(json.dumps(pred))
        ids.append(d.name)
    print(f"=== {name}: {len(ids)} tracks", flush=True)
    subprocess.run([str(ROOT / ".venv/bin/python"), str(HARNESS), "--preds", str(out), "--quiet",
                    "--ids", ",".join(ids), "--json", str(HERE / "results" / f"f_{name}.json")], check=True)
