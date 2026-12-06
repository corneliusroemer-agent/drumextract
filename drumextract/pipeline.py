"""The processing job: decode -> separate -> transcribe -> beats -> stream-friendly audio."""
from __future__ import annotations

import logging
import subprocess
import time

import numpy as np

from . import audio

log = logging.getLogger("drumextract.pipeline")

# Stage weights for the overall progress bar (Demucs dominates).
STAGES = [("decode", 0.03), ("separate", 0.75), ("transcribe", 0.08), ("beats", 0.06), ("encode", 0.08)]


def _scaled(progress, name):
    start = sum(w for n, w in STAGES[: [n for n, _ in STAGES].index(name)])
    weight = dict(STAGES)[name]
    return lambda frac, label=name: progress(label, start + weight * frac)


_beat_model = None


def beats(original_wav, duration: float, hits=()) -> dict:
    """beat_this `final0` (MIT) on the full mix -> beats + downbeats -> tempo map.
    Falls back to librosa beats with the bar phase inferred from kick/snare hits."""
    from .grid import TempoMap
    kicks = [h.time for h in hits if h.lane == "BD"]
    snares = [h.time for h in hits if h.lane == "SD"]
    try:
        global _beat_model
        import torch
        torch.set_num_threads(4)
        from beat_this.inference import File2Beats
        if _beat_model is None:
            _beat_model = File2Beats(checkpoint_path="final0", device="cpu", dbn=False)
        bt, db = _beat_model(str(original_wav))
        tracker = "beat_this final0"
    except Exception:  # noqa: BLE001
        log.exception("beat_this failed, falling back to librosa")
        import librosa
        y, sr = librosa.load(str(original_wav), sr=22050, mono=True)
        _tempo, frames = librosa.beat.beat_track(y=y, sr=sr, hop_length=256)
        bt, db = librosa.frames_to_time(frames, sr=sr, hop_length=256), []
        tracker = "librosa (fallback, downbeat from kick/snare)"
    bt = [round(float(t), 4) for t in bt]
    db = [round(float(t), 4) for t in db]
    tm = TempoMap.from_beats(bt, db or None, duration=duration, kicks=kicks, snares=snares, source=tracker)
    first = next(b for b in tm.bars if b.index == 0)
    return {"beat_tracker": tracker, "beats": bt, "downbeats": db, "tempo_map": tm.to_json(),
            "bpm": round(tm.median_bpm(), 2), "origin": round(float(tm.time(first.start)), 4)}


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
    analysis = beats(root / "original.wav", duration, hits)
    analysis.update(duration=round(duration, 3), transcriber=transcriber)
    job.write("analysis.json", analysis)
    job.write("settings.json", {"resolution": 16})
    timings["beats"] = round(time.time() - t, 2)

    t = time.time()
    enc = _scaled(progress, "encode")
    for i, name in enumerate(("drums", "no_drums", "original")):
        enc(i / 3)
        encode_opus(root / f"{name}.wav", root / f"{name}.ogg")
    timings["encode"] = round(time.time() - t, 2)
    job.update(timings=timings, transcriber=transcriber)
