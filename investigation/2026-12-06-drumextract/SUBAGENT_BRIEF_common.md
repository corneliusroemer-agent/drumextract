# Common brief for DrumExtract subagents (read fully before starting)

## Goal

`~/work/drumextract/TASK.md` (read it) asks to turn the v0.2 Streamlit prototype (`v02-original/`: Demucs `htdemucs --two-stems drums`, librosa beats/onsets, hand-tuned FFT kick/snare/hi-hat classifier, fixed-BPM 4/4 grid, ASCII tab + MIDI, SVG score player) into a FastAPI + browser web app with: background jobs with progress; a Web Audio mixer (drum stem, rest-of-song at about -18 dB, original mix, synthesized transcription) on one clock; better transcription; downbeat/tempo-map grid; hit editing; waveform view; streamed audio; and a **measured** old-vs-new per-lane onset F-measure (mir_eval). The coordinator builds the app; you each answer one research question with numbers.

## Established so far (do not redo)

| Fact | Value |
|---|---|
| Python env | `~/work/drumextract/.venv` (uv, Python 3.11). Run with `~/work/drumextract/.venv/bin/python`. Add packages with `cd ~/work/drumextract && uv add <pkg>` (torch index: add `--extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match`) — or, to avoid touching the shared env, a throwaway `uv venv` in your own workdir. |
| Installed | torch 2.5.1+cpu, torchaudio 2.5.1, demucs 4.0.1, librosa 0.11.0, numpy 1.26.4, fastapi 0.165, mir_eval, pretty_midi, soundfile, playwright (python; browsers not yet installed) |
| ffmpeg | n9.0.2 static (imageio-ffmpeg), symlinked as `~/.local/bin/ffmpeg` |
| Demucs speed | `htdemucs --two-stems drums -d cpu`, 30 s stereo clip, 4 threads: 36.2 s and 38.3 s wall (~1.2x realtime) after weights (80 MB) are cached in `~/.cache/torch/hub` |
| v0.2 classifier | `v02-original/engine.py::analyze(path)` → `(hits, bpm, first_beat)`; `Hit(time, lane, velocity=90)`, lanes `BD/SD/HH` only. ~1 s on a 30 s stem. Import with `sys.path.insert(0, 'v02-original')`. |
| ADTOF-pytorch | Cloned at `~/work/drumextract/data/ADTOF-pytorch` (github.com/xavriley/ADTOF-pytorch @ 85c192e). Pytorch port of ADTOF Frame_RNN, weights bundled (3.6 MB). Runs on CPU: ~5 s for a 30 s stem incl. startup. Outputs 5 classes as MIDI pitches 35 (BD), 38 (SD), 47 (toms), 42 (HH), 49 (cymbals/ride). Port has no LICENSE file; upstream ADTOF (MZehren/ADTOF) is **CC BY-NC-SA 4.0**. Not yet evaluated. |
| MDBDrums | github.com/CarlSouthall/MDBDrums: candidate eval set (23 real multitrack excerpts, full mix + drum-only + onset annotations), licence reported as CC BY-NC-SA 4.0. Not yet downloaded or checked. |
| Demo video | `input/demo-video.mp4`, 69 s, 848x474 phone shot of the Streamlit page: upload, audio element, small one-line SVG grid. Its audio is room-recorded playback, too quiet/noisy to use as test audio. |

## Paths

- Repo: `~/work/drumextract` (git; the coordinator commits — **do not run git commit yourself**).
- Investigation: `~/work/drumextract/investigation/2026-12-06-drumextract/`. Your report is `NN-<slug>.md` there; your workdir is `NN-<slug>/` next to it (scripts, small samples, plots, eval JSON). Nothing else at top level.
- Large downloads (datasets, weights, stems): `~/work/drumextract/data/<your-slug>/` (gitignored). Shared eval data from topic 01: `~/work/drumextract/data/eval/`.

## Shared evaluation interface (owned by topic 01; others use it)

- Lanes: `BD` kick, `SD` snare (incl. rimshot/side-stick), `HH` hi-hat (closed/open/pedal), `TT` all toms, `CY` crash/ride/china/splash/bell. Old classifier only has BD/SD/HH; report those three plus macro mean, and TT/CY where available.
- Dataset manifest `~/work/drumextract/data/eval/manifest.json`: list of `{"id", "mix": abs path wav, "drums": abs path wav or null, "ref": abs path json, "source", "license"}`. Ref JSON: `{"BD": [t, ...], "SD": [...], ...}` seconds.
- Harness: `~/work/drumextract/investigation/2026-12-06-drumextract/01-eval-harness/evaluate.py`, importable: `evaluate(pred: dict[str, list[float]], ref: dict[str, list[float]], window=0.05) -> {lane: {"f", "p", "r", "n_ref", "n_est"}}` (mir_eval.onset.f_measure, 50 ms window) and CLI `evaluate.py --preds <dir of <id>.json>` printing per-lane and macro tables, summed over tracks (micro: totals of TP/FP/FN) and per track.
- If you need it before 01 finishes, wait for `manifest.json` to exist (poll every few minutes) and do other parts of your topic meanwhile.

## Constraints

- 4 vCPU, 15 GB RAM, shared by all agents. **At most one heavy process at a time across all agents** (Demucs, torch inference, training, big pip builds): wrap with `flock ~/work/drumextract/.heavy.lock <cmd>`. Set `OMP_NUM_THREADS=4` and `torch.set_num_threads(4)`. Cheap test on a short clip first; full runs only for top candidates.
- No sudo, no apt. Python via `uv`. Rootless docker works if truly needed.
- Nothing leaves the box: no pushes, GitHub repos, issues, uploads, publishing. Downloading public models/datasets is fine: record every source URL, commit/version and licence in your report.
- Don't put large binaries in the investigation dir (keep it < ~5 MB per topic).
- Don't edit files outside your workdir/report except `data/<your-slug>/` (topic 01 also owns `data/eval/`).

## Output rules

- Report at the given path: question, answer up front, method (commands/scripts, rerunnable from your workdir), results tables with numbers, sources + licences, what failed and why, open questions. State what is, no diary.
- "Fine" is not a status: give numbers (F-measure, seconds, RTF, MB, dB).
- Permission to fail: "not usable, here is why" is a valid result.
- You may start up to 2 sub-subagents (Opus) for parallel parts of your topic.
- Hand-back to the coordinator: 5–10 lines with the report path, the main numbers and the recommendation.
