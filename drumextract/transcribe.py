"""Drop-in drum transcription for DrumExtract: ADTOF Frame_RNN (PyTorch port) -> list[Hit].

    from transcribe import transcribe
    hits = transcribe("drums.wav")          # [Hit(time, lane, velocity), ...] sorted by time

Lanes: BD SD HH TT CY (v0.2 had BD SD HH; TT/CY are new). Velocity 1..127 from the hit's
level in the stem (see _velocities). Weights: ADTOF-pytorch bundled .pth (3.6 MB), loaded once.
Licence: ADTOF weights are CC BY-NC-SA 4.0 (non-commercial); the port has no licence file.
"""
from __future__ import annotations

import os
import sys

from pathlib import Path

import numpy as np

from . import Hit

ADTOF_SRC = Path(os.environ.get("ADTOF_SRC", Path(__file__).resolve().parent.parent / "data/ADTOF-pytorch/src"))
WEIGHTS = Path(os.environ.get("ADTOF_WEIGHTS", ADTOF_SRC / "adtof_pytorch/data/adtof_frame_rnn_pytorch_weights.pth"))
THREADS = int(os.environ.get("DRUMEXTRACT_THREADS", "4"))

SR, FPS = 44100, 100
COLS = ("BD", "SD", "TT", "HH", "CY")                 # model output order (GM 35, 38, 47, 42, 49)
THRESHOLDS = {"BD": 0.22, "SD": 0.10, "TT": 0.40, "HH": 0.22, "CY": 0.30}  # SD, TT tuned for Demucs stems (eval/tune_thresholds.py); others ADTOF defaults
CHUNK_S, OVERLAP_S = 60.0, 5.0                        # bounded memory for long tracks




_model = _proc = None


def _load():
    global _model, _proc
    if _model is None:
        import torch
        torch.set_num_threads(THREADS)
        sys.path.insert(0, str(ADTOF_SRC))
        from adtof_pytorch import create_frame_rnn_model, calculate_n_bins
        from adtof_pytorch.audio import create_adtof_processor
        m = create_frame_rnn_model(calculate_n_bins())
        ckpt = torch.load(WEIGHTS, map_location="cpu", weights_only=True)
        m.load_state_dict(ckpt.get("model_weights", ckpt), strict=True)
        _model, _proc = m.eval(), create_adtof_processor()
    return _model, _proc


def stft_mag(y: np.ndarray) -> np.ndarray:
    return _load()[1].compute_stft(y.astype(np.float32))  # (1024, frames) at 100 fps


def activations(mag: np.ndarray) -> np.ndarray:
    """STFT magnitude of mono 44.1 kHz audio at natural level (do NOT normalise) -> (frames, 5) in [0, 1]."""
    import torch
    model, proc = _load()
    spec = proc.apply_filterbank(mag).T  # (T, 168), log-magnitude
    T, hop, ov = len(spec), int(CHUNK_S * FPS), int(OVERLAP_S * FPS)
    out = np.zeros((T, len(COLS)), np.float32)
    start = 0
    with torch.inference_mode():
        while start < T:  # chunks of CHUNK_S with OVERLAP_S context each side, centre kept
            a, b = max(0, start - ov), min(T, start + hop + ov)
            x = torch.from_numpy(np.ascontiguousarray(spec[a:b]))[None, :, :, None]
            act = model(x)[0].numpy()
            out[start:min(T, start + hop)] = act[start - a:start - a + min(hop, T - start)]
            start += hop
    return out


def _peaks(act: np.ndarray, thr: float) -> np.ndarray:
    """madmom peak_picking as used by ADTOF: pre_avg .1, post_avg .01, pre_max .02, post_max .01, combine .02 s."""
    from scipy.ndimage import maximum_filter1d, uniform_filter1d
    avg = uniform_filter1d(act, 12, mode="constant", origin=4)
    det = act * (act >= avg + thr)
    det = det * (det == maximum_filter1d(det, 4, mode="constant", origin=0))
    keep: list[int] = []
    for i in np.nonzero(det)[0]:
        if not keep or i - keep[-1] > 2:
            keep.append(int(i))
    return np.asarray(keep, int)


BANDS = {"BD": (30, 150), "SD": (150, 4000), "TT": (60, 400), "HH": (6000, 16000), "CY": (4000, 16000)}


def _velocities(mag: np.ndarray, frames: np.ndarray, lane: str) -> np.ndarray:
    """Lane-band magnitude at the onset (max over 4 frames = 40 ms), in dB relative to the lane's
    95th percentile in this track -> MIDI 112, 2.5 steps per dB, clipped to 30..127.
    (Activation peaks are a poor loudness proxy: Spearman rho 0.06-0.63 vs band level, see report.)"""
    if len(frames) == 0:
        return np.zeros(0, int)
    f = np.fft.rfftfreq(2048, 1 / SR)[: mag.shape[0]]
    lo, hi = BANDS[lane]
    band = mag[(f >= lo) & (f < hi)].sum(0)
    lvl = np.array([band[k:k + 4].max() for k in frames]) + 1e-9
    db = 20 * np.log10(lvl / np.percentile(lvl, 95))
    return np.clip(np.round(112 + 2.5 * db), 30, 127).astype(int)


def transcribe(drums_wav: str | Path, thresholds: dict[str, float] | None = None) -> list[Hit]:
    import librosa
    y, _ = librosa.load(str(drums_wav), sr=SR, mono=True)
    peak = float(np.abs(y).max()) if len(y) else 0.0
    if peak > 1e-6:  # the model is level-sensitive: quiet stems give near-zero activations (topic 02)
        y = y * (10 ** (-1 / 20) / peak)
    mag = stft_mag(y)
    act = activations(mag)
    thr = {**THRESHOLDS, **(thresholds or {})}
    hits: list[Hit] = []
    for c, lane in enumerate(COLS):
        frames = _peaks(act[:, c], thr[lane])
        for k, v in zip(frames, _velocities(mag, frames, lane)):
            hits.append(Hit(round(k / FPS, 3), lane, int(v)))
    return sorted(hits, key=lambda h: (h.time, h.lane))


if __name__ == "__main__":
    import json, time
    t0 = time.time()
    hs = transcribe(sys.argv[1])
    print(f"{len(hs)} hits in {time.time() - t0:.1f}s")
    if len(sys.argv) > 2:  # write lane dict for the eval harness
        d = {l: [h.time for h in hs if h.lane == l] for l in ("BD", "SD", "HH", "TT", "CY")}
        Path(sys.argv[2]).write_text(json.dumps(d))
