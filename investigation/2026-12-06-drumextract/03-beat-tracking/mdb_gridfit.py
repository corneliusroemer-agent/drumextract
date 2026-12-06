"""Grid fit on MDBDrums (topic 01 manifest): no beat annotations exist there, but the annotated drum
onsets tell how well a grid fits real playing.  For each track: run the tracker on the full mix,
build a grid, snap every annotated BD/SD/HH/TT/CY onset to the nearest 16th, and report the
absolute snap error.  Grids: v0.2 fixed BPM (librosa tempo, bar 1 = first beat) and grid.TempoMap
from each tracker.  Lower error = hits sit on the grid; 50 % chance level for a uniform onset at
120 BPM is ~31 ms mean error.
Usage: mdb_gridfit.py librosa,madmom,bt_final0
"""
import json
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import grid  # noqa: E402
import trackers  # noqa: E402

MAN = Path.home() / "work/drumextract/data/eval/manifest.json"


def snap_err(tm, onsets, subs=4):
    p = tm.position(np.asarray(onsets)) * subs
    return np.abs(np.asarray(onsets) - tm.time(np.round(p) / subs))


def main():
    import torch
    torch.set_num_threads(4)
    methods = sys.argv[1].split(",")
    man = [x for x in json.load(open(MAN)) if x["id"].startswith("mdb_")]
    rows = {}
    for x in man:
        y, sr = sf.read(x["mix"], dtype="float32")
        y = y.mean(1) if y.ndim == 2 else y
        dur = len(y) / sr
        ref = json.load(open(x["ref"]))
        on = np.sort(np.concatenate([np.asarray(v, float) for v in ref.values()]))
        row = {}
        for m in methods:
            t0 = time.perf_counter()
            b, d = trackers.track(m, y, sr)
            sec = time.perf_counter() - t0
            if m == "librosa":
                fixed = grid.TempoMap.constant(60 / np.median(np.diff(b)), b[0], 4, dur, source="fixed")
                e = snap_err(fixed, on)
                row["v02_fixed"] = {"mean_ms": 1000 * e.mean(), "within20": float(np.mean(e <= 0.02)),
                                    "bpm": fixed.median_bpm()}
            tm = grid.TempoMap.from_beats(b, d, duration=dur)
            e = snap_err(tm, on)
            row[m] = {"mean_ms": 1000 * e.mean(), "within20": float(np.mean(e <= 0.02)),
                      "bpm": tm.median_bpm(), "sec": sec}
        rows[x["id"]] = row
        print(x["id"], {k: round(v["mean_ms"], 1) for k, v in row.items()}, flush=True)
    (HERE / "results").mkdir(exist_ok=True)
    json.dump(rows, open(HERE / "results/mdb_gridfit.json", "w"), indent=1)
    keys = list(next(iter(rows.values())).keys())
    for k in keys:
        print(f"{k:12s} mean snap error {np.mean([r[k]['mean_ms'] for r in rows.values()]):5.1f} ms   "
              f"within 20 ms {np.mean([r[k]['within20'] for r in rows.values()]):.3f}")


if __name__ == "__main__":
    main()
