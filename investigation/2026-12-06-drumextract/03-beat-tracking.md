# 03 Beat, downbeat and tempo-map tracking for the score grid

Status: cut short by the coordinator. The installs, the licence checks, the v0.2 librosa baseline on 120 GTZAN clips and the grid module with its tests are done. The accuracy comparison of beat_this and madmom was not run (see "Not run").

## Answer

- **Install.** beat_this and madmom both install into a Python 3.11 / numpy 1.26 / torch 2.5.1+cpu environment. librosa is already there.
  - beat_this: `uv pip install --no-deps git+https://github.com/CPJKU/beat_this.git` plus `rotary-embedding-torch einops soxr`. Use `--no-deps`: without it, uv pulls torch 2.15 with CUDA.
  - madmom: GitHub master builds in 59 s with `--no-build-isolation` after installing `cython mido setuptools wheel`.
- **Recommendation: beat_this `final0`, no DBN.** It is the only candidate with MIT-licensed code and weights. It outputs beats and downbeats, and madmom is not needed. madmom's model files are CC BY-NC-SA 4.0. The accuracy ranking is not measured here; it rests on the beat_this paper (ISMIR 2024), which reports GTZAN as a held-out test set.
- **The v0.2 grid is weak on downbeats.** v0.2 uses librosa `beat_track` and treats the first beat as the downbeat. On 120 GTZAN full-mix clips:
  - beat F = 0.747, AMLt = 0.794
  - tempo within 4 % of the annotation on only 64 % of clips
  - downbeat F = 0.133
- **Grid:** `03-beat-tracking/grid.py`, with 9 unit tests that pass (`uvx --with "numpy<2" pytest -q test_grid.py`, or `python test_grid.py`). It builds a piecewise-linear tempo map from beats and downbeats, finds the first-bar offset automatically, quantizes hits under a varying tempo, applies manual overrides, and falls back when there are no downbeats. Design below.

## Libraries, licences, weights

| Library | Version | Code licence | Weights licence | Weights |
|---|---|---|---|---|
| beat_this | git b95c8ab (1.1.0, also on PyPI as `beat-this`) | MIT | MIT (README "License") | `https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt` (77.3 MB), `.../small0.ckpt` (8.1 MB); auto-downloaded to `~/.cache/torch/hub/checkpoints/beat_this-*.ckpt` |
| madmom | git 27f032e (0.17.dev0); PyPI 0.16.1 does not build on Py ≥ 3.10 | BSD-style | **CC BY-NC-SA 4.0** (bundled .pkl/.npz) | bundled |
| librosa | 0.11.0 | ISC | none | none |
| BeatNet | not tested | CC BY 4.0 (GitHub) | | depends on madmom and pyaudio |
| all-in-one (allin1) | not tested | MIT | | needs natten and its own Demucs; heavier |
| essentia | not tested | AGPL-3.0 | | no downbeat tracker in RhythmExtractor |

## Evaluation data

- **GTZAN-Rhythm annotations** (beats and downbeats): github.com/TempoBeatDownbeat/gtzan_tempo_beat @ fd9cafd. The repo states no licence.
- **GTZAN audio:** `https://huggingface.co/datasets/marsyas/gtzan/resolve/main/data/genres.tar.gz` (1.23 GB, sha256 b28cc067…7531). The excerpts are copyrighted, so this is for local evaluation only and must not be redistributed. Extracted under `data/03-beat-tracking/gtzan/`.
- **Clip selection:** 120 clips, 15 random clips (seed 3) from each of rock, pop, metal, disco, country, hiphop, reggae and blues (`03-beat-tracking/mix_set.txt`). A 32-clip stem subset is in `stem_set.txt`.
- **htdemucs stems:** `--two-stems drums` stems exist for 24 of the 32 clips, in `data/03-beat-tracking/stems/htdemucs/`.
- **MDBDrums (topic 01) has no beat annotations,** only drum onsets. `mdb_gridfit.py` was written to measure how far the annotated onsets sit from 16th-note cells under each grid, but it was not run.

## Results measured

Full mix, 120 GTZAN clips. Standard mir_eval settings: the first 5 s are trimmed and the window is ±70 ms.

| Method | Beat F | AMLt | Downbeat F | Tempo within 4 % | s per 30 s clip |
|---|---|---|---|---|---|
| librosa, v0.2 settings; bar 1 = first beat | 0.747 | 0.794 | 0.133 | 0.64 | 0.76 |

Single-clip smoke test on rock.00001, about 76 BPM, with downbeat annotations at 2.344, 5.525, … s. The box load average was 7 to 8 during this test (other agents), so the times are upper bounds.

