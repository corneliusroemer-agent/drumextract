#!/usr/bin/env python
"""dettato-drums (kobimusic/dettato-drums, Apache-2.0) -> lane JSON.

Usage: run_dettato.py <wav> <out.json> [--router kit|auto]
Re-execs itself in envs/dettato312 (Python 3.12, torch cpu, dettato 2.0.1).
Weights are read from the HF cache in data/02-transcription-models/hf.
Prints a JSON timing line on stderr.
"""
import json, os, sys, time, resource

ROOT = os.path.expanduser("~/work/drumextract/data/02-transcription-models")
ENV_PY = f"{ROOT}/envs/dettato312/bin/python"
T0 = time.time()
if os.path.realpath(sys.prefix) != os.path.realpath(f"{ROOT}/envs/dettato312"):
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("HF_HOME", f"{ROOT}/hf")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.execv(ENV_PY, [ENV_PY, "-I", os.path.abspath(__file__)] + sys.argv[1:])

import numpy as np, soundfile as sf, torch
torch.set_num_threads(4)
from dettato.drums import DrumTranscriber

import argparse
ap = argparse.ArgumentParser(); ap.add_argument("wav"); ap.add_argument("out")
ap.add_argument("--router", choices=["kit", "auto"], default="kit",
                help="kit: always use the drum-kit model (default); auto: dettato's own router, which "
                     "sends isolated Demucs drum stems to the orchestral model")
args = ap.parse_args()
wav, outp = args.wav, args.out
# GM key -> lane (27..87 output). Not mapped (dropped): 39 clap, 54 tambourine, 56 cowbell,
# 58+ latin/aux percussion except cymbals listed here.
LANE = {35: "BD", 36: "BD", 37: "SD", 38: "SD", 40: "SD",
        41: "TT", 43: "TT", 45: "TT", 47: "TT", 48: "TT", 50: "TT",
        42: "HH", 44: "HH", 46: "HH",
        49: "CY", 51: "CY", 52: "CY", 53: "CY", 55: "CY", 57: "CY", 59: "CY"}

t0 = time.time()
dt = DrumTranscriber.from_pretrained("cpu")
t_load = time.time() - t0
t1 = time.time()
x, sr = sf.read(wav, dtype="float32", always_2d=True)
if args.router == "kit":
    # Same steps as DrumTranscriber.transcribe/probabilities/decode, drum-kit branch only
    # (skips the three orchestral experts, which only feed the router and the orchestral branch).
    from dettato.drums.features import SR, features
    from dettato.drums.infer import FPS, peaks
    from dettato.drums.model import KEYS
    m = x.mean(1)
    if sr != SR:
        import soxr
        m = soxr.resample(m, sr, SR, quality="HQ").astype(np.float32)
    f = features(m).astype(np.float32)
    T = f.shape[0] // 2 * 2
    with torch.no_grad():
        zk, vk = dt.kit(torch.from_numpy(np.ascontiguousarray(f[:T]))[None][..., :160])
    fr, ln = peaks(torch.sigmoid(zk[0].float()).numpy(), dt.th_kit)
    hits = [{"onset": round(float(t / FPS), 4), "pitch": int(KEYS[l])} for t, l in zip(fr, ln)]
    dt.last_info = {"router": None, "model": "drum-kit (forced)"}
else:
    hits = dt.transcribe(x.mean(1), sr)
t_inf = time.time() - t1
out = {k: [] for k in ("BD", "SD", "HH", "TT", "CY")}
other = {}
for h in hits:
    lane = LANE.get(h["pitch"])
    if lane:
        out[lane].append(h["onset"])
    else:
        other[h["pitch"]] = other.get(h["pitch"], 0) + 1
os.makedirs(os.path.dirname(os.path.abspath(outp)), exist_ok=True)
json.dump({k: sorted(v) for k, v in out.items()}, open(outp, "w"))
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
print(json.dumps({"model": "dettato-drums", "info": dt.last_info, "load_s": round(t_load, 2),
                  "infer_s": round(t_inf, 2), "total_s": round(time.time() - T0, 2),
                  "peak_rss_mb": round(rss), "counts": {k: len(v) for k, v in out.items()},
                  "dropped": other}), file=sys.stderr)
