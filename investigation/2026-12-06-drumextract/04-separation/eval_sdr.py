"""Drum-stem SDR of separation presets against ground truth.

    eval_sdr.py musdb7 <config> [<config> ...]          # 50 MUSDB18 test 7 s excerpts
    eval_sdr.py mdb <config> ... [--save-stems]          # 23 MDBDrums mixes from data/eval/manifest.json
    eval_sdr.py musdb7cat <config> ...                   # 50 excerpts concatenated in 5 x ~68 s files

SDR = 10 log10(sum ref^2 / sum (ref - est)^2) over the whole excerpt, both channels
(the "global"/MDX-challenge SDR, not museval's median-of-1s-frames).
Heavy lock taken per track; results appended to results/sdr_<set>.jsonl.
"""
import fcntl
import json
import random
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sepcore import Preset, get_separator, separate_sources, write_pair  # noqa: E402

ROOT = Path.home() / "work/drumextract"
RES = Path(__file__).resolve().parent / "results"

CONFIGS = {
    "htdemucs_s0": Preset(shifts=0),
    "htdemucs_s1": Preset(shifts=1),
    "htdemucs_s2": Preset(shifts=2),
    "htdemucs_s0_ov01": Preset(shifts=0, overlap=0.1),
    "htdemucs_s1_ov01": Preset(shifts=1, overlap=0.1),
    "htdemucs_s1_ov05": Preset(shifts=1, overlap=0.5),
    "htdemucs_s1_seg4": Preset(shifts=1, segment=4),
    "ftdrums_s0": Preset(model="htdemucs_ft", drums_submodel_only=True, shifts=0),
    "ftdrums_s1": Preset(model="htdemucs_ft", drums_submodel_only=True, shifts=1),
    "ftdrums_s2": Preset(model="htdemucs_ft", drums_submodel_only=True, shifts=2),
    "ftbag_s1": Preset(model="htdemucs_ft", shifts=1),
    "mdx_extra_s1": Preset(model="mdx_extra", shifts=1),
    "hdemucs_mmi_s1": Preset(model="hdemucs_mmi", shifts=1),
}


def sdr(ref: np.ndarray, est: np.ndarray) -> float:
    return float(10 * np.log10((np.sum(ref ** 2) + 1e-9) / (np.sum((ref - est) ** 2) + 1e-9)))


def read(p) -> np.ndarray:
    x, sr = sf.read(p, dtype="float32", always_2d=True)
    assert sr == 44100, (p, sr)
    return x.T  # (2, n)


def items(dataset: str):
    if dataset == "musdb7":
        for t in json.loads((ROOT / "data/separation/musdb7/index.json").read_text()):
            d = Path(t["dir"])
            mix = read(d / "mix.wav")
            acc = sum(read(d / f"{s}.wav") for s in ("bass", "other", "vocals"))
            yield t["id"], mix, read(d / "drums.wav"), acc
    elif dataset == "musdb7cat":
        idx = json.loads((ROOT / "data/separation/musdb7/index.json").read_text())
        for g in range(5):
            grp = idx[g * 10:(g + 1) * 10]
            parts = [[read(Path(t["dir"]) / f"{s}.wav") for s in ("mix", "drums")]
                     + [sum(read(Path(t["dir"]) / f"{s}.wav") for s in ("bass", "other", "vocals"))]
                     for t in grp]
            yield (f"cat{g}", *(np.concatenate([p[i] for p in parts], axis=1) for i in range(3)))
    elif dataset == "mdb":
        for m in json.loads((ROOT / "data/eval/manifest.json").read_text()):
            if not m.get("drums"):
                continue
            mix, dr = read(m["mix"]), read(m["drums"])
            if mix.shape[0] == 1:
                mix = np.repeat(mix, 2, 0)
            if dr.shape[0] == 1:
                dr = np.repeat(dr, 2, 0)
            n = min(mix.shape[1], dr.shape[1])
            yield m["id"], mix[:, :n], dr[:, :n], None
    else:
        raise SystemExit(f"unknown dataset {dataset}")


def main():
    dataset = sys.argv[1]
    save = "--save-stems" in sys.argv
    cfgs = [a for a in sys.argv[2:] if not a.startswith("--")]
    RES.mkdir(exist_ok=True)
    lock = open(ROOT / ".heavy.lock", "w")
    data = list(items(dataset))
    for name in cfgs:
        p = CONFIGS[name]
        get_separator(p.model, p.drums_submodel_only)
        rows = []
        for tid, mix, dr, acc in data:
            random.seed(1234)
            fcntl.flock(lock, fcntl.LOCK_EX)
            t0 = time.perf_counter()
            out, sources = separate_sources(torch.from_numpy(mix), p)
            dt = time.perf_counter() - t0
            fcntl.flock(lock, fcntl.LOCK_UN)
            out = out.numpy()
            k = sources.index("drums")
            est_d = out[k]
            est_add = out[[i for i in range(len(sources)) if i != k]].sum(0)
            est_minus = mix - est_d
            row = {"config": name, "id": tid, "dur": mix.shape[1] / 44100, "time_s": round(dt, 2),
                   "sdr_drums": sdr(dr, est_d),
                   "drums_ref_rel_db": float(10 * np.log10(np.sum(dr ** 2) / np.sum(mix ** 2)))}
            ref_acc = acc if acc is not None else mix - dr
            row["sdr_nodrums_minus"] = sdr(ref_acc, est_minus)
            row["sdr_nodrums_add"] = sdr(ref_acc, est_add)
            rows.append(row)
            if save:
                write_pair(torch.from_numpy(est_d), torch.from_numpy(est_minus),
                           ROOT / "data/eval/stems" / name / tid)
            print(json.dumps(row), flush=True)
        with open(RES / f"sdr_{dataset}.jsonl", "a") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        s = np.array([r["sdr_drums"] for r in rows])
        print(f"== {dataset} {name}: drums SDR median {np.median(s):.2f} mean {s.mean():.2f} "
              f"| no_drums minus {np.median([r['sdr_nodrums_minus'] for r in rows]):.2f} "
              f"add {np.median([r['sdr_nodrums_add'] for r in rows]):.2f} "
              f"| time {sum(r['time_s'] for r in rows):.1f}s for {sum(r['dur'] for r in rows):.1f}s audio",
              flush=True)


if __name__ == "__main__":
    main()
