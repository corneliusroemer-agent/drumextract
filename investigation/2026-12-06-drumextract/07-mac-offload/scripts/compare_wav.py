"""Compare two wav files: Pearson correlation and SDR of b against a as reference."""
import sys
import numpy as np
import soundfile as sf

a, sra = sf.read(sys.argv[1], always_2d=True)
b, srb = sf.read(sys.argv[2], always_2d=True)
assert sra == srb, (sra, srb)
n = min(len(a), len(b))
a, b = a[:n].ravel(), b[:n].ravel()
corr = np.corrcoef(a, b)[0, 1]
sdr = 10 * np.log10(np.sum(a**2) / max(np.sum((a - b) ** 2), 1e-20))
print(f"corr={corr:.6f} sdr_db={sdr:.2f} maxabsdiff={np.max(np.abs(a-b)):.5f} n={n}")
