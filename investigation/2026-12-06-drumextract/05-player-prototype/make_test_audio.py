"""Generate test audio for the player prototype and the benchmarks (numpy only, no Demucs).

Writes large files to ~/work/drumextract/data/player/ and symlinks proto/media -> there.
  proto-media/drums.wav, no_drums.wav, mix.wav  30 s stereo 44.1 kHz, 120 BPM
  proto-media/hits.json                         {"hits": [{t, lane, vel}], "cells": [{t, bar, beat, sub}], "duration"}
  bench/song_300s.wav (+ .flac/.opus/.mp3)       5-min stereo 44.1 kHz for decode time / memory
  bench/clicks_200s.wav                          impulse every 0.5 s, for drift measurement
"""
import json
import os
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf

SR = 44100
HERE = Path(__file__).resolve().parent
DATA = Path.home() / "work/drumextract/data/player"
rng = np.random.default_rng(0)


def env(n, tau):
    return np.exp(-np.arange(n) / (tau * SR))


def kick(n=int(0.35 * SR)):
    t = np.arange(n) / SR
    f = 45 + 110 * np.exp(-t / 0.03)
    return 0.9 * np.sin(2 * np.pi * np.cumsum(f) / SR) * env(n, 0.12)


def snare(n=int(0.2 * SR)):
    t = np.arange(n) / SR
    return 0.5 * rng.standard_normal(n) * env(n, 0.05) + 0.4 * np.sin(2 * np.pi * 190 * t) * env(n, 0.04)


def hihat(n=int(0.06 * SR)):
    x = rng.standard_normal(n)
    x = np.diff(x, prepend=0)  # crude high-pass
    return 0.25 * x * env(n, 0.015)


def place(buf, sound, t, gain=1.0):
    i = int(round(t * SR))
    j = min(len(buf), i + len(sound))
    if i < len(buf):
        buf[i:j] += gain * sound[: j - i]


def proto_media(out: Path, dur=30.0, bpm=120.0, offset=0.5):
    n = int(dur * SR)
    drums = np.zeros(n)
    hits = []
    beat = 60 / bpm
    t = offset
    k = 0
    while t < dur - 0.5:
        sub = k % 2  # 8th notes
        b = (k // 2) % 4
        hits.append({"t": round(t, 6), "lane": "HH", "vel": 70})
        place(drums, hihat(), t)
        if sub == 0 and b in (0, 2):
            hits.append({"t": round(t, 6), "lane": "BD", "vel": 100})
            place(drums, kick(), t)
        if sub == 0 and b in (1, 3):
            hits.append({"t": round(t, 6), "lane": "SD", "vel": 100})
            place(drums, snare(), t)
        t += beat / 2
        k += 1
    # tones for the rest-of-song: a chord per bar
    tt = np.arange(n) / SR
    chords = [(220, 277.2, 329.6), (196, 246.9, 293.7), (174.6, 220, 261.6), (196, 246.9, 293.7)]
    music = np.zeros(n)
    bar = 4 * beat
    for i, (s, e) in enumerate(zip(np.arange(offset, dur, bar), np.arange(offset + bar, dur + bar, bar))):
        a, b_ = int(s * SR), min(n, int(e * SR))
        for f in chords[i % 4]:
            music[a:b_] += 0.12 * np.sin(2 * np.pi * f * tt[a:b_])
    fade = np.minimum(1, np.minimum(tt, dur - tt) / 0.05)
    music *= fade
    drums_st = np.stack([drums, drums * 0.9], 1)
    music_st = np.stack([music * 0.9, music], 1)
    mix = drums_st + music_st
    out.mkdir(parents=True, exist_ok=True)
    for name, x in [("drums", drums_st), ("no_drums", music_st), ("mix", mix)]:
        sf.write(out / f"{name}.wav", np.clip(x, -1, 1).astype(np.float32), SR, subtype="PCM_16")
    cells = []
    sub_per_beat = 4
    step = beat / sub_per_beat
    i = 0
    while offset + i * step < dur:
        cells.append({"t": round(offset + i * step, 6), "bar": i // 16, "beat": (i // 4) % 4, "sub": i % 4})
        i += 1
    (out / "hits.json").write_text(json.dumps({"duration": dur, "hits": hits, "cells": cells}))
    print(out, len(hits), "hits", len(cells), "cells")


def bench_media(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    # 5-minute "song": noise-ish music so codecs work for real; one marker click at exactly 1.000 s
    n = 300 * SR
    tt = np.arange(n) / SR
    x = 0.1 * np.sin(2 * np.pi * 220 * tt) + 0.03 * rng.standard_normal(n)
    x[SR - 0: SR + 0 + 1] = 0  # marker region silenced around the click
    x[int(0.9 * SR): int(1.1 * SR)] = 0
    x[SR] = 0.95
    st = np.stack([x, x], 1).astype(np.float32)
    wav = out / "song_300s.wav"
    sf.write(wav, st, SR, subtype="PCM_16")
    for ext, args in [("flac", []), ("opus", ["-c:a", "libopus", "-b:a", "160k"]), ("mp3", ["-c:a", "libmp3lame", "-b:a", "192k"])]:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), *args, str(out / f"song_300s.{ext}")], check=True)
    # click track for drift: impulse every 0.5 s, 200 s
    n = 200 * SR
    c = np.zeros(n, np.float32)
    for k in range(1, 400):
        i = int(k * 0.5 * SR)
        c[i: i + 8] = 0.9  # 8-sample pulse survives resampling / time-stretch
    sf.write(out / "clicks_200s.wav", np.stack([c, c], 1), SR, subtype="PCM_16")
    for f in sorted(out.iterdir()):
        print(f.name, f.stat().st_size)


if __name__ == "__main__":
    proto_media(DATA / "proto-media")
    bench_media(DATA / "bench")
    for link, target in [(HERE / "proto/media", DATA / "proto-media"), (HERE / "bench/media", DATA / "bench")]:
        link.parent.mkdir(exist_ok=True)
        if link.is_symlink() or link.exists():
            link.unlink()
        os.symlink(target, link)
