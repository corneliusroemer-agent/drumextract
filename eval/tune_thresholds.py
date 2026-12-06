"""Per-lane ADTOF peak-picking thresholds for Demucs-stem input, with a cross-dataset split.

1. Cache activations: ADTOF on every manifest item's `demucs_drums` (peak-normalised like the app).
2. For each lane and threshold in a grid, pick peaks and score with the 01 harness (micro F).
3. Tune on ENST -> test on MDB, and tune on MDB -> test on ENST. Report default vs tuned.

    .venv/bin/python eval/tune_thresholds.py [--input demucs_drums] [--out eval/results/thresholds_demucs.json]
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "investigation/2026-12-06-drumextract/01-eval-harness"))
from evaluate import evaluate  # noqa: E402

from drumextract import transcribe as T  # noqa: E402

LANES = ("BD", "SD", "HH", "TT", "CY")
GRID = [round(x, 2) for x in np.arange(0.04, 0.62, 0.02)]

ap = argparse.ArgumentParser()
ap.add_argument("--input", default="demucs_drums")
ap.add_argument("--out", default=str(ROOT / "eval/results/thresholds_demucs.json"))
ap.add_argument("--cache", default=str(ROOT / "data/evalcache"))
a = ap.parse_args()
cache = Path(a.cache) / a.input
cache.mkdir(parents=True, exist_ok=True)
items = [i for i in json.load(open(ROOT / "data/eval/manifest.json")) if i.get(a.input)]

acts, refs = {}, {}
for it in items:
    f = cache / f"{it['id']}.npy"
    if not f.exists():
        import librosa
        y, _ = librosa.load(it[a.input], sr=T.SR, mono=True)
        y = y * (10 ** (-1 / 20) / max(float(np.abs(y).max()), 1e-6))
        np.save(f, T.activations(T.stft_mag(y)))
    acts[it["id"]] = np.load(f)
    refs[it["id"]] = json.load(open(it["ref"]))
print(f"{len(acts)} items cached in {cache}")


def counts(ids, lane, thr):
    tp = nr = ne = 0
    for i in ids:
        if lane not in refs[i]:
            continue
        est = (T._peaks(acts[i][:, T.COLS.index(lane)], thr) / T.FPS).tolist()
        r = evaluate({lane: est}, {lane: refs[i][lane]})[lane]
        tp += round(r["r"] * r["n_ref"]) if r["n_ref"] else 0
        nr += r["n_ref"]
        ne += r["n_est"]
    return tp, nr, ne


def f(tp, nr, ne):
    p = tp / ne if ne else 0.0
    r = tp / nr if nr else 0.0
    return 2 * p * r / (p + r) if p + r else 0.0, p, r


sets = {"mdb": [i for i in acts if i.startswith("mdb_")], "enst": [i for i in acts if i.startswith("enst_")]}
table = {s: {lane: {thr: counts(ids, lane, thr) for thr in sorted(set(GRID) | {T.THRESHOLDS[lane]})} for lane in LANES}
         for s, ids in sets.items()}
result = {"input": a.input, "grid": GRID, "default": T.THRESHOLDS, "splits": {}}
for train, test in (("enst", "mdb"), ("mdb", "enst")):
    tuned = {lane: max(table[train][lane], key=lambda t: f(*table[train][lane][t])[0]) for lane in LANES}
    rows = {}
    for lane in LANES:
        d, t = f(*table[test][lane][T.THRESHOLDS[lane]]), f(*table[test][lane][tuned[lane]])
        rows[lane] = {"default": [round(x, 3) for x in d], "tuned": [round(x, 3) for x in t], "thr": tuned[lane]}
    m = lambda k: round(float(np.mean([rows[l][k][0] for l in ("BD", "SD", "HH")])), 3)
    result["splits"][f"tune_{train}_test_{test}"] = {"thresholds": tuned, "lanes": rows,
                                                     "macro3_default": m("default"), "macro3_tuned": m("tuned")}
# thresholds tuned on everything (what the app would ship), for reference
pooled = {lane: max(GRID, key=lambda t: f(*[sum(x) for x in zip(table["mdb"][lane][t], table["enst"][lane][t])])[0]) for lane in LANES}
result["pooled_thresholds"] = pooled
Path(a.out).parent.mkdir(parents=True, exist_ok=True)
Path(a.out).write_text(json.dumps(result, indent=1))
for k, v in result["splits"].items():
    print(k, "thresholds", v["thresholds"], "macro3", v["macro3_default"], "->", v["macro3_tuned"])
    for lane, r in v["lanes"].items():
        print(f"  {lane}: default F/P/R {r['default']}  tuned@{r['thr']} {r['tuned']}")
print("pooled", pooled)

# per-dataset F curves, and a choice that only moves a lane's threshold if both datasets gain
result["curves"] = {s: {lane: {str(t): round(f(*table[s][lane][t])[0], 4) for t in GRID} for lane in LANES} for s in sets}
both = {}
for lane in LANES:
    d = T.THRESHOLDS[lane]
    base = [f(*table[s][lane][d])[0] for s in sets]
    gains = {t: [f(*table[s][lane][t])[0] - b for s, b in zip(sets, base)] for t in GRID}
    ok = {t: g for t, g in gains.items() if min(g) > 0.002}
    both[lane] = max(ok, key=lambda t: sum(ok[t])) if ok else d
result["both_gain_thresholds"] = both
result["both_gain_scores"] = {s: {lane: [round(x, 3) for x in f(*table[s][lane][both[lane]])] for lane in LANES} for s in sets}
result["default_scores"] = {s: {lane: [round(x, 3) for x in f(*table[s][lane][T.THRESHOLDS[lane]])] for lane in LANES} for s in sets}
Path(a.out).write_text(json.dumps(result, indent=1))
print("both-gain thresholds", both)
for s in sets:
    print(s, "default", {l: v[0] for l, v in result["default_scores"][s].items()}, "->", {l: v[0] for l, v in result["both_gain_scores"][s].items()})
for lane in ("BD", "SD", "TT"):
    print(lane, " ".join(f"{t}:{result['curves']['mdb'][lane][str(t)]:.3f}/{result['curves']['enst'][lane][str(t)]:.3f}" for t in GRID[::2]))
