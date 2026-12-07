"""Dump the Python transcriber's intermediates for one stem as raw float32 files, for test_frontend_node.mjs.

    .venv/bin/python dump_py_intermediates.py WAV OUTDIR
Writes y.f32 (normalised mono), mag.f32 (frames x 1024), spec.f32 (frames x 84), act.f32 (frames x 5),
fb.f32 (84 x 1024 dense), hits.json, meta.json; plus scipy filter outputs on act for the peak picker.
"""
import json, sys
from pathlib import Path
import numpy as np
from scipy.ndimage import uniform_filter1d

sys.path.insert(0, str(Path.home() / "work/drumextract"))
from drumextract import transcribe as tr  # noqa: E402
import librosa  # noqa: E402

wav, out = sys.argv[1], Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
y, _ = librosa.load(wav, sr=tr.SR, mono=True)
y = y * (10 ** (-1 / 20) / float(np.abs(y).max()))
mag = tr.stft_mag(y)
model, proc = tr._load()
spec = proc.apply_filterbank(mag).T
act = tr.activations(mag)
hits = tr.transcribe(wav)
for name, a in (("y", y), ("mag", mag.T), ("spec", spec), ("act", act), ("fb", proc.filterbank),
                ("avg", np.stack([uniform_filter1d(act[:, c], 12, mode="constant", origin=4) for c in range(5)], 1))):
    np.ascontiguousarray(a, dtype=np.float32).tofile(out / f"{name}.f32")
(out / "hits.json").write_text(json.dumps([h.to_json() for h in hits]))
(out / "meta.json").write_text(json.dumps({"frames": int(mag.shape[1]), "n": len(y), "wav": wav}))
print(len(hits), "hits", mag.shape)
