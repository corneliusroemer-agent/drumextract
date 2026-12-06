"""v0.2 spectral-ratio classifier, kept as a fallback and as the evaluation baseline."""
from pathlib import Path

import numpy as np
import librosa
from . import Hit

def analyze(path: Path):
    y, sr = librosa.load(path, sr=22050, mono=True)
    hop = 128
    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    tempo, beats = librosa.beat.beat_track(onset_envelope=onset, sr=sr, hop_length=hop)
    bpm = float(np.asarray(tempo).reshape(-1)[0])
    frames = librosa.onset.onset_detect(onset_envelope=onset, sr=sr, hop_length=hop)
    times = librosa.frames_to_time(frames, sr=sr, hop_length=hop)
    # Baseline classifier: spectral energy ratios, not a trained model.
    hits = []
    for t in times:
        start = max(0, int((t-.015)*sr))
        clip = y[start:start+int(.065*sr)]
        if len(clip)<32: continue
        power = abs(np.fft.rfft(clip*np.hanning(len(clip))))**2
        f = np.fft.rfftfreq(len(clip), 1/sr)
        total = power.sum()+1e-12
        low = power[(f>=35)&(f<180)].sum()/total
        mid = power[(f>=180)&(f<2500)].sum()/total
        high = power[f>=4500].sum()/total
        if low>.28: hits.append(Hit(float(t), 'BD'))
        if mid>.48 and low<.55: hits.append(Hit(float(t), 'SD'))
        if high>.12: hits.append(Hit(float(t), 'HH'))
    beat_times = librosa.frames_to_time(beats, sr=sr, hop_length=hop)
    return hits, bpm if bpm>0 else 120., float(beat_times[0]) if len(beat_times) else 0.
