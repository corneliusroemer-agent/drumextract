# 07 — Mac offload: Demucs stems for all 87 tracks, v0.2 and ADTOF on mix / Demucs stem / drum-only

Run on an Apple M4 Max (16 cores, 64 GB). Separation on the GPU (MPS), transcription on the CPU (8 threads, `nice 10`).

## Headline

On the Demucs stem, which is what the app feeds the transcriber, ADTOF scores macro F (BD/SD/HH) **0.80 on all 87 tracks and 0.85 on MDB 23**. v0.2 scores 0.60 and 0.67. Separating first helps both transcribers. ADTOF gains +0.05 macro over the full mix. On MDB that is BD 0.85→0.93 and SD 0.71→0.77, with HH unchanged. ADTOF on the Demucs stem closes about half of the gap between full mix and ground-truth drums.

## Results (micro F, ±50 ms, harness `01-eval-harness/evaluate.py`)

v0.2 outputs only BD/SD/HH, so its TT and CY are 0 by construction (every reference hit is counted as a miss).

### All 87 tracks (23 MDB + 64 ENST, 82.7 min)

| transcriber | input | BD | SD | HH | TT | CY | macro BD/SD/HH |
|---|---|---|---|---|---|---|---|
| v0.2 | full mix | 0.49 | 0.40 | 0.09 | 0.00 | 0.00 | 0.33 |
| v0.2 | Demucs stem | 0.72 | 0.59 | 0.48 | 0.00 | 0.00 | 0.60 |
| v0.2 | drum-only (GT) | 0.73 | 0.62 | 0.39 | 0.00 | 0.00 | 0.58 |
| ADTOF | full mix | 0.79 | 0.66 | 0.81 | 0.31 | 0.76 | 0.75 |
| ADTOF | Demucs stem | 0.84 | 0.72 | 0.84 | 0.38 | 0.78 | 0.80 |
| ADTOF | drum-only (GT) | 0.90 | 0.81 | 0.86 | 0.38 | 0.85 | 0.86 |

### MDB 23

| transcriber | input | BD | SD | HH | TT | CY | macro BD/SD/HH |
|---|---|---|---|---|---|---|---|
| v0.2 | full mix | 0.47 | 0.49 | 0.06 | 0.00 | 0.00 | 0.34 |
| v0.2 | Demucs stem | 0.77 | 0.69 | 0.54 | 0.00 | 0.00 | 0.67 |
| v0.2 | drum-only (GT) | 0.85 | 0.77 | 0.55 | 0.00 | 0.00 | 0.72 |
| ADTOF | full mix | 0.85 | 0.71 | 0.85 | 0.35 | 0.84 | 0.80 |
| ADTOF | Demucs stem | 0.93 | 0.77 | 0.86 | 0.42 | 0.85 | 0.85 |
| ADTOF | drum-only (GT) | 0.96 | 0.80 | 0.86 | 0.32 | 0.87 | 0.88 |

### ENST 64

| transcriber | input | BD | SD | HH | TT | CY | macro BD/SD/HH |
|---|---|---|---|---|---|---|---|
| v0.2 | full mix | 0.50 | 0.36 | 0.10 | 0.00 | 0.00 | 0.32 |
| v0.2 | Demucs stem | 0.71 | 0.55 | 0.46 | 0.00 | 0.00 | 0.57 |
| v0.2 | drum-only (GT) | 0.70 | 0.55 | 0.33 | 0.00 | 0.00 | 0.53 |
| ADTOF | full mix | 0.78 | 0.64 | 0.79 | 0.30 | 0.73 | 0.74 |
| ADTOF | Demucs stem | 0.82 | 0.70 | 0.83 | 0.37 | 0.74 | 0.78 |
| ADTOF | drum-only (GT) | 0.88 | 0.81 | 0.86 | 0.40 | 0.84 | 0.85 |

Observations:
- ADTOF's remaining loss on the Demucs stem is mostly recall. All 87: BD P 0.95 / R 0.75, SD P 0.95 / R 0.58. Lowering the BD/SD thresholds for stem input is the obvious next knob. It has not been tuned here.
- The ADTOF numbers on MDB full mix (BD/SD/HH 0.85 / 0.71 / 0.85) and drum-only (0.96 / 0.80 / 0.86) match the earlier topic-02 results (drum-only SD 0.81 there), so this pipeline reproduces them.
- On ENST, v0.2 does better on the Demucs stem than on the ground-truth drum audio for HH (0.46 against 0.33). ENST's drum track is the wet mix, and v0.2's fixed energy-ratio thresholds suit Demucs output better there. This is a property of v0.2's thresholds, not evidence that the stem is cleaner.
- Per-lane P/R/n and per-track scores are in `07-mac-offload/results/scores/*.json`.

## Demucs on this Mac

htdemucs, `--two-stems drums`, default settings (`--shifts 1`, overlap 0.25), on MPS, in a separate venv (`.venv-new`: torch 2.15.0, demucs 4.1.0 from PyPI).

