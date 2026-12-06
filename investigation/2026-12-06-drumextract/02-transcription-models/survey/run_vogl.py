#!/usr/bin/env python
"""Vogl et al. DAFx18 CRNN drum transcription (madmom 0.16.dev0 fork) -> lane JSON.

Usage: run_vogl.py <wav> <out.json> [--model CRNN_8|CRNN_18|CNN_8|CNN_18|CRNN_3|ENS]
Re-execs itself in the Python 3.8 env that holds the fork (envs/vogl38).
Prints a JSON timing line on stderr: load_s, infer_s, total_s, peak_rss_mb.
"""
import json, os, sys, time, resource

ENV_PY = os.path.expanduser(
    "~/work/drumextract/data/02-transcription-models/envs/vogl38/bin/python")
T0 = time.time()
if os.path.realpath(sys.prefix) != os.path.realpath(os.path.dirname(os.path.dirname(ENV_PY))):
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.execv(ENV_PY, [ENV_PY, "-I", os.path.abspath(__file__)] + sys.argv[1:])

import argparse
ap = argparse.ArgumentParser()
ap.add_argument("wav"); ap.add_argument("out")
ap.add_argument("--model", default="CRNN_8")
ap.add_argument("--threshold", type=float, default=0.15)
ap.add_argument("--no-norm", action="store_true", help="feed the file as is (default: peak-normalise to -1 dBFS)")
ap.add_argument("--save-act", default=None, help="save raw activations (.npy)")
a = ap.parse_args()

from madmom.features.drums import CRNNDrumProcessor, DrumPeakPickingProcessor

# GM pitch -> lane. CRNN_8 classes: BD35 SD38 TT47 HH42 CY49 RD51 bell53 claves75.
LANE = {35: "BD", 36: "BD", 38: "SD", 37: "SD", 39: "SD", 40: "SD",
        41: "TT", 43: "TT", 45: "TT", 47: "TT", 48: "TT", 50: "TT",
        42: "HH", 44: "HH", 46: "HH",
        49: "CY", 51: "CY", 52: "CY", 53: "CY", 55: "CY", 57: "CY", 59: "CY"}
# dropped: 54 tambourine, 56 cowbell, 75 claves/click

t_load0 = time.time()
proc = CRNNDrumProcessor(model=a.model)
# defaults identical to bin/DrumTranscriptor
pp = DrumPeakPickingProcessor(model=a.model, threshold=a.threshold, smooth=0,
                              pre_avg=0.1, post_avg=0.01, pre_max=0.02,
                              post_max=0.01, combine=0.02, fps=100)
t_load = time.time() - t_load0
t_inf0 = time.time()
if a.no_norm:
    inp = a.wav
else:
    # The models were trained on int16-scaled spectrograms with no level normalisation;
    # quiet Demucs stems (-41 dBFS RMS) give near-zero activations, so peak-normalise.
    import numpy as np, scipy.io.wavfile as wf
    from madmom.audio.signal import Signal
    sr, x = wf.read(a.wav)
    x = x.astype(np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr != 44100:
        from scipy.signal import resample_poly
        from math import gcd
        g = gcd(sr, 44100); x = resample_poly(x, 44100 // g, sr // g); sr = 44100
    x *= 0.891 * 32767 / max(np.abs(x).max(), 1e-9)
    inp = Signal(x.astype(np.int16), sample_rate=sr)
act = proc(inp)
if a.save_act:
    import numpy as np; np.save(a.save_act, act)
notes = pp(act)
t_inf = time.time() - t_inf0
out = {k: [] for k in ("BD", "SD", "HH", "TT", "CY")}
other = {}
for t, p in notes:
    lane = LANE.get(int(p))
    if lane:
        out[lane].append(round(float(t), 4))
    else:
        other[int(p)] = other.get(int(p), 0) + 1
for k in out:
    out[k].sort()
os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
with open(a.out, "w") as f:
    json.dump(out, f)
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
print(json.dumps({"model": a.model, "load_s": round(t_load, 2), "infer_s": round(t_inf, 2),
                  "total_s": round(time.time() - T0, 2), "peak_rss_mb": round(rss),
                  "counts": {k: len(v) for k, v in out.items()}, "dropped": other}),
      file=sys.stderr)
