#!/usr/bin/env python
"""ADT_STR (Pierfrancesco/adt-str @ 07afc8c, variant setting-tau-0.8, CC BY-SA 4.0) -> lane JSON.

Usage: run_adtstr.py <wav> <out.json> [--variant setting-tau-0.8]
Re-execs itself in envs/adtstr312 (Python 3.12, torch 2.8.0 cpu). Code is the HF bundle in the
local HF cache (data/02-transcription-models/hf). Audio is read with soundfile (avoids torchcodec).
Model outputs the repo's 26-class "GM custom" keys; mapping to lanes below.
Prints a JSON timing line on stderr.
"""
import json, os, sys, time, resource

ROOT = os.path.expanduser("~/work/drumextract/data/02-transcription-models")
ENV = f"{ROOT}/envs/adtstr312"
SNAP = f"{ROOT}/hf/hub/models--Pierfrancesco--adt-str/snapshots/07afc8ccf7a9ae3efd2532df7868e5abcf317cff"
T0 = time.time()
if os.path.realpath(sys.prefix) != os.path.realpath(ENV):
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("HF_HOME", f"{ROOT}/hf")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.execv(f"{ENV}/bin/python", [f"{ENV}/bin/python", "-I", os.path.abspath(__file__)] + sys.argv[1:])

import argparse
ap = argparse.ArgumentParser(); ap.add_argument("wav"); ap.add_argument("out")
ap.add_argument("--variant", default="setting-tau-0.8"); a = ap.parse_args()
sys.path.insert(0, SNAP)
import warnings; warnings.filterwarnings("ignore")
import numpy as np, soundfile as sf, torch
torch.set_num_threads(4)
from adt_transcriber import ADTTranscriber

# "GM custom" key -> lane (utils/mapping_utils.py). Dropped: 39 clap, 50 tambourine, 52 cowbell, 53-60 aux.
LANE = {35: "BD", 36: "BD", 37: "SD", 38: "SD", 40: "SD", 41: "TT", 45: "TT", 47: "TT",
        42: "HH", 43: "HH", 44: "HH", 46: "CY", 48: "CY", 49: "CY", 51: "CY"}
t0 = time.time()
tr = ADTTranscriber.from_pretrained(SNAP, variant=a.variant, device="cpu")
t_load = time.time() - t0
t1 = time.time()
x, sr = sf.read(a.wav, dtype="float32", always_2d=True)
wav = tr._prepare_waveform(torch.from_numpy(x.T.copy()), sr)
notes = tr._transcribe_waveform(wav).cpu().numpy()
t_inf = time.time() - t1
out = {k: [] for k in ("BD", "SD", "HH", "TT", "CY")}
other = {}
for onset, _off, pitch, _vel in notes:
    lane = LANE.get(int(pitch))
    if lane:
        out[lane].append(round(float(onset), 4))
    else:
        other[int(pitch)] = other.get(int(pitch), 0) + 1
os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
json.dump({k: sorted(set(v)) for k, v in out.items()}, open(a.out, "w"))
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
print(json.dumps({"model": f"adt_str/{a.variant}", "load_s": round(t_load, 2), "infer_s": round(t_inf, 2),
                  "total_s": round(time.time() - T0, 2), "peak_rss_mb": round(rss),
                  "counts": {k: len(set(v)) for k, v in out.items()}, "dropped": other}), file=sys.stderr)
