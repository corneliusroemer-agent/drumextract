#!/usr/bin/env python
"""Omnizart drum transcription (omnizart 0.6.3, drum_keras checkpoint-20211001) -> lane JSON.

Usage: run_omnizart.py <wav> <out.json>
Re-execs itself in envs/omz311 (Python 3.11, TF 2.22 + tf-keras, madmom git).
Same steps as DrumTranscription.transcribe(); onsets are snapped to a 32-per-bar
mini-beat grid derived from madmom downbeat tracking. Only BD/SD/HH are output.
Prints a JSON timing line on stderr.
"""
import json, os, sys, time, resource

ROOT = os.path.expanduser("~/work/drumextract/data/02-transcription-models")
ENV = f"{ROOT}/envs/omz311"
T0 = time.time()
if os.path.realpath(sys.prefix) != os.path.realpath(ENV):
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
    os.environ.setdefault("TF_NUM_INTRAOP_THREADS", "4")
    os.execv(f"{ENV}/bin/python", [f"{ENV}/bin/python", "-I", os.path.abspath(__file__)] + sys.argv[1:])

import warnings; warnings.filterwarnings("ignore")
from omnizart.drum import app as dapp
from omnizart.drum.prediction import predict
from omnizart.drum.inference import inference
from omnizart.feature.wrapper_func import extract_patch_cqt

wav, outp = os.path.abspath(sys.argv[1]), sys.argv[2]
tr = dapp.DrumTranscription()
t0 = time.time()
model, ms = tr._load_model(None, custom_objects=tr.custom_objects)
t_load = time.time() - t0
t1 = time.time()
feat, mbeats = extract_patch_cqt(wav)
t_feat = time.time() - t1
pred = predict(feat, model, ms.feature.mini_beat_per_segment)
midi = inference(pred, mbeats, bass_drum_th=ms.inference.bass_drum_th,
                 snare_th=ms.inference.snare_th, hihat_th=ms.inference.hihat_th)
t_inf = time.time() - t1
LANE = {35: "BD", 38: "SD", 42: "HH"}
out = {k: [] for k in ("BD", "SD", "HH", "TT", "CY")}
for n in midi.instruments[0].notes:
    out[LANE[n.pitch]].append(round(float(n.start), 4))
os.makedirs(os.path.dirname(os.path.abspath(outp)), exist_ok=True)
json.dump({k: sorted(v) for k, v in out.items()}, open(outp, "w"))
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
print(json.dumps({"model": "omnizart-drum", "load_s": round(t_load, 2), "feat_s": round(t_feat, 2),
                  "infer_s": round(t_inf, 2), "total_s": round(time.time() - T0, 2),
                  "peak_rss_mb": round(rss), "n_minibeats": int(len(mbeats)),
                  "counts": {k: len(v) for k, v in out.items()}}), file=sys.stderr)
