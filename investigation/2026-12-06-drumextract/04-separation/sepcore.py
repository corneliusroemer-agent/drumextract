"""In-process Demucs separation for DrumExtract (demucs 4.0.1, CPU).

    from sepcore import separate
    drums, no_drums = separate("song.mp3", "jobs/abc/", progress_cb=lambda f: print(f"{f:.0%}"))

- The model is loaded once per process and cached (`get_separator`), so a long-lived
  worker pays the ~1-3 s load only once.
- Progress: demucs.apply_model only offers a tqdm bar; we swap the `tqdm` module that
  demucs.apply uses for a shim that reports fractions to a callback. Every split pass
  (one per sub-model x shift) is counted, so the fraction is monotonic over the whole job.
- Presets:
    "default": htdemucs, shifts=1, overlap=0.25 (identical maths to v0.2's CLI call)
    "fast":    htdemucs, shifts=0, overlap=0.1
    "hq":      htdemucs_ft *drums sub-model only*, shifts=1, overlap=0.25.
               htdemucs_ft is a bag of 4 specialists with an identity weight matrix,
               so its drums output comes only from sub-model 0: running that one model
               gives the bag's drums at 1x cost instead of 4x.
- no_drums: "minus" (mix - drums; drums + no_drums == mix exactly) or "add"
  (sum of the model's bass/other/vocals outputs; what the CLI's --two-stems writes).
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
import typing as tp
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf
import torch

import demucs.apply as dapply
from demucs.apply import BagOfModels, apply_model
from demucs.pretrained import get_model

torch.set_num_threads(int(os.environ.get("DEMUCS_THREADS", "4")))

ProgressCb = tp.Callable[[float], None]


@dataclass(frozen=True)
class Preset:
    model: str = "htdemucs"
    drums_submodel_only: bool = False   # only meaningful for htdemucs_ft
    shifts: int = 1
    overlap: float = 0.25
    segment: float | None = None
    jobs: int = 0
    no_drums: str = "minus"             # "minus" | "add"


PRESETS = {
    "default": Preset(),
    "fast": Preset(shifts=0, overlap=0.1),
    "hq": Preset(model="htdemucs_ft", drums_submodel_only=True),
}

_models: dict[tuple[str, bool], torch.nn.Module] = {}
_lock = threading.Lock()   # one separation at a time per process (tqdm shim is global)


def get_separator(name: str, drums_only: bool = False) -> torch.nn.Module:
    key = (name, drums_only)
    if key not in _models:
        m = get_model(name)
        if drums_only:
            assert isinstance(m, BagOfModels)
            # pick the sub-model whose weight row is non-zero for drums
            k = m.sources.index("drums")
            idx = [i for i, w in enumerate(m.weights) if w[k] > 0]
            assert len(idx) == 1, f"{name}: drums is averaged over {idx}, can't drop sub-models"
            m = m.models[idx[0]]
        m.eval()
        _models[key] = m
    return _models[key]


class _TqdmShim:
    """Stands in for the `tqdm` module inside demucs.apply."""

    def __init__(self, cb: ProgressCb | None, n_passes: int):
        self.cb, self.n_passes, self.pass_idx = cb, n_passes, 0

    def tqdm(self, iterable, **_kw):
        items = list(iterable)
        n = len(items)
        for i, item in enumerate(items):
            yield item          # caller runs future.result() for chunk i after this
            if self.cb:
                self.cb(min(1.0, (self.pass_idx + (i + 1) / n) / self.n_passes))
        self.pass_idx += 1


def separate_tensor(wav: torch.Tensor, preset: Preset = PRESETS["default"],
                    progress_cb: ProgressCb | None = None) -> tuple[torch.Tensor, torch.Tensor]:
    """wav: (2, n) float at 44.1 kHz. Returns (drums, no_drums), each (2, n)."""
    out, sources = separate_sources(wav, preset, progress_cb)
    k = sources.index("drums")
    drums = out[k]
    if preset.no_drums == "minus":
        no_drums = wav - drums
    else:
        no_drums = out[[i for i in range(len(sources)) if i != k]].sum(0)
    return drums, no_drums


def separate_sources(wav: torch.Tensor, preset: Preset,
                     progress_cb: ProgressCb | None = None) -> tuple[torch.Tensor, list[str]]:
    """All model outputs, (n_sources, 2, n), de-normalised, plus the source names."""
    model = get_separator(preset.model, preset.drums_submodel_only)
    n_models = len(model.models) if isinstance(model, BagOfModels) else 1
    n_passes = n_models * max(1, preset.shifts)
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std() + 1e-8
    x = (wav - mean) / std
    with _lock:
        orig = dapply.tqdm
        dapply.tqdm = _TqdmShim(progress_cb, n_passes)
        try:
            with torch.no_grad():
                out = apply_model(model, x[None], shifts=preset.shifts, split=True,
                                  overlap=preset.overlap, progress=True, device="cpu",
                                  num_workers=preset.jobs, segment=preset.segment)[0]
        finally:
            dapply.tqdm = orig
    # the CLI adds the mean back to every stem; for "minus" consistency we do the same
    return out * std + mean, list(model.sources)


def load_audio(path: str | Path, samplerate: int = 44100) -> torch.Tensor:
    """Any ffmpeg-readable file -> (2, n) float32 tensor.
    (demucs.audio.AudioFile needs ffprobe, which the imageio-ffmpeg build lacks; the CLI then
    silently falls back to torchaudio. Piping raw f32 from ffmpeg needs only ffmpeg.)"""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0",
                          "-f", "f32le", "-ac", "2", "-ar", str(samplerate), "-"],
                         check=True, capture_output=True).stdout
    return torch.from_numpy(np.frombuffer(raw, dtype=np.float32).reshape(-1, 2).T.copy())


def write_pair(drums: torch.Tensor, no_drums: torch.Tensor, outdir: Path,
               sr: int = 44100) -> tuple[Path, Path]:
    """16-bit wav. If either stem would clip, both get the same gain so their
    relative level (and drums + no_drums ~= mix) is preserved."""
    peak = max(drums.abs().max().item(), no_drums.abs().max().item())
    g = 0.99 / peak if peak > 0.99 else 1.0
    outdir.mkdir(parents=True, exist_ok=True)
    paths = (outdir / "drums.wav", outdir / "no_drums.wav")
    for p, s in zip(paths, (drums, no_drums)):
        sf.write(p, (s * g).T.numpy(), sr, subtype="PCM_16")
    return paths


def separate(path: str | Path, outdir: str | Path, progress_cb: ProgressCb | None = None,
             preset: str | Preset = "default") -> tuple[Path, Path]:
    p = PRESETS[preset] if isinstance(preset, str) else preset
    wav = load_audio(path)
    drums, no_drums = separate_tensor(wav, p, progress_cb)
    return write_pair(drums, no_drums, Path(outdir))


if __name__ == "__main__":
    import argparse
    import fcntl
    import resource

    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("outdir")
    ap.add_argument("--preset", default="default", choices=list(PRESETS))
    ap.add_argument("--repeat", type=int, default=1, help="run N times on the cached model")
    a = ap.parse_args()
    lock = open(Path.home() / "work/drumextract/.heavy.lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)
    last = [-1.0]

    def cb(f):
        if f - last[0] >= 0.1 or f >= 1.0:
            last[0] = f
            print(f"  progress {f:5.1%}  t={time.perf_counter() - t0:6.1f}s", flush=True)

    t_load = time.perf_counter()
    get_separator(PRESETS[a.preset].model, PRESETS[a.preset].drums_submodel_only)
    print(f"model load {time.perf_counter() - t_load:.2f}s")
    for r in range(a.repeat):
        t0 = time.perf_counter()
        d, nd = separate(a.input, a.outdir, cb, a.preset)
        print(f"run {r}: {time.perf_counter() - t0:.2f}s -> {d}, {nd}; "
              f"peak RSS {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024:.0f} MB")
