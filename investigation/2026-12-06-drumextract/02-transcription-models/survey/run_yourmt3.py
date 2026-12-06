#!/usr/bin/env python
"""YourMT3+ (YPTF.MoE+Multi noPS, HF Space mimbres/YourMT3-cpu @ bd69fba) -> drum lane JSON.

Usage: run_yourmt3.py <wav> <out.json>
Re-execs itself in envs/ymt311 (Python 3.11, torch 2.5.1 cpu, lightning, transformers 4.45.1).
Code: data/02-transcription-models/src/yourmt3-cpu (git clone of the Space, LFS skipped,
last.ckpt symlinked to dl/yourmt3/last.ckpt). Multi-instrument model; only is_drum notes are kept.
Prints a JSON timing line on stderr.
"""
import json, os, sys, time, resource

ROOT = os.path.expanduser("~/work/drumextract/data/02-transcription-models")
ENV = f"{ROOT}/envs/ymt311"
SRC = f"{ROOT}/src/yourmt3-cpu"
T0 = time.time()
if os.path.realpath(sys.prefix) != os.path.realpath(ENV):
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("HF_HOME", f"{ROOT}/hf")
    os.environ.setdefault("WANDB_MODE", "disabled")
    os.execv(f"{ENV}/bin/python", [f"{ENV}/bin/python", "-I", os.path.abspath(__file__)] + sys.argv[1:])

wav, outp = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
os.chdir(SRC)  # the Space resolves checkpoints relative to cwd (amt/logs)
sys.path.insert(0, f"{SRC}/amt/src")
sys.path.insert(0, SRC)
import warnings; warnings.filterwarnings("ignore")
import torch, torchaudio
torch.set_num_threads(4)
from model_helper import load_model_checkpoint
from utils.audio import slice_padded_array
from utils.event2note import merge_zipped_note_events_and_ties_to_notes
from utils.note2event import mix_notes

args = ["mc13_256_g4_all_v7_mt3f_sqr_rms_moe_wf4_n8k2_silu_rope_rp_b36_nops@last.ckpt",
        "-p", "2024", "-tk", "mc13_full_plus_256", "-dec", "multi-t5", "-nl", "26",
        "-enc", "perceiver-tf", "-sqr", "1", "-ff", "moe", "-wf", "4", "-nmoe", "8",
        "-kmoe", "2", "-act", "silu", "-epe", "rope", "-rp", "1", "-ac", "spec",
        "-hop", "300", "-atc", "1", "-pr", "32"]
t0 = time.time()
model = load_model_checkpoint(args=args)
t_load = time.time() - t0

t1 = time.time()
audio, sr = torchaudio.load(wav)
audio = torch.mean(audio, dim=0).unsqueeze(0)
audio = torchaudio.functional.resample(audio, sr, model.audio_cfg["sample_rate"])
segs = slice_padded_array(audio, model.audio_cfg["input_frames"], model.audio_cfg["input_frames"])
segs = torch.from_numpy(segs.astype("float32")).unsqueeze(1)
with torch.no_grad():
    pred_token_arr, _ = model.inference_file(bsz=8, audio_segments=segs)
n_ch = model.task_manager.num_decoding_channels
starts = [model.audio_cfg["input_frames"] * i / model.audio_cfg["sample_rate"] for i in range(segs.shape[0])]
notes_all = []
for ch in range(n_ch):
    arr = [a[:, ch, :] for a in pred_token_arr]
    zipped, _, _ = model.task_manager.detokenize_list_batches(arr, starts, return_events=True)
    notes, _ = merge_zipped_note_events_and_ties_to_notes(zipped)
    notes_all.append(notes)
notes = mix_notes(notes_all)
t_inf = time.time() - t1

LANE = {35: "BD", 36: "BD", 37: "SD", 38: "SD", 40: "SD",
        41: "TT", 43: "TT", 45: "TT", 47: "TT", 48: "TT", 50: "TT",
        42: "HH", 44: "HH", 46: "HH", 22: "HH", 26: "HH",
        49: "CY", 51: "CY", 52: "CY", 53: "CY", 55: "CY", 57: "CY", 59: "CY"}
out = {k: [] for k in ("BD", "SD", "HH", "TT", "CY")}
other = {}
n_nondrum = 0
for n in notes:
    if not n.is_drum:
        n_nondrum += 1
        continue
    lane = LANE.get(n.pitch)
    if lane:
        out[lane].append(round(float(n.onset), 4))
    else:
        other[n.pitch] = other.get(n.pitch, 0) + 1
os.makedirs(os.path.dirname(outp), exist_ok=True)
json.dump({k: sorted(v) for k, v in out.items()}, open(outp, "w"))
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
print(json.dumps({"model": "yourmt3-moe-noPS", "load_s": round(t_load, 2), "infer_s": round(t_inf, 2),
                  "total_s": round(time.time() - T0, 2), "peak_rss_mb": round(rss),
                  "counts": {k: len(v) for k, v in out.items()}, "dropped_drum_pitches": other,
                  "non_drum_notes": n_nondrum}), file=sys.stderr)
