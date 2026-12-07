"""Score every results/preds/<transcriber>_<input> dir with the box harness (evaluate.py), all 87 and MDB 23.
Writes results/scores/<transcriber>_<input>_<subset>.json and results/summary.md (markdown tables)."""
import os
import json, math, sys
from pathlib import Path

ROOT = Path(os.environ.get("DRUMEXTRACT_GPU_ROOT", Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(ROOT / "boxcode/investigation/2026-12-06-drumextract/01-eval-harness"))
import evaluate  # noqa: E402

BOX = "/home/agent/work/drumextract/data/"
manifest = json.loads((ROOT / "data/eval/manifest.json").read_text())
for m in manifest:
    m["ref"] = m["ref"].replace(BOX, str(ROOT / "data") + "/")
local_manifest = ROOT / "tmp/manifest_local.json"
local_manifest.write_text(json.dumps(manifest))

out = ROOT / "results/scores"; out.mkdir(parents=True, exist_ok=True)
TR = [("v02", "v0.2"), ("adtof", "ADTOF")]
INP = [("mix", "full mix"), ("demucs", "Demucs stem"), ("drums", "drum-only (GT)")]
SUB = [("all", None, "all 87 tracks"), ("mdb", "mdb_", "MDB 23"), ("enst", "enst_", "ENST 64")]
f = lambda x: "-" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.2f}"
lines = []
for sk, prefix, title in SUB:
    lines += [f"### {title}", "", "| transcriber | input | BD | SD | HH | TT | CY | macro BD/SD/HH |", "|---|---|---|---|---|---|---|---|"]
    for tk, tn in TR:
        for ik, iname in INP:
            argv = ["--preds", str(ROOT / f"results/preds/{tk}_{ik}"), "--manifest", str(local_manifest), "--quiet",
                    "--json", str(out / f"{tk}_{ik}_{sk}.json")]
            if prefix:
                argv += ["--prefix", prefix]
            agg = evaluate.main(argv)
            mi = agg["micro"]
            lines.append(f"| {tn} | {iname} | " + " | ".join(f(mi[l]["f"]) if l in mi else "-" for l in evaluate.LANES)
                         + f" | {f(agg['macro_BD_SD_HH'])} |")
    lines.append("")
(ROOT / "results/summary.md").write_text("\n".join(lines))
print("\n".join(lines))
