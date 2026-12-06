"""Does ADTOF activation peak track hit loudness? Spearman rho between activation peak and
band-limited level at the onset (drum-only MDB tracks), per lane. Usage: velocity_check.py ACTS_DIR"""
import sys, json
from pathlib import Path
import numpy as np, librosa
from scipy.stats import spearmanr
sys.path.insert(0, str(Path(__file__).parent))
from pick import load, peaks_madmom, COLS, DEFAULT_THR, MANIFEST
BANDS = {"BD": (30, 150), "SD": (150, 4000), "TT": (60, 400), "HH": (6000, 16000), "CY": (4000, 16000)}
man = {m["id"]: m for m in json.loads(MANIFEST.read_text())}
data = load(sys.argv[1]); xs = {l: [] for l in COLS}; ys = {l: [] for l in COLS}; ws = {l: [] for l in COLS}
for i, (a, _) in data.items():
    y, sr = librosa.load(man[i]["drums"], sr=44100, mono=True)
    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=441)); f = librosa.fft_frequencies(sr=sr, n_fft=2048)
    for c, l in enumerate(COLS):
        lo, hi = BANDS[l]; band = S[(f >= lo) & (f < hi)].sum(0)
        for k in peaks_madmom(a[:, c], DEFAULT_THR[c]):
            xs[l].append(a[k, c]); ys[l].append(20*np.log10(band[k:k+4].max()+1e-9)); ws[l].append(20*np.log10(np.abs(y[k*441:k*441+2205]).max()+1e-9))
for l in COLS:
    print(f"{l}: n={len(xs[l])} rho(act, band dB)={spearmanr(xs[l], ys[l])[0]:.2f} rho(act, wave peak dB)={spearmanr(xs[l], ws[l])[0]:.2f} rho(band, wave)={spearmanr(ys[l], ws[l])[0]:.2f}")
