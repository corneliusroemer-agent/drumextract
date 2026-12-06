"""Evaluate beat/downbeat trackers on GTZAN-Rhythm annotations.

  eval_beats.py --set mix_set.txt --cond mix --methods librosa,madmom,bt_final0
cond: mix (GTZAN clip), drums (htdemucs drum stem), sum (drums + no_drums), nodrums.
A method suffixed "+kp" uses the method's beats, ignores its downbeats and infers the bar phase
from v0.2 kick/snare hits (grid.infer_downbeat_phase), i.e. the no-downbeat fallback.
Writes results/<method>__<cond>__<set>.json with per-track metrics and seconds.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import mir_eval

HERE = Path(__file__).resolve().parent
DATA = Path.home() / "work/drumextract/data/03-beat-tracking"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path.home() / "work/drumextract/v02-original"))
import trackers  # noqa: E402
import grid  # noqa: E402


def load(id_, cond):
    g = id_.split(".")[0]
    if cond == "mix":
        y, sr = sf.read(DATA / f"gtzan/genres/{g}/{id_}.wav", dtype="float32")
    else:
        st = DATA / f"stems/htdemucs/{id_}"
        parts = {"drums": ["drums"], "nodrums": ["no_drums"], "sum": ["drums", "no_drums"]}[cond]
        y = None
        for p in parts:
            a, sr = sf.read(st / f"{p}.wav", dtype="float32")
            y = a if y is None else y + a
    if y.ndim == 2:
        y = y.mean(1)
    return y, sr


def reference(id_):
    g, n = id_.split(".")
    a = np.loadtxt(DATA / f"ann_gtzan/beats/gtzan_{g}_{n}.beats", ndmin=2)
    return a[:, 0], a[a[:, 1] == 1, 0]


def metrics(ref_b, ref_d, est_b, est_d):
    rb, eb = mir_eval.beat.trim_beats(ref_b), mir_eval.beat.trim_beats(np.asarray(est_b, float))
    rd, ed = mir_eval.beat.trim_beats(ref_d), mir_eval.beat.trim_beats(np.asarray(est_d, float))
    f = mir_eval.beat.f_measure(rb, eb)
    _, cmlt, _, amlt = mir_eval.beat.continuity(rb, eb) if len(eb) > 1 and len(rb) > 1 else (0, 0, 0, 0)
    fd = mir_eval.beat.f_measure(rd, ed) if len(rd) else float("nan")
    # tempo: median inter-beat interval within 4 %
    tempo_ok = bool(len(est_b) > 2 and abs(np.median(np.diff(est_b)) / np.median(np.diff(ref_b)) - 1) < 0.04)
    return {"F": f, "CMLt": cmlt, "AMLt": amlt, "F_db": fd, "tempo_ok": tempo_ok}


def kick_phase_downbeats(beats, y, sr, tmpdir):
    import engine  # v0.2
    p = Path(tmpdir) / "kp.wav"
    sf.write(p, y, sr)
    hits, _, _ = engine.analyze(p)
    k = [h.time for h in hits if h.lane == "BD"]
    s = [h.time for h in hits if h.lane == "SD"]
    ph = grid.infer_downbeat_phase(beats, 4, k, s)
    return np.asarray(beats)[ph::4]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", required=True)
    ap.add_argument("--cond", default="mix")
    ap.add_argument("--methods", required=True)
    a = ap.parse_args()
    import torch
    torch.set_num_threads(int(os.environ.get("OMP_NUM_THREADS", 4)))
    ids = [l.strip() for l in open(HERE / a.set) if l.strip()]
    (HERE / "results").mkdir(exist_ok=True)
    tmpdir = DATA / "tmp"
    tmpdir.mkdir(exist_ok=True)
    for m in a.methods.split(","):
        base, kp = m.split("+")[0], m.endswith("+kp")
        rows = {}
        for id_ in ids:
            y, sr = load(id_, a.cond)
            t0 = time.perf_counter()
            b, d = trackers.track(base, y, sr)
            dt = time.perf_counter() - t0
            if kp:
                d = kick_phase_downbeats(b, y, sr, tmpdir)
            rb, rd = reference(id_)
            r = metrics(rb, rd, b, d)
            r["sec"] = dt
            r["dur"] = len(y) / sr
            r["beats"] = np.round(b, 3).tolist()
            r["downbeats"] = np.round(d, 3).tolist()
            rows[id_] = r
        out = HERE / f"results/{m}__{a.cond}__{Path(a.set).stem}.json"
        json.dump(rows, open(out, "w"))
        v = list(rows.values())
        print(f"{m:16s} {a.cond:6s} n={len(v):3d} F={np.mean([x['F'] for x in v]):.3f} "
              f"AMLt={np.mean([x['AMLt'] for x in v]):.3f} F_db={np.nanmean([x['F_db'] for x in v]):.3f} "
              f"tempo={np.mean([x['tempo_ok'] for x in v]):.2f} sec/track={np.mean([x['sec'] for x in v]):.2f}",
              flush=True)


if __name__ == "__main__":
    main()
