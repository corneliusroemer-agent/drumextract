"""Parity of the ONNX core (+ torch STFT/iSTFT outside) vs the PyTorch HTDemucs forward on one 7.8 s segment.

Usage: python parity_onnx.py CLIP.f32 MODEL.onnx [MODEL2.onnx ...]
CLIP.f32: interleaved stereo float32 44.1 kHz (ffmpeg -f f32le). Uses the first 343980 samples,
normalised like demucs/separate.py (ref = mono mix of the clip).
"""
import sys
import time

import numpy as np
import onnxruntime as ort
import torch

from export_onnx import load, SEG


def sdr(ref, est):
    ref, est = np.asarray(ref, np.float64), np.asarray(est, np.float64)
    return 10 * np.log10(np.sum(ref ** 2) / max(np.sum((ref - est) ** 2), 1e-30))


def main():
    torch.backends.mha.set_fastpath_enabled(False)
    clip = np.fromfile(sys.argv[1], np.float32).reshape(-1, 2).T.copy()
    wav = torch.from_numpy(clip)
    ref = wav.mean(0)
    wav = (wav - ref.mean()) / ref.std()
    mix = wav[None, :, :SEG].contiguous()
    m = load()
    with torch.no_grad():
        t0 = time.time()
        out = m(mix)  # (1, 4, 2, SEG)
        t_torch = time.time() - t0
        spec = m._magnitude(m._spec(mix)).numpy()
    ref2 = torch.stack([out[:, 0], out[:, 1:].sum(1)], 1).numpy()
    for path in sys.argv[2:]:
        so = ort.SessionOptions()
        so.intra_op_num_threads = 4
        sess = ort.InferenceSession(path, so, providers=["CPUExecutionProvider"])
        sess.run(None, {"mix": mix.numpy(), "spec": spec})  # warm-up
        t0 = time.time()
        spec_out, wave_out = sess.run(None, {"mix": mix.numpy(), "spec": spec})
        t_ort = time.time() - t0
        so_t = torch.from_numpy(spec_out)  # (1, 2, 4, F, T)
        z = m._mask(None, so_t)
        x = m._ispec(z, SEG).numpy() + wave_out
        d = np.abs(x - ref2)
        print(f"{path.split('/')[-1]}: max|diff| drums {d[:, 0].max():.3e} rest {d[:, 1].max():.3e}  "
              f"SDR drums {sdr(ref2[:, 0], x[:, 0]):.1f} dB  rest {sdr(ref2[:, 1], x[:, 1]):.1f} dB  "
              f"(ref drums peak {np.abs(ref2[:, 0]).max():.2f}; torch {t_torch:.2f}s, ort {t_ort:.2f}s)")


if __name__ == "__main__":
    main()
