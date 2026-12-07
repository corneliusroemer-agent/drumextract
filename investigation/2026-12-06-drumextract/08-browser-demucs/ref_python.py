"""Python Demucs reference = `demucs -n htdemucs --two-stems drums --shifts 0 --overlap 0.25`, float output.
Same code path as demucs/separate.py (track normalisation, apply_model, no_drums = sum of other sources),
minus the 16-bit WAV writer.

Usage: python ref_python.py CLIP.f32 OUT_PREFIX   -> OUT_PREFIX_{drums,no_drums}.f32 (interleaved stereo)
"""
import sys
import time

import numpy as np
import torch
from demucs.apply import apply_model
from demucs.pretrained import get_model


def main():
    clip = np.fromfile(sys.argv[1], np.float32).reshape(-1, 2).T.copy()
    wav = torch.from_numpy(clip)
    model = get_model("htdemucs")
    model.eval()
    ref = wav.mean(0)
    wav -= ref.mean()
    wav /= ref.std()
    t0 = time.time()
    sources = apply_model(model, wav[None], device="cpu", shifts=0, split=True, overlap=0.25, progress=False)[0]
    dt = time.time() - t0
    sources *= ref.std()
    sources += ref.mean()
    drums = sources[model.sources.index("drums")]
    other = torch.zeros_like(drums)
    for i, s in enumerate(model.sources):
        if s != "drums":
            other += sources[i]
    for name, x in (("drums", drums), ("no_drums", other)):
        x.numpy().T.astype(np.float32).tofile(f"{sys.argv[2]}_{name}.f32")
    print(f"{sys.argv[1]}: {clip.shape[1] / 44100:.1f} s audio, apply_model {dt:.1f} s")


if __name__ == "__main__":
    main()
