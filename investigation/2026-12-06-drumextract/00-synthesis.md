# 00 Synthesis: DrumExtract v0.3 investigation

Entry point for the investigation of 2026-12-06. Topics 01–04 were cut short when the user asked for a running app first (PRIORITY.md). Each report lists what it did not run. Topics 08–10 (the browser pipeline for the static site) were stopped when that work moved to the user's Mac; their reports list what is open. Topic 07 was run by a helper on the user's Mac (Demucs on GPU) and supplies the full Demucs-stem evaluation.

## Reports

| # | Report | Question | Status |
|---|---|---|---|
| — | [SUBAGENT_BRIEF_common.md](SUBAGENT_BRIEF_common.md) | shared brief, measured baseline | — |
| 01 | [01-eval-harness.md](01-eval-harness.md) | annotated test data, per-lane mir_eval harness, v0.2 baseline | done; Demucs stems only for 3 items (07 supplied the rest) |
| 02 | [02-transcription-models.md](02-transcription-models.md) | CPU drum-transcription models, licences, accuracy | ADTOF measured; other models surveyed only |
| 03 | [03-beat-tracking.md](03-beat-tracking.md) | beat/downbeat/tempo map, grid maths | grid.py + tests done; tracker comparison not run |
| 04 | [04-separation.md](04-separation.md) | Demucs settings: time vs quality | partial; timings confounded by load, no SDR |
| 05 | [05-player.md](05-player.md) | one-clock Web Audio player, sync, streaming | done, prototype + Playwright tests |
| 07 | [07-mac-offload.md](07-mac-offload.md) | Demucs stems for all 87 eval tracks; v0.2 and ADTOF on mix / stem / drum-only | done |
| 08 | [08-browser-demucs.md](08-browser-demucs.md) | htdemucs two-stem in the browser (ONNX, WASM/WebGPU) | stopped at handover: export + JS DSP + WASM run work (154 s per audio min, 4 threads); browser-vs-Python SDR and WebGPU not run |
| 09 | [09-browser-adtof.md](09-browser-adtof.md) | ADTOF, beats, grid and exports in the browser | stopped at handover: ADTOF hits identical to Python on one stem; grid/export JS byte-identical in 238 cases; beat_this export and multi-track parity not run |
| 10 | [10-static-hosting.md](10-static-hosting.md) | Pages hosting: isolation, model caching, ORT files, publishing | stopped at handover: coi-serviceworker (with a first-load fix), Cache API loader, 26 browser checks pass; note: branch-built Pages needs Actions enabled |

## Decisions, with the numbers behind them

| Topic | Decision | Numbers |
|---|---|---|
| Eval data | MDB Drums (23 real songs) as headline, ENST-Drums (64 sequences) as second set; 50 ms window, micro F over all onsets | All three datasets are non-commercial (CC BY-NC-SA / BY-NC-ND): local evaluation only, never in the app or screenshots |
| Transcription | **ADTOF Frame_RNN (PyTorch port)** replaces the v0.2 FFT-ratio classifier; v0.2 kept as fallback | On the Demucs stem (the app's input), macro F BD/SD/HH: **0.85 vs 0.67** (MDB), **0.80 vs 0.60** (all 87) [07]. Full mix MDB 0.80 vs 0.34 [02, reproduced by the coordinator: 0.803]. Adds toms (F 0.38–0.42) and cymbals (0.78–0.85). ~0.5 s per audio minute on CPU. Licence: weights CC BY-NC-SA 4.0 (non-commercial) |
| Thresholds | ADTOF SD 0.24 → 0.10, TT 0.32 → 0.40 for Demucs-stem input; BD/HH/CY keep defaults | Only lanes whose F rises on both MDB and ENST were moved (`eval/tune_thresholds.py`). Shipped transcriber on Demucs stems, macro BD/SD/HH: **MDB 0.862, ENST 0.809, all 87 0.821** vs v0.2 0.666 / 0.572 / 0.597 (coordinator, `eval/results/final_*`). In-sample gain over untuned: MDB 0.858 → 0.862, ENST 0.791 → 0.809 |
| Input level | Peak-normalise the stem to −1 dBFS before ADTOF | Quiet stems give near-zero activations [02]; MDB drum-only 0.877 → 0.884, mix 0.803 → 0.804 (coordinator rerun) |
| Beats/grid | **beat_this `final0`** (MIT code and weights) on the full mix → beats + downbeats → piecewise-linear tempo map (03's `grid.py`); librosa + kick/snare phase as fallback | v0.2's librosa grid: downbeat F 0.133 on 120 GTZAN clips, tempo within 4 % on 64 % [03]. beat_this accuracy **not measured here** (one-clip smoke test only). 9.5 s for a 3-min song on the box, 0.73 GB RSS (coordinator) |
| Separation | `htdemucs`, two-stem, default shifts 1 / overlap 0.25, CLI subprocess with tqdm progress parsing | 36–38 s per 30 s clip on an idle box (baseline); 130 s for a 3-min song in the app. Two-stem does not save compute [04]. No SDR measured. `--shifts 0` gives reproducible stems [07]; not switched yet |
| Player | One `AudioContext`, every track an `AudioBufferSourceNode`; synth scheduled on the same clock | 0.000 ms drift between tracks over 175 s at 0.75x; synth vs stem lag 0.73 ms; media elements drift 0–30 ms and their pitch-preserving stretch jitters onsets ±15 ms at 0.75x [05] |
| Streaming | Stems as Ogg Opus 160 kb/s files with HTTP Range (Starlette `FileResponse`) | 5-min stem 4.3 MB Opus vs 53 MB WAV; decode ~1.9 s vs ~0.5 s; decoded memory ~110 MB per track either way [05]. Opus chosen for the SSH tunnel |
| Waveform | Computed in the browser from the decoded drum stem | 75–79 ms for 5 min [05] |

## Spot checks by the coordinator

- ADTOF on MDB full mix through the app's own `drumextract/transcribe.py` + `01-eval-harness/evaluate.py`: BD 0.848 / SD 0.711 / HH 0.850, macro 0.803. This matches 02 and 07.
- v0.2 on MDB with the same runner: mix macro 0.341, drum-only 0.724. This matches 01.
- `02-transcription-models/transcribe.py` as delivered could not load the bundled weights (wrapper dict). Found when the first app job fell back to v0.2. 07 found the same independently. Fixed in `drumextract/transcribe.py`.
- 05's follow-scroll used `svg.offsetTop`, which SVG elements do not have, so the score never auto-scrolled. Fixed in `drumextract/static/player.js`; covered by `tests/e2e_smoke.py`.

## What the app builds on

`drumextract/` (FastAPI + static frontend): `audio.py` (ffmpeg decode, Demucs subprocess with progress), `transcribe.py` (02, fixed), `grid.py` (03), `export.py` (grid settings layer, MIDI, quantized MIDI with tempo map, ASCII tab, MusicXML), `pipeline.py`, `jobs.py`, `static/player.js` (05).

## Open questions

- **BD recall on stems** stays at 0.76 (P 0.95). ENST and MDB disagree on the BD threshold (0.06 vs 0.22), so it was left at the default; a third annotated set would settle it.
- beat_this vs madmom vs librosa downbeat accuracy (03's `run_all.sh mix` is ready).
- Demucs `--shifts 0` (reproducible, same cost) and the `htdemucs_ft` drums-only sub-model ([04] idea, unmeasured).
- dettato-drums (Apache-2.0) as a permissively licensed alternative to ADTOF [02].
- Topic 06 (pattern-based gap filling) is deferred by the user.
