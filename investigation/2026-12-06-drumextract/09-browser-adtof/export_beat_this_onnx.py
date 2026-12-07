"""Export beat_this (small0, final0) to ONNX with a dynamic time axis and check parity vs PyTorch.

    flock ~/work/drumextract/.heavy.lock .venv/bin/python export_beat_this_onnx.py
Input "spect": (1, T, 128) log-mel (beat_this LogMelSpect, 50 fps); outputs "beat", "downbeat": (1, T) logits.
Rotary-embedding caching is switched off so the traced graph has no cache branch.
Parity: torch outputs saved to bt_ref.npz; onnxruntime runs in a child process (torch+ORT in one process segfaults here).
"""
import sys, time
from pathlib import Path
import numpy as np

ROOT = Path.home() / "work/drumextract"
OUT = ROOT / "data/09-browser-adtof"
NAMES = ("small0", "final0")
LENS = (1500, 700)

if sys.argv[1:] == ["ort"]:
    import onnxruntime as ort
    d = np.load(OUT / "bt_ref.npz")
    for name in NAMES:
        so = ort.SessionOptions(); so.intra_op_num_threads = 4
        s = ort.InferenceSession(str(OUT / f"beat_this_{name}.onnx"), so, providers=["CPUExecutionProvider"])
        for T in LENS:
            x = d["x"][:, :T]
            t0 = time.time(); b, db = s.run(None, {"spect": x}); dt = time.time() - t0
            rb, rd = d[f"{name}_{T}_beat"], d[f"{name}_{T}_downbeat"]
            same_peaks = all(np.array_equal(np.nonzero(u > 0)[0], np.nonzero(v > 0)[0]) for u, v in ((b, rb), (db, rd)))
            print(f"{name} T={T}: max|diff| beat {np.abs(b - rb).max():.2e} downbeat {np.abs(db - rd).max():.2e}, "
                  f"same sign pattern {same_peaks}, ort {dt:.2f}s", flush=True)
    sys.exit()

import torch  # noqa: E402
from beat_this.inference import load_model  # noqa: E402
from beat_this.preprocessing import LogMelSpect, load_audio  # noqa: E402
from rotary_embedding_torch import RotaryEmbedding  # noqa: E402
import soxr  # noqa: E402

torch.set_num_threads(4)
sig, sr = load_audio(str(ROOT / "data/demo/Delay_Rock_Kevin_MacLeod_CC-BY-3.0.mp3"))
sig = soxr.resample(sig.mean(1) if sig.ndim == 2 else sig, sr, 22050)
spect = LogMelSpect()(torch.tensor(sig, dtype=torch.float32))[None, :1500]
ref = {"x": spect.numpy()}


class Wrap(torch.nn.Module):
    def __init__(self, m):
        super().__init__(); self.m = m

    def forward(self, x):
        o = self.m(x)
        return o["beat"], o["downbeat"]


for name in NAMES:
    m = load_model(name, "cpu")
    for mod in m.modules():
        if isinstance(mod, RotaryEmbedding):
            mod.cache_if_possible = False
    w = Wrap(m).eval()
    path = OUT / f"beat_this_{name}.onnx"
    with torch.inference_mode():
        for T in LENS:
            b, db = w(spect[:, :T]); ref[f"{name}_{T}_beat"] = b.numpy(); ref[f"{name}_{T}_downbeat"] = db.numpy()
    t0 = time.time()
    torch.onnx.export(w, (spect,), str(path), input_names=["spect"], output_names=["beat", "downbeat"], opset_version=17,
                      dynamic_axes={"spect": {1: "T"}, "beat": {1: "T"}, "downbeat": {1: "T"}}, dynamo=False)
    with torch.inference_mode():
        t1 = time.time(); w(spect); tt = time.time() - t1
    import onnx
    ops = sorted({n.op_type for n in onnx.load(str(path)).graph.node})
    print(f"{name}: {path.stat().st_size / 1e6:.1f} MB, export {time.time() - t0:.0f}s, torch T=1500 {tt:.2f}s, ops {ops}", flush=True)
np.savez(OUT / "bt_ref.npz", **ref)
import subprocess  # noqa: E402
subprocess.run([sys.executable, __file__, "ort"], check=True)
