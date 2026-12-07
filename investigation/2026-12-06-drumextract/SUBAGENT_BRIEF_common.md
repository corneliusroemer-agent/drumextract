# Common brief for DrumExtract subagents (read fully before starting)

## Goal (phase 2, from `~/work/drumextract/PAGES.md` — read it)

A static, fully client-side version of DrumExtract for GitHub Pages: everything runs in the visitor's browser (Web Worker + onnxruntime-web, WebGPU with WASM fallback), no server, no uploads. Source in `site/`, build to `docs/`, relative paths only. The FastAPI app (phase 1, `drumextract/`) stays and shares the player code. The browser pipeline must match the Python one: hit F within 0.01 of Python on the eval harness.

## Established so far (do not redo)

| Fact | Value |
|---|---|
| Python pipeline | `drumextract/pipeline.py`: ffmpeg decode 44.1 kHz stereo → Demucs `htdemucs --two-stems drums` (CLI, shifts 1, overlap 0.25) → `drumextract/transcribe.py` (ADTOF) → beat_this `final0` → `drumextract/grid.py` tempo map |
| ADTOF in the app | PyTorch port `data/ADTOF-pytorch` @ 85c192e, weights 3.6 MB (CC BY-NC-SA 4.0). Mono 44.1 kHz, **peak-normalised to −1 dBFS**, STFT 2048 / hop 441 (100 fps), 12 bands/oct log filterbank 20 Hz–20 kHz, log10(1+x); 60 s chunks with 5 s context; madmom-style peak picking (`_peaks`); thresholds **BD 0.22, SD 0.10, TT 0.40, HH 0.22, CY 0.30**; velocity from lane-band level |
| Accuracy (Python, Demucs stem, macro F BD/SD/HH) | MDB 0.862, ENST 0.809, all 87: 0.821; v0.2 0.597 (`REPORT.md`) |
| beat_this | MIT code + weights, `final0` 77 MB, `small0` 8 MB, installed in `.venv`; 9.5 s for a 3-min song on CPU |
| Demucs timing on this box | ~36–38 s per 30 s clip CPU (4 threads); 130 s for a 3-min song. Weights htdemucs 80 MB (MIT) in `~/.cache/torch/hub/checkpoints/` |
| Player | `drumextract/static/player.js` (ES module: AudioEngine, Synth, Score, Waveform, createPlayer; Drums volume + A/B crossfade). One AudioContext, AudioBufferSourceNodes. App shell `static/app.js` talks to the FastAPI API |
| Eval | manifest `data/eval/manifest.json` (87 items, each with `mix`, `drums`, `demucs_drums`, `ref`); harness `investigation/2026-12-06-drumextract/01-eval-harness/evaluate.py --preds DIR [--prefix mdb_] [--ids a,b]`; `eval/run_app_transcriber.py` writes Python preds. **Eval audio is non-commercial: never copy it into `site/` or `docs/`** |
| Installed | `.venv`: torch 2.5.1+cpu, onnx 1.23.2, onnxruntime 1.32.0, onnxscript 0.7.2, playwright. `data/npm/node_modules/onnxruntime-web` = **1.31.1** (shared; don't reinstall a different version, add other npm packages under your own `data/<slug>/npm`). node 20.19 |
| Headless browser | Chromium via `.venv/bin/playwright`; launch with `env={..., "LD_LIBRARY_PATH": "~/work/drumextract/data/player/syslibs/usr/lib/x86_64-linux-gnu"}` (missing system libs). **No GPU on this box**: WebGPU cannot be measured here; write scripts the user can run on their Mac (M4 Max) |
| Ports | 8765 = the running FastAPI app (do not stop it); 8766 = the coordinator's static build. Agents use 8770–8789 (08: 8770–8774, 09: 8775–8779, 10: 8780–8784), bind 127.0.0.1, stop servers when done |

## Paths and output rules

- Investigation dir `~/work/drumextract/investigation/2026-12-06-drumextract/`: your report `NN-<slug>.md`, your workdir `NN-<slug>/` (scripts, small samples, results). Large files (ONNX models, stems, npm trees) in `~/work/drumextract/data/<slug>/` (gitignored). Keep each workdir < ~5 MB.
- Don't edit `drumextract/`, `site/` or `docs/`: deliver modules in your workdir with a clear API; the coordinator integrates them. The coordinator commits; **don't run git commit**.
- Report: answer up front, method (rerunnable commands), results tables with numbers, sources with URL + commit/version + licence, what failed and why, what was not run. No diary.
- "Fine" is not a status: give numbers (MB, seconds per audio minute, SDR dB, F, max abs diff).
- Permission to fail: "not usable, here is why" is a result.
- You may start up to 2 sub-subagents (Opus).
- Hand back 5–10 lines: report path, main numbers, recommendation, the exact files the coordinator should copy.

## Constraints

- 4 vCPU, 15 GB RAM, shared. **One heavy process at a time across all agents** (Demucs, torch, ONNX export, browser inference runs): `flock ~/work/drumextract/.heavy.lock <cmd>`; `OMP_NUM_THREADS=4`. Short clips first.
- No sudo; Python via uv; ffmpeg at `~/.local/bin/ffmpeg`.
- **Nothing leaves the box**: no git push, no GitHub/Hugging Face repo creation or uploads, no publishing. Downloading public code, models and packages is fine; record URL, version and licence. Prefer licence-compatible prior art (MIT/Apache/BSD) and say when something is GPL/AGPL or non-commercial.
- No CDN at runtime in the delivered modules: everything is self-hosted under relative paths.