| device / torch | 30 s clip | 4 min song | all 87 tracks (82.7 min) |
|---|---|---|---|
| CPU, torch 2.5.1 (8 threads) | 9–11 s | 69 s (≈17 s per audio min) | not run |
| CPU, torch 2.15.0 (8 threads) | 9.4 s | — | — |
| **MPS, torch 2.15.0** | 2.8 s | 8.7 s (≈2.2 s per audio min) | **171.8 s = 2.08 s per audio min** |

The times include process start and model load (about 2 s per invocation). The full run is one demucs invocation over all 87 files. On MPS, Demucs runs at about 29× real time, about 8× faster than CPU on this Mac. On the box (4 vCPU) it takes 43–75 s per 30 s clip, about 90–150 s per audio min.

## GPU (MPS) findings

- **torch 2.5.1 (`.venv`)**: `-d mps` fails with `NotImplementedError: Output channels > 65536 not supported at the MPS device` from `F.conv1d`. `PYTORCH_ENABLE_MPS_FALLBACK=1` does not help.
- **torch 2.15.0 (`.venv-new`)**: `-d mps` works unchanged. No `--segment`, no splitting of the conv and no fallback variable is needed. MLX, ONNX and CoreML ports were therefore not tried.
- **MPS output matches CPU.** With `--shifts 0` (deterministic), MPS against CPU on the same torch gives correlation 1.000000 and SDR 82 dB. MPS (torch 2.15) against CPU (torch 2.5.1) gives correlation 0.999997 and SDR 48 dB (30 s clip, drums stem).
- With the default `--shifts 1`, Demucs applies a random time offset, so repeated runs of the same input differ even on CPU. CPU against CPU gives correlation 0.993 / SDR 18 dB, and MPS against CPU 0.99. The stems here use the default settings, like the app. My stems against the 3 existing box stems (CPU, default settings) give drums correlation 0.997 / 0.997 / 0.998 (Britpop, Punk, Rockabilly), SDR 22–25 dB. If the app needs reproducible stems, it should pass `--shifts 0`.
- **ADTOF on MPS** gives byte-identical predictions to CPU, but it is slower: 1.8–3.1 s against 0.4–1.2 s per track, because of the bidirectional GRU and the transfers. Its time is spent mostly in the STFT/filterbank, which runs on the CPU either way. ADTOF stays on the CPU: about 41 s for all 82.7 min of audio, about 0.5 s per audio min. v0.2 takes the same time.

## Box code review

I read `01-eval-harness/evaluate.py`, `01-eval-harness/run_v02.py`, `02-transcription-models/transcribe.py` and `v02-original/engine.py` in full (sha256 in `07-mac-offload/boxcode.sha256`). None of them makes network calls or uses eval/exec, and none of them is obfuscated. `engine.separate()` calls `python -m demucs` through `subprocess` (allowed, and not called here). `evaluate.py` writes only its `--json` target. `transcribe.py` loads weights with `weights_only=True`. Nothing in them is suspicious.

One defect: **`transcribe.py` cannot load the upstream ADTOF weights file.** `_load()` calls `load_state_dict(torch.load(WEIGHTS, weights_only=True), strict=True)`, but the `.pth` at ADTOF-pytorch 85c192e (sha256 `1bc986e5…7320`, identical to the copy on the box) is a wrapper `{"model_weights": …, "model_info": …}`. The load raises "Missing key(s) … Unexpected key(s): model_weights, model_info". Upstream's own `load_pytorch_weights` unwraps `checkpoint["model_weights"]`. Here, I saved `model_weights` as a bare state_dict (it loads with `weights_only=True` and matches with `strict=True`) and pointed `ADTOF_WEIGHTS` at it. If the app imports `transcribe.py` as it is, ADTOF fails at the first call. The fix is a one-line unwrap in `_load()`.

ADTOF itself was cloned from GitHub at 85c192e78f716ea0b111cc8a5ee4a8f6a3a4f8a9, not copied from the box.

## Files

`07-mac-offload/`:
- `scripts/separate_all.sh`: Demucs on MPS over the manifest
- `scripts/run_transcribers.py`: runs both transcribers through the box's `engine.analyze` / `transcribe.transcribe`
- `scripts/score_all.py`: scores through `evaluate.main`
- `scripts/compare_wav.py`: correlation and SDR between stems
- `results/preds/{v02,adtof}_{mix,demucs,drums}/<id>.json` (plus `_timing.json`)
- `results/scores/<transcriber>_<input>_{all,mdb,enst}.json` (full evaluate.py output, including per-track scores)
- `results/summary.md`, `demucs_timing.txt`, `boxcode.sha256`

Stems: `data/eval/stems/htdemucs/<id>/{drums,no_drums}.wav` for the 84 tracks that had none (44.1 kHz stereo PCM16, same layout as the existing 3). The 3 existing stems were left untouched. The scores above use the Mac stems for all 87 tracks, including those 3. `manifest.json` was not edited, so its `demucs_drums` / `demucs_no_drums` fields still list only the original 3.

## Not run

- Demucs on CPU for the full set (MPS replaced it). MLX, ONNX and CoreML ports were not needed.
- Threshold tuning of ADTOF or v0.2 for stem input.
- Other Demucs models (htdemucs_ft, mdx) and `--shifts` > 1.
- Scoring at windows other than 50 ms.
