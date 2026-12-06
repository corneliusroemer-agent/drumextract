from dataclasses import dataclass
from pathlib import Path
import subprocess
import sys
import numpy as np
import librosa
import pretty_midi

LANES = {'HH': 42, 'SD': 38, 'BD': 36}

@dataclass(frozen=True)
class Hit:
    time: float
    lane: str
    velocity: int = 90


def separate(source: Path, output: Path) -> Path:
    subprocess.run([sys.executable, '-m', 'demucs', '-n', 'htdemucs',
                    '--two-stems', 'drums', '-d', 'cpu', '-o', str(output),
                    str(source)], check=True, capture_output=True, text=True)
    return output / 'htdemucs' / source.stem / 'drums.wav'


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


def tab(hits, bpm, origin=0., resolution=16):
    step = 240/bpm/resolution
    cells = [(round((h.time-origin)/step), h.lane) for h in hits]
    cells = [(i,l) for i,l in cells if i>=0 and l in LANES]
    bars = max((i//resolution+1 for i,l in cells), default=1)
    occupied = set(cells)
    return '\n'.join(l+'|'+ '|'.join(''.join(('x' if l=='HH' else 'o') if (b*resolution+i,l) in occupied else '-' for i in range(resolution)) for b in range(bars))+'|' for l in LANES)


def midi(hits, bpm, path):
    song = pretty_midi.PrettyMIDI(initial_tempo=bpm)
    kit = pretty_midi.Instrument(program=0, is_drum=True)
    for h in hits:
        kit.notes.append(pretty_midi.Note(h.velocity, LANES[h.lane], h.time, h.time+.05))
    song.instruments.append(kit)
    song.write(str(path))
