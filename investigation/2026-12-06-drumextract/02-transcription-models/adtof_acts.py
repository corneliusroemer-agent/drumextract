"""Compute ADTOF-pytorch frame activations (T, 5) at 100 fps and cache them as .npy.

Usage: adtof_acts.py --out DIR [--gain raw|peak|rms] NAME=WAV [NAME=WAV ...]
Classes (columns): BD, SD, TT, HH, CY (ADTOF LABELS_5 = GM 35, 38, 47, 42, 49).
"""
import argparse, os, sys, time, resource
os.environ.setdefault("OMP_NUM_THREADS", "4")
sys.path.insert(0, os.path.expanduser("~/work/drumextract/data/ADTOF-pytorch/src"))
import numpy as np, torch, librosa
torch.set_num_threads(4)
from adtof_pytorch import create_frame_rnn_model, calculate_n_bins, load_pytorch_weights, get_default_weights_path
from adtof_pytorch.audio import create_adtof_processor

_model = None
_proc = create_adtof_processor()


def model():
    global _model
    if _model is None:
        m = create_frame_rnn_model(calculate_n_bins()); m.eval()
        _model = load_pytorch_weights(m, get_default_weights_path(), strict=True)
    return _model


def apply_gain(y, mode):
    if mode == "raw":
        return y
    if mode == "peak":   # peak to -1 dBFS
        return y * (0.891 / (np.abs(y).max() + 1e-9))
    if mode == "rms":    # RMS to -20 dBFS
        return y * (0.1 / (np.sqrt(np.mean(y ** 2)) + 1e-9))
    raise ValueError(mode)


def activations_from_array(y):
    spec = _proc.apply_filterbank(_proc.compute_stft(y.astype(np.float32))).T[:, :, None]
    with torch.inference_mode():
        return model()(torch.from_numpy(np.ascontiguousarray(spec))[None]).numpy()[0]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--gain", default="raw")
    ap.add_argument("items", nargs="+")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    model()
    for it in a.items:
        name, wav = it.split("=", 1)
        y, _ = librosa.load(wav, sr=44100, mono=True)
        y = apply_gain(y, a.gain)
        t0 = time.time(); act = activations_from_array(y); dt = time.time() - t0
        np.save(os.path.join(a.out, name + ".npy"), act.astype(np.float32))
        print(f"{name}: dur={len(act)/100:.1f}s infer={dt:.2f}s RTF={dt/(len(act)/100):.3f} max={act.max(0).round(2)}", flush=True)
    print(f"peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024:.0f} MB")
