"""5-minute track: time and peak RSS of transcribe() (chunked), and chunked vs whole-sequence activations.
Usage: longtrack_test.py {chunked|whole}   (run each in its own process so ru_maxrss is per mode)"""
import os, sys, time, resource
from pathlib import Path
import numpy as np, librosa, soundfile as sf
sys.path.insert(0, str(Path(__file__).parent))
import transcribe as T

src = Path.home() / "work/drumextract/data/eval/audio/mdb"
wav = Path.home() / "work/drumextract/data/02-transcription-models/long300.wav"
if not wav.exists():
    ys = [librosa.load(str(p), sr=44100, mono=True)[0] for p in sorted(src.glob("*_drums.wav"))]
    y = np.concatenate(ys)[: 300 * 44100]
    sf.write(wav, y, 44100)
mode = sys.argv[1]
if mode == "whole":
    T.CHUNK_S = 1e9
t0 = time.time(); T._load(); t_load = time.time() - t0
y, _ = librosa.load(str(wav), sr=44100, mono=True)
t1 = time.time(); mag = T.stft_mag(y); act = T.activations(mag); t_act = time.time() - t1
np.save(wav.with_suffix(f".{mode}.npy"), act)
t2 = time.time(); hits = T.transcribe(wav); t_all = time.time() - t2
print(f"{mode}: dur={len(y)/44100:.0f}s load={t_load:.2f}s stft+model={t_act:.1f}s transcribe()={t_all:.1f}s "
      f"RTF={t_all/(len(y)/44100):.3f} hits={len(hits)} peakRSS={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024:.0f}MB")
other = wav.with_suffix(".whole.npy" if mode == "chunked" else ".chunked.npy")
if other.exists():
    o = np.load(other)
    print(f"max |chunked-whole| activation diff = {np.abs(o - act).max():.4f}")
