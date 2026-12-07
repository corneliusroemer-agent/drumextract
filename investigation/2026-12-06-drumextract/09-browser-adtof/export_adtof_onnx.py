"""Export ADTOF Frame_RNN (as loaded by drumextract/transcribe.py) to ONNX and check parity.

    flock ~/work/drumextract/.heavy.lock .venv/bin/python investigation/.../09-browser-adtof/export_adtof_onnx.py
Writes data/09-browser-adtof/adtof_frame_rnn.onnx (fp32) and adtof_frame_rnn_fp16.onnx.
Input  "spec": (1, T, 84, 1) float32 log-filterbank frames; output "act": (1, T, 5) sigmoid.
Parity: torch activations are saved to ref.npz; onnxruntime runs in a child process (torch and ORT
in one process segfault here).
"""
import os, sys, time
from pathlib import Path
import numpy as np
import torch

ROOT = Path.home() / "work/drumextract"
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data/09-browser-adtof"
OUT.mkdir(parents=True, exist_ok=True)
torch.set_num_threads(4)
from drumextract import transcribe as tr  # noqa: E402

if sys.argv[1:] == ["ort"]:
    import onnxruntime as ort
    d = np.load(OUT / "ref.npz")
    for p in ("adtof_frame_rnn.onnx",):  # fp16 file segfaults in ORT CPU (fp16 GRU); 1.8 MB fp32 is small enough
        so = ort.SessionOptions(); so.intra_op_num_threads = 4
        s = ort.InferenceSession(str(OUT / p), so, providers=["CPUExecutionProvider"])
        t0 = time.time(); a = s.run(None, {"spec": d["x"]})[0][0]; to = time.time() - t0
        e = np.abs(a - d["ref"])
        print(f"{p}: T={len(a)} max|diff|={e.max():.3e} mean|diff|={e.mean():.3e} ort {to:.2f}s", flush=True)
    sys.exit()
model, proc = tr._load()
f32 = OUT / "adtof_frame_rnn.onnx"
x = torch.from_numpy(np.random.default_rng(0).random((1, 300, tr._load()[1].n_bins, 1), dtype=np.float32))
torch.onnx.export(model, (x,), str(f32), input_names=["spec"], output_names=["act"], opset_version=17,
                  dynamic_axes={"spec": {1: "T"}, "act": {1: "T"}}, dynamo=False)
import onnx  # noqa: E402
m = onnx.load(str(f32))
print("ops:", sorted({n.op_type for n in m.graph.node}))
print(f"fp32 {f32.stat().st_size / 1e6:.2f} MB", flush=True)

from onnxconverter_common import float16  # noqa: E402
m16 = float16.convert_float_to_float16(m, keep_io_types=True)
f16 = OUT / "adtof_frame_rnn_fp16.onnx"
onnx.save(m16, str(f16))
print(f"fp16 {f16.stat().st_size / 1e6:.2f} MB", flush=True)

import librosa  # noqa: E402
import subprocess  # noqa: E402
y, _ = librosa.load(str(ROOT / "data/eval/stems/htdemucs/mdb_80sRock/drums.wav"), sr=44100, mono=True)
y = y * (10 ** (-1 / 20) / np.abs(y).max())
spec = proc.apply_filterbank(tr.stft_mag(y)).T[:6000]  # one 60 s chunk max
xin = np.ascontiguousarray(spec)[None, :, :, None]
with torch.inference_mode():
    t0 = time.time(); ref = model(torch.from_numpy(xin))[0].numpy(); tt = time.time() - t0
np.savez(OUT / "ref.npz", x=xin, ref=ref)
print(f"torch {tt:.2f}s for T={len(ref)}", flush=True)
subprocess.run([sys.executable, __file__, "ort"], check=True)
