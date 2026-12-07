"""Decoding, Demucs separation with progress, and waveform peaks."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf


def ffmpeg_exe() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def decode(src: Path, dst: Path, sr: int = 44100) -> float:
    """Decode any input to 16-bit stereo WAV at `sr`. Returns duration in seconds."""
    subprocess.run([ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y", "-i", str(src),
                    "-vn", "-ac", "2", "-ar", str(sr), "-c:a", "pcm_s16le", str(dst)],
                   check=True, capture_output=True, text=True)
    return sf.info(str(dst)).duration


_PROGRESS = re.compile(r"([\d.]+)/([\d.]+) \[")


def separate(src: Path, workdir: Path, progress=lambda f: None, model: str = "htdemucs",
             shifts: int = 1, overlap: float = 0.25, threads: int = 4) -> tuple[Path, Path]:
    """Run Demucs two-stem drum separation in a subprocess, parse tqdm progress from stderr.

    Returns (drums.wav, no_drums.wav) inside `workdir`.
    """
    out = workdir / "demucs"
    env = dict(os.environ, OMP_NUM_THREADS=str(threads), MKL_NUM_THREADS=str(threads))
    python = os.environ.get("DRUMEXTRACT_DEMUCS_PYTHON", sys.executable)
    devices = [demucs_device()]
    if devices[0] != "cpu":
        devices.append("cpu")  # fall back if the accelerator fails (e.g. MPS on old torch)
    for device in devices:
        cmd = [python, "-m", "demucs", "-n", model, "--two-stems", "drums", "-d", device,
               "--shifts", str(shifts), "--overlap", str(overlap), "-o", str(out), str(src)]
        try:
            return _run_demucs(cmd, env, progress, out, model, src, workdir)
        except RuntimeError:
            shutil.rmtree(out, ignore_errors=True)
            if device == devices[-1]:
                raise


def demucs_device() -> str:
    """DRUMEXTRACT_DEVICE (cpu, mps, cuda) or auto: CUDA, then Apple MPS, then CPU."""
    want = os.environ.get("DRUMEXTRACT_DEVICE", "auto")
    if want != "auto":
        return want
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


def _run_demucs(cmd, env, progress, out, model, src, workdir):
    env = dict(env, PYTORCH_ENABLE_MPS_FALLBACK="1")
    proc = subprocess.Popen(cmd, stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, env=env)
    tail = b""
    buf = b""
    assert proc.stderr is not None
    while True:
        chunk = proc.stderr.read1(4096) if hasattr(proc.stderr, "read1") else proc.stderr.read(4096)
        if not chunk:
            break
        tail = (tail + chunk)[-8000:]
        buf += chunk
        parts = re.split(rb"[\r\n]", buf)
        buf = parts[-1]
        for line in parts[:-1]:
            m = _PROGRESS.search(line.decode(errors="ignore"))
            if m and float(m.group(2)) > 0:
                progress(float(m.group(1)) / float(m.group(2)))
    if proc.wait() != 0:
        raise RuntimeError("Demucs failed: " + tail.decode(errors="ignore")[-1500:])
    stem_dir = out / model / src.stem
    drums, rest = workdir / "drums.wav", workdir / "no_drums.wav"
    shutil.move(str(stem_dir / "drums.wav"), drums)
    shutil.move(str(stem_dir / "no_drums.wav"), rest)
    shutil.rmtree(out, ignore_errors=True)
    return drums, rest


def peaks(path: Path, per_second: int = 200) -> dict:
    """Min/max envelope of the mono signal, `per_second` buckets per second, int8-scaled."""
    y, sr = sf.read(str(path), dtype="float32", always_2d=True)
    y = y.mean(axis=1)
    hop = max(1, sr // per_second)
    n = len(y) // hop
    y = y[: n * hop].reshape(n, hop)
    scale = float(np.abs(y).max()) or 1.0
    mn = np.round(y.min(axis=1) / scale * 127).astype(int)
    mx = np.round(y.max(axis=1) / scale * 127).astype(int)
    return {"rate": sr / hop, "min": mn.tolist(), "max": mx.tolist()}
