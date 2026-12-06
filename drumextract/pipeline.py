"""The processing job: decode -> separate -> transcribe -> beats -> stream-friendly audio."""
from __future__ import annotations

import logging
import subprocess
import time

import numpy as np

from . import audio

log = logging.getLogger("drumextract.pipeline")

# Stage weights for the overall progress bar (Demucs dominates).
STAGES = [("decode", 0.03), ("separate", 0.75), ("transcribe", 0.10), ("beats", 0.04), ("encode", 0.08)]


def _scaled(progress, name):
    start = sum(w for n, w in STAGES[: [n for n, _ in STAGES].index(name)])
    weight = dict(STAGES)[name]
    return lambda frac, label=name: progress(label, start + weight * frac)


def beats(drums_wav, rest_wav) -> dict:
    """librosa beat tracking on drums + rest (the full mix). Fixed-BPM grid seeded from it."""
    import librosa
    y, sr = librosa.load(str(drums_wav), sr=22050, mono=True)
    r, _ = librosa.load(str(rest_wav), sr=22050, mono=True)
    hop = 256
    env = librosa.onset.onset_strength(y=y + r, sr=sr, hop_length=hop)
    tempo, frames = librosa.beat.beat_track(onset_envelope=env, sr=sr, hop_length=hop)
    bpm = float(np.asarray(tempo).reshape(-1)[0]) or 120.0
    bt = librosa.frames_to_time(frames, sr=sr, hop_length=hop)
    return {"beat_tracker": "librosa", "bpm": round(bpm, 2), "beats": [round(float(t), 4) for t in bt],
            "downbeats": [], "origin": round(float(bt[0]), 4) if len(bt) else 0.0}


def encode_opus(wav, dst, bitrate="160k"):
    subprocess.run([audio.ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y", "-i", str(wav),
                    "-c:a", "libopus", "-b:a", bitrate, str(dst)], check=True, capture_output=True)


def run(job, progress) -> None:
    from .transcribe import transcribe

    m = job.meta()
    root = job.root
    timings = {}

    t = time.time()
    _scaled(progress, "decode")(0)
    duration = audio.decode(root / m["upload"], root / "original.wav")
    job.update(duration=round(duration, 2))
    timings["decode"] = round(time.time() - t, 2)

    t = time.time()
    sep = _scaled(progress, "separate")
    sep(0)
    drums, rest = audio.separate(root / "original.wav", root, progress=sep)
    timings["separate"] = round(time.time() - t, 2)

    t = time.time()
    _scaled(progress, "transcribe")(0)
    try:
        hits = transcribe(drums)
        transcriber = "ADTOF Frame_RNN (PyTorch port)"
    except Exception:  # noqa: BLE001 - fall back to the v0.2 heuristic
        log.exception("ADTOF failed, falling back to v0.2 classifier")
        from .legacy import analyze
        hits = analyze(drums)[0]
        transcriber = "v0.2 spectral heuristic (fallback)"
    job.write("hits_auto.json", [h.to_json() for h in hits])
    job.write("hits.json", [h.to_json() for h in hits])
    timings["transcribe"] = round(time.time() - t, 2)

    t = time.time()
    _scaled(progress, "beats")(0)
    analysis = beats(drums, rest)
    analysis.update(duration=round(duration, 3), transcriber=transcriber)
    job.write("analysis.json", analysis)
    job.write("settings.json", {"bpm": analysis["bpm"], "origin": analysis["origin"], "resolution": 16,
                                "beats_per_bar": 4, "mode": "tracked"})
    timings["beats"] = round(time.time() - t, 2)

    t = time.time()
    enc = _scaled(progress, "encode")
    for i, name in enumerate(("drums", "no_drums", "original")):
        enc(i / 3)
        encode_opus(root / f"{name}.wav", root / f"{name}.ogg")
    timings["encode"] = round(time.time() - t, 2)
    job.update(timings=timings, transcriber=transcriber)
