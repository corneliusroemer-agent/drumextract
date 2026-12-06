"""Score-grid accuracy from saved tracker output (results/*.json written by eval_beats.py).

For every annotated GTZAN beat (time, beat-number-in-bar) we ask what the score would show:
quantize the annotated beat time to 16ths on the method's grid and count it correct when it lands
on a beat cell (sub == 0) with the annotated beat number.  This needs the right tempo, the right
phase within the beat and the right bar phase at once.  Beats in the first 5 s are skipped, as in
mir_eval.  Grids:
  fixed   : v0.2 style, one BPM (60 / median IBI of the method's beats), bar 1 = first beat
  map     : grid.TempoMap.from_beats(beats, downbeats)  (tracker's own downbeats)
Usage: grid_eval.py results/<method>__<cond>__<set>.json ...
"""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import grid  # noqa: E402
from eval_beats import DATA  # noqa: E402


def ref(id_):
    g, n = id_.split(".")
    a = np.loadtxt(DATA / f"ann_gtzan/beats/gtzan_{g}_{n}.beats", ndmin=2)
    return a[a[:, 0] >= 5]


def acc(tm, r, meter_ok=True):
    ok = 0
    for t, num in r:
        bar, beat, sub = tm.to_bbs(t, 4)
        ok += (sub == 0 and beat + 1 == int(num))
    return ok / max(len(r), 1)


def main(files):
    print(f"{'file':44s} {'fixed':>6s} {'map':>6s}")
    out = {}
    for f in files:
        rows = json.load(open(f))
        fx, mp = [], []
        for id_, r in rows.items():
            b, d = np.array(r["beats"]), np.array(r["downbeats"])
            rr = ref(id_)
            if len(b) < 2:
                fx.append(0), mp.append(0)
                continue
            fixed = grid.TempoMap.constant(60 / np.median(np.diff(b)), b[0], 4, r["dur"])
            fx.append(acc(fixed, rr))
            mp.append(acc(grid.TempoMap.from_beats(b, d, duration=r["dur"]), rr))
        out[Path(f).stem] = {"fixed": float(np.mean(fx)), "map": float(np.mean(mp)), "n": len(fx)}
        print(f"{Path(f).stem:44s} {np.mean(fx):6.3f} {np.mean(mp):6.3f}")
    return out


if __name__ == "__main__":
    res = main(sys.argv[1:])
    json.dump(res, open(HERE / "results/grid_eval.json", "w"), indent=1)
