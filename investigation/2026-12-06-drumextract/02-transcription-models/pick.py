"""Peak picking on ADTOF activations -> lane onset dicts; evaluation with the topic-01 harness.

Usage:
  pick.py eval  ACTS_DIR [--thr 0.22,0.24,0.32,0.22,0.30] [--picker madmom|port] [--write PRED_DIR]
  pick.py tune  ACTS_DIR          # per-lane threshold sweep: all-tracks (optimistic) and leave-one-track-out
"""
import argparse, json, math, sys
from pathlib import Path
import numpy as np
from scipy.ndimage import uniform_filter1d, maximum_filter1d

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "01-eval-harness"))
from evaluate import evaluate, aggregate  # noqa: E402

MANIFEST = Path.home() / "work/drumextract/data/eval/manifest.json"
COLS = ["BD", "SD", "TT", "HH", "CY"]          # ADTOF LABELS_5 order (35, 38, 47, 42, 49)
DEFAULT_THR = [0.22, 0.24, 0.32, 0.22, 0.30]  # ADTOF Frame_RNN peakThreshold
FPS = 100


def peaks_madmom(act, thr, fps=FPS, pre_avg=0.1, post_avg=0.01, pre_max=0.02, post_max=0.01, combine=0.02):
    """Faithful to madmom.features.onsets.peak_picking + combine_events('left') as used by ADTOF."""
    pa, po = int(round(pre_avg * fps)), int(round(post_avg * fps))
    ma, mo = int(round(pre_max * fps)), int(round(post_max * fps))
    mov_avg = uniform_filter1d(act, pa + po + 1, mode="constant", origin=int(np.floor((pa - po) / 2)))
    det = act * (act >= mov_avg + thr)
    mov_max = maximum_filter1d(det, ma + mo + 1, mode="constant", origin=int(np.floor((ma - mo) / 2)))
    det = det * (det == mov_max)
    idx = np.nonzero(det)[0]
    keep = []
    for i in idx:  # combine: keep the first of events closer than `combine`
        if not keep or (i - keep[-1]) / fps > combine:
            keep.append(int(i))
    return np.array(keep, int)


def peaks_port(act, thr, fps=FPS):
    sys.path.insert(0, str(Path.home() / "work/drumextract/data/ADTOF-pytorch/src"))
    from adtof_pytorch.post_processing import NotePeakPickingProcessor
    t = NotePeakPickingProcessor(threshold=thr, pre_avg=0.1, post_avg=0.01, pre_max=0.02, post_max=0.01,
                                 combine=0.02, fps=fps).process(act)
    return np.array([int(round(x * fps)) for x, _ in t], int)


def pick(acts, thr, picker="madmom"):
    f = peaks_madmom if picker == "madmom" else peaks_port
    return {lane: (f(acts[:, c], thr[c]) / FPS).tolist() for c, lane in enumerate(COLS)}


def load(acts_dir):
    items = json.loads(MANIFEST.read_text())
    out = {}
    for m in items:
        p = Path(acts_dir) / f"{m['id']}.npy"
        if p.exists():
            out[m["id"]] = (np.load(p), json.loads(Path(m["ref"]).read_text()))
    return out


def score(data, thr, picker="madmom", ids=None):
    per = {i: evaluate(pick(a, thr, picker), r) for i, (a, r) in data.items() if ids is None or i in ids}
    return aggregate(per), per


def fmt(agg):
    m = agg["micro"]
    s = " ".join(f"{l} {m[l]['f']:.3f} ({m[l]['p']:.2f}/{m[l]['r']:.2f})" for l in ["BD", "SD", "HH", "TT", "CY"] if l in m)
    return f"{s} | macro3 {agg['macro_BD_SD_HH']:.3f} macro5 {agg.get('macro_all', math.nan):.3f}"


GRID = np.round(np.arange(0.04, 0.62, 0.02), 2)


def lane_counts(data, c, lane, thr, ids):
    tp = nr = ne = 0
    for i in ids:
        a, r = data[i]
        res = evaluate({lane: (peaks_madmom(a[:, c], thr) / FPS).tolist()}, {lane: r[lane]})[lane]
        tp += res["tp"]; nr += res["n_ref"]; ne += res["n_est"]
    return tp, nr, ne


def tune(data):
    ids = list(data)
    out = {}
    for c, lane in enumerate(COLS):
        # counts per track per threshold, so LOO is cheap
        tab = {i: [lane_counts(data, c, lane, t, [i]) for t in GRID] for i in ids}
        def f_of(sel, k):
            tp = sum(tab[i][k][0] for i in sel); nr = sum(tab[i][k][1] for i in sel); ne = sum(tab[i][k][2] for i in sel)
            return 2 * tp / (nr + ne) if nr + ne else math.nan
        fs = [f_of(ids, k) for k in range(len(GRID))]
        best_all = int(np.nanargmax(fs))
        # leave-one-track-out: choose thr on 22 tracks, count on the held-out one
        tp = nr = ne = 0; chosen = []
        for i in ids:
            rest = [j for j in ids if j != i]
            k = int(np.nanargmax([f_of(rest, k) for k in range(len(GRID))]))
            chosen.append(float(GRID[k]))
            a, b, d = tab[i][k]; tp += a; nr += b; ne += d
        out[lane] = {"thr_all": float(GRID[best_all]), "f_all": fs[best_all],
                     "f_default": f_of(ids, int(np.argmin(np.abs(GRID - DEFAULT_THR[c])))),
                     "f_loo": 2 * tp / (nr + ne) if nr + ne else math.nan,
                     "loo_thr_range": [min(chosen), max(chosen)], "curve": dict(zip(map(float, GRID), fs))}
        print(f"{lane}: default thr {DEFAULT_THR[c]:.2f} F={out[lane]['f_default']:.3f} | best-on-all thr {GRID[best_all]:.2f} "
              f"F={fs[best_all]:.3f} (optimistic) | leave-one-out F={out[lane]['f_loo']:.3f} thr∈{out[lane]['loo_thr_range']}")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["eval", "tune"])
    ap.add_argument("acts")
    ap.add_argument("--thr", default=",".join(map(str, DEFAULT_THR)))
    ap.add_argument("--picker", default="madmom")
    ap.add_argument("--write")
    ap.add_argument("--json")
    a = ap.parse_args()
    data = load(a.acts)
    if a.cmd == "eval":
        thr = [float(x) for x in a.thr.split(",")]
        agg, per = score(data, thr, a.picker)
        print(f"{a.acts} [{len(data)} tracks, {a.picker}, thr={thr}]\n  {fmt(agg)}")
        if a.write:
            Path(a.write).mkdir(parents=True, exist_ok=True)
            for i, (acts, _) in data.items():
                (Path(a.write) / f"{i}.json").write_text(json.dumps(pick(acts, thr, a.picker)))
    else:
        res = tune(data)
        if a.json:
            Path(a.json).write_text(json.dumps(res, indent=1))
