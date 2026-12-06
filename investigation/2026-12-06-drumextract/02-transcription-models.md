# 02 Drum transcription models on CPU

**Question.** Which automatic drum transcription (ADT) model can replace the v0.2 hand-tuned FFT classifier on this 4-vCPU box, keeping `Hit(time, lane, velocity)`?

**Answer.** ADTOF Frame_RNN via the PyTorch port (ADTOF-pytorch @ 85c192e, bundled 3.6 MB weights). On the 23 MDBDrums tracks (held out from ADTOF's training set), it scores macro F (BD/SD/HH) **0.877 on the drum-only track against 0.724 for v0.2**, and **0.803 on the full mix against 0.341 for v0.2**. It also outputs TT and CY, which v0.2 cannot. Inference RTF is about 0.02–0.05 after warm-up, so a 30 s stem takes about 1 s. The first call in a process is slower: 8.7 s for a 30 s stem. Peak RSS is about 0.8 GB for tracks of 90 s or less.

**Caveats.**
- **Licence.** The weights are CC BY-NC-SA 4.0 (non-commercial), and the port has no LICENSE file.
- **Input level.** The model is level-sensitive. A stem at −41 dBFS RMS (`data/baseline` clip30) gives near-zero activations (max BD 0.01). After peak-normalising the stem to −1 dBFS, the same clip gives max BD 0.13 and SD 0.90. On MDB, peak normalisation changes macro3 from 0.877 to 0.884, so normalise.

Adoptable sketch: `02-transcription-models/transcribe.py` (`transcribe(drums_wav) -> list[Hit]`, details below).

## Results (topic-01 harness, micro-summed over 23 MDBDrums tracks, ±50 ms)

F (P/R). TT has only 90 reference onsets, so treat it as noise.

| Input | Method | BD | SD | HH | TT | CY | macro3 | macro5 |
|---|---|---|---|---|---|---|---|---|
| drum-only | v0.2 | 0.848 (.87/.83) | 0.773 (.91/.67) | 0.550 (.66/.47) | 0 | 0 | 0.724 | 0.434 |
| drum-only | ADTOF, raw level | 0.962 (.95/.97) | 0.805 (.88/.74) | 0.864 (.89/.84) | 0.321 | 0.871 | 0.877 | 0.765 |
| drum-only | ADTOF, peak −1 dBFS | 0.971 (.96/.98) | 0.811 (.90/.74) | 0.871 (.93/.82) | 0.230 | 0.855 | **0.884** | 0.748 |
| full mix | v0.2 | 0.466 (.35/.68) | 0.494 (.46/.53) | 0.063 (.66/.03) | 0 | 0 | 0.341 | 0.205 |
| full mix | ADTOF, raw level | 0.849 (.83/.87) | 0.711 (.87/.60) | 0.850 (.91/.80) | 0.345 | 0.837 | 0.803 | 0.718 |
| full mix | ADTOF, peak −1 dBFS | 0.843 | 0.721 | 0.848 | 0.341 | 0.834 | 0.804 | 0.718 |
| **Demucs stem** | either | **not run**: topic 01's htdemucs stems for MDB did not exist yet ||||||||

- The full-mix row is not the input the app will use, but it shows the model's floor without separation. Its Demucs-stem score should fall between the full-mix and drum-only rows.
- The port's own peak picker and my madmom-faithful one (`pick.py`) agree within 0.001 F.
- Per-track scores are in `02-transcription-models/results_adtof_drums.json`. SD is weakest on jazz brush/ghost-note tracks: BebopJazz 0.36, SwingJazz 0.54, Reggae 0.61.
- **Training/test overlap.** The released weights are `Frame_RNN_adtofAll_0`. The `adtof-all` scenario in `adtof/model/dataLoader.py` trains on ADTOF-YT and ADTOF-RGW only, so MDB is not in training.

## Per-lane threshold tuning

I swept thresholds 0.04–0.60 in steps of 0.02 for each lane. The "best on all" column picks the threshold on all 23 tracks, so it is optimistic. The LOO column uses leave-one-track-out: pick the threshold on 22 tracks and score the held-out one.

| Lane | drum-only: default F | best on all | LOO | full mix: default F | best on all | LOO |
|---|---|---|---|---|---|---|
| BD | 0.962 @.22 | 0.962 @.22 | 0.957 | 0.849 | 0.849 @.22 | 0.837 |
| SD | 0.805 @.24 | 0.814 @.14 | 0.804 | 0.711 | 0.750 @.08 | 0.738 |
| HH | 0.864 @.22 | 0.866 @.18 | 0.846 | 0.850 | 0.850 @.22 | 0.846 |
| TT | 0.321 @.32 | 0.564 @.44 | 0.490 | 0.345 | 0.500 @.58 | 0.410 |
| CY | 0.871 @.30 | 0.871 @.34 | 0.864 | 0.837 | 0.841 @.34 | 0.836 |

Conclusions:
- Keep the ADTOF defaults for BD, HH and CY. Tuning does not survive leave-one-out.
- Raising TT to about 0.45 helps (LOO +0.17/+0.07), but it rests on 90 onsets.
- Lowering SD helps only on the full mix (LOO +0.027).
- Re-check SD and TT once Demucs-stem activations exist.

Sources: `tune_drums_raw.json`, `tune_mix_raw.json`.

## Velocity

ADTOF predicts no velocity. I checked whether the activation peak tracks loudness: Spearman rho between the activation peak and the lane-band level at the onset, pooled over the MDB drum tracks, is BD 0.31, SD 0.63, TT 0.06, HH 0.29, CY 0.31 (`velocity_check.py`). So the activation peak is a confidence measure, not a loudness measure.

The sketch therefore takes velocity from the lane-band STFT magnitude at the onset (max over 40 ms). It converts that to dB relative to the lane's 95th percentile in the track, which maps to MIDI 112, at 2.5 velocity steps per dB, clipped to 30–127. Bands: BD 30–150 Hz, SD 150–4000 Hz, TT 60–400 Hz, HH 6–16 kHz, CY 4–16 kHz. This is unvalidated, because MDB has no velocity ground truth.

## Adoptable sketch: `02-transcription-models/transcribe.py`

`transcribe(drums_wav, thresholds=None) -> list[Hit]`, lanes BD/SD/HH/TT/CY. It:
- loads the weights once with `weights_only=True, strict=True`; the path can be overridden with env `ADTOF_WEIGHTS`/`ADTOF_SRC`;
- caps threads with `torch.set_num_threads(DRUMEXTRACT_THREADS=4)`;
- runs the model in 60 s chunks with 5 s of context on each side, to bound memory on long tracks;
- uses madmom-equivalent peak picking;
- computes band-level velocity as described above.

**Two changes are needed before adopting it.** Both are untested.
1. Add peak normalisation to −1 dBFS after `librosa.load` (`y *= 0.891/abs(y).max()`). The current file feeds the natural level.
2. Set `THRESHOLDS["TT"]` to about 0.45.

**5-minute track: not measured.** I killed the benchmark (`longtrack_test.py`) at the coordinator's wrap-up request. It measures memory and chunked-vs-whole activation drift. Estimates:
- runtime: well under 30 s (from RTF ≤ 0.05);
- memory: the unchunked CNN's first conv output alone is about 32 ch × 30 000 frames × 168 bins × 4 B ≈ 0.65 GB, so whole-track inference would need several GB; chunking keeps it near the 0.8 GB seen for 90 s;
- chunk boundaries: whether BiGRU outputs drift there is unknown.

## Method / rerun (from `02-transcription-models/`)

- `adtof_acts.py --out DIR --gain raw|peak|rms NAME=WAV ...` caches activations (T×5 at 100 fps) under `data/02-transcription-models/acts/{drums,mix}_{raw,peak}/`. Run it under the heavy lock.
- `pick.py eval ACTS_DIR [--thr ..] [--write PREDS]` and `pick.py tune ACTS_DIR --json OUT` do peak picking, scoring and threshold tuning. They import `01-eval-harness/evaluate.py`.
- v0.2 predictions come from `../01-eval-harness/run_v02.py --input drums|mix --out preds/v02_*`. They reproduce topic 01's numbers exactly (0.724 / 0.341).
- Predictions are in `preds/{adtof_drums,adtof_mix,v02_drums,v02_mix}/`; harness JSONs are `results_*.json`.

## Survey of other candidates

A sub-agent did this; it was stopped at the wrap-up. **None of these was evaluated against MDB.** Only Vogl and dettato ran at all, on the quiet 30 s clip, without normalisation, so their outputs are not meaningful. Wrappers are `02-transcription-models/survey/run_<model>.py`; `run_all_clip30.sh` runs them under the heavy lock. Envs and downloads are in `data/02-transcription-models/{envs,dl,src,hf}`.

| Candidate | Code / weights licence | Weights | Installs | RTF on 30 s stem | Classes |
|---|---|---|---|---|---|
| dettato-drums (PyPI dettato 2.0.1, HF kobimusic/dettato-drums @ 97801f2) | Apache-2.0 / Apache-2.0 | 20 MB safetensors | yes (Py 3.12, torch) | 1.07 with the auto-router, which wrongly picked its orchestral model on the stem; `--router kit` not run | GM 27–87 + velocity |
| Vogl DAFx18 CRNN (custom madmom, ifs.tuwien.ac.at/~vogl/models/madmom-drums-dafx18.tar.gz) | BSD / CC BY-NC-SA 4.0 | 154 MB tarball | yes (Py 3.8) | 5.4 (CRNN_8), 2.6 (CRNN_3); unusable on the unnormalised stem (0 BD/SD); trained on MDB/ENST, so contaminated | 8 / 18 / 3-class |
| Magenta Onsets&Frames E-GMD (storage.googleapis.com/magentadata/models/onsets_frames_transcription/e-gmd_checkpoint.zip) | Apache-2.0 / not stated | ckpt-569400 | yes (Py 3.8, TF 2.9) | not run | 8 classes + velocity |
| Omnizart 0.6.3 drum | MIT / not stated | 31 MB release asset | yes, only after patching `setup.py` | not run | BD/SD/HH only, beat-grid quantised, so dropped |
| Original ADTOF (TF 2.15.1 pin on Py 3.11) | CC BY-NC-SA 4.0 (`setup.py` says GPLv3, which conflicts) | 5.2 MB in repo | yes | not run | same 5 as the port |
| YourMT3+ (HF mimbres/YourMT3) | GPL-3.0 on GitHub vs Apache-2.0 on HF (conflict) | 562 MB | yes | not run | multi-instrument |
| ADT_STR (pier-maker92/ADT_STR) | CC BY-SA 4.0 / not stated | 289 MB | yes | not run | 26 classes |
| madmom upstream | — | no drum model shipped (PR #326 unmerged) | — | — | — |
| MT3, MuScriptor, LarsNet, ADTLib, dafx2018_adt | not attempted: JAX install too fragile; gated / NC weights; separation only; TF1 / Py2 | | | | |

The sub-agent recommends evaluating **dettato-drums** next to ADTOF, in forced kit mode with peak normalisation. It is the only candidate with permissive code and weights licences, but it is a single-author 2026 model trained on undisclosed synthetic data. E-GMD is the second choice.

The original ADTOF (github.com/MZehren/ADTOF @ b3968fb, TF/Keras + madmom, tested on Python 3.10) is CC BY-NC-SA 4.0 for code and weights. Its preprocessing does not normalise the input either. I did not install it, because the port matches it closely (the port's README reports 88.51 vs 88.74 F on MDBDrums++).

## Sources and licences

| Item | URL / version | Licence |
|---|---|---|
| ADTOF-pytorch (code + converted weights) | github.com/xavriley/ADTOF-pytorch @ 85c192e | No LICENSE file. Derived weights inherit upstream CC BY-NC-SA 4.0. |
| ADTOF original | github.com/MZehren/ADTOF @ b3968fb332f6 (cloned to `data/02-transcription-models/ADTOF-orig-lead`) | CC BY-NC-SA 4.0 (repo LICENSE) |
| MDBDrums eval data | via topic 01 (CarlSouthall/MDBDrums @ b29e2d6) | CC BY-NC-SA 4.0 |

## Not run / open

- ADTOF and v0.2 on Demucs htdemucs stems of MDB. This is the app's real input, and the most important missing number.
- ENST items that topic 01 was adding to the manifest.
- 5-minute memory and chunk-drift test.
- Survey of Omnizart, madmom/Vogl, E-GMD Onsets&Frames, YourMT3 and others.
- Re-check of peak normalisation and TT ≈ 0.45 inside `transcribe.py` end to end.
- Improved heuristic (Q4) was not built, because a usable model exists.

## Harness notes for topic 01

No bugs found. Per-track HH F is 0.000 for tracks with very few HH reference onsets (80sRock, Beatles, FreeJazz, ModalJazz). This is expected behaviour, but it pulls down per-track macro3.