| Method | Beats / downbeats found | Notes | Warm time, 30 s clip |
|---|---|---|---|
| librosa | 67 / – | double tempo; first beat 1.58 s | 0.6 s |
| madmom DBNDownBeat (3/4 and 4/4) | 75 / 19 | double tempo | 5.4 s |
| madmom DBNBeat | 37 / – | correct tempo | 4.9 s |
| beat_this final0 | 38 / 9 | correct tempo; first downbeat 2.34 s = annotated | 18.1 s (under load) |
| beat_this small0 | 76 / 19 | double tempo | 10.0 s (under load) |
| beat_this final0 + DBN | 38 / 9 | same as final0 | 18.6 s |

The beat_this time looks inflated by CPU contention, but this was not verified. The 5-minute RTF and memory numbers were not measured.

## Grid design (implemented in `grid.py`)

- **Representation.** `TempoMap` holds beat anchors `(time_s, position)`, where position is an integer beat count and position 0 is the bar-1 downbeat. It also holds a list of `Bar(index, start, beats, pickup)`. Time↔position is linear between anchors. Beyond the tracked beats the map extends at the edge tempo, so the grid covers 0 to `duration`. JSON form: `{"anchors": [[t, pos], …], "bars": [[index, start, beats, pickup], …]}`.
- **Automatic first-bar offset.** Each tracker downbeat is snapped to its nearest beat. The meter is the most common downbeat gap (2 to 7, default 4). Errors are repaired:
  - A spurious downbeat (two gaps that sum to the meter) is dropped.
  - A missed downbeat (a gap of k × meter) is split into k bars.
  - Any other gap stays as an odd bar. A 3/4 section therefore shows as bars of 3.
  - Beats before the first downbeat become a pickup bar.
- **Quantization.** `position(t) × subs` is rounded. `subs = resolution / 4`, so 8ths = 2, 16ths = 4, 32nds = 8, and triplets 12/24 give 3/6. Each subdivision splits its own beat interval evenly, so a varying tempo needs no special handling. One test shows that the median-BPM fixed grid misplaces more than 25 % of the cells on an accelerando from 100 to 140 BPM.
  - `quantize_hits` returns cells `(bar, beat, sub, lane, velocity, time, grid_time)`.
  - Two hits of one lane in the same cell merge, keeping the maximum velocity.
  - `max_error_subs` can drop flams.
- **Overrides** (`apply_overrides(auto_map, settings)`). This is cheap and never reruns the audio analysis. Keys, in the order they are applied:
  - `bpm` + `first_downbeat`: a manual fixed grid that replaces the tracked map.
  - `tempo_factor` 2 or 0.5: fixes tracker octave errors, which are common (see the smoke test). Bar 1 stays where it is.
  - `meter`: forces regular bars.
  - `phase` ±k: moves the bar lines k beats later or earlier. This is the usual fix when the downbeat is wrong.
  - `nudge`: shifts every grid time by a number of seconds.
- **Hits stay in seconds; the grid is only a view.** Hits added in the editor are stored at their cell's time.
- **No downbeats.** For librosa or beat-only output, `infer_downbeat_phase` chooses the bar phase from kick and snare hits: kick on beat 1 counts +1, snare on beat 1 counts −1, snare on beats 2 and 4 counts +0.5. With no drum hits it falls back to "first beat is the downbeat". With no beats at all it uses a constant 120 BPM grid. Its accuracy on real data was not measured (`eval_beats.py` method `+kp`).
- **Exports.** `midi_events(ppq)` returns tempo and time-signature events, one tempo per beat interval, so the quantized MIDI lines up with the audio. A unit test checks the round trip. `grid_lines(subs)` gives the bar, beat and subdivision lines for drawing.

## Not run (scripts are ready in `03-beat-tracking/`)

- beat_this (final0, small0, final0+DBN) and madmom on the 120 mix clips, plus the score-grid label accuracy for each: `run_all.sh mix`, `grid_eval.py results/*.json`.
- The comparison of mix vs. drum stem vs. drums + no_drums vs. no_drums on the stem subset. 8 more stems are needed: rerun `run_demucs.sh`, which resumes, then `run_all.sh stems`.
- Accuracy of the kick/snare phase fallback.
- RTF and peak RSS on a 5-minute file: `run_all.sh bench` runs `bench_long.py`.
- MDBDrums grid fit: `mdb_gridfit.py`.

Environment: a throwaway venv at `data/03-beat-tracking/venv`. It reuses the shared `.venv` site-packages through a `.pth` file and adds beat_this, madmom, cython and mido. Run the scripts with `data/03-beat-tracking/venv/bin/python`.

## Open questions

- Is beat_this RTF on 4 CPU cores acceptable for a 5-minute song when the box is idle? The 18 s for a 30 s clip was measured under a load average of about 8.
- Does tracking on the drum stem beat the full mix? This is unmeasured, and the scripts are ready.
