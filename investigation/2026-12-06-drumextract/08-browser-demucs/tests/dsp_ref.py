"""Write torch reference STFT/iSTFT tensors for dsp_test.mjs. Usage: python dsp_ref.py CLIP.f32 OUTDIR"""
import sys, types
import numpy as np, torch
from demucs.htdemucs import HTDemucs
SEG = 343980
m = types.SimpleNamespace(hop_length=1024, nfft=4096, cac=True, wiener_iters=0)
clip = np.fromfile(sys.argv[1], np.float32).reshape(-1, 2).T
x = torch.from_numpy(clip[:, 10000:10000 + SEG].copy())[None]
spec = HTDemucs._magnitude(m, HTDemucs._spec(m, x))
torch.manual_seed(1)
so = torch.randn(1, 2, 4, 2048, 336)
wav = HTDemucs._ispec(m, HTDemucs._mask(m, None, so), SEG)
out = sys.argv[2]
x.numpy().astype(np.float32).tofile(f"{out}/seg.f32")
spec.numpy().astype(np.float32).tofile(f"{out}/spec.f32")
so.numpy().tofile(f"{out}/so.f32")
wav.numpy().astype(np.float32).tofile(f"{out}/ispec.f32")
print(spec.shape, wav.shape)
