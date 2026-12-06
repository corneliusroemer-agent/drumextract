# DrumExtract 0.3: report

## What the app does

DrumExtract is a FastAPI server with a plain HTML/JS frontend: no build step, no CDN. It replaces the v0.2 Streamlit prototype. It listens on 127.0.0.1:8765 and starts with `./run.sh` after a one-time `./setup.sh` (see [README.md](README.md)).

- **Jobs.**
  - Uploads become background jobs, stored under `jobs/<id>/`, and a single worker runs them one at a time.
  - Each job runs: ffmpeg decode → Demucs `htdemucs --two-stems drums` → ADTOF transcription → beat_this beats and downbeats → Ogg Opus encode of the three stems for streaming.
  - Progress is reported per stage; the Demucs share comes from its own progress output. The job list and the progress view poll it.
  - Queued or interrupted jobs are requeued after a server restart.
  - `drums.wav` and `no_drums.wav` are both kept.
- **Player.**
  - One Web Audio `AudioContext` drives four tracks: the drum stem (0 dB), the rest of the song (−18 dB), the original mix (muted by default, fetched on first unmute) and a synthesized transcription. The synth's kick/snare/hi-hat/tom/cymbal voices are generated in the browser and scheduled on the same clock.
  - Each track has its own volume and mute. Speed is 0.5–1.25x.
  - The score highlight and playhead are computed from that one clock.
  - Audio is streamed over HTTP with Range support; nothing is base64-embedded.
- **Transcription.** ADTOF Frame_RNN, the PyTorch port, replaces the hand-tuned FFT classifier and keeps the `Hit(time, lane, velocity)` interface.
  - Lanes are BD, SD, HH, TT (toms) and CY (crash/ride).
  - Velocity is the lane-band level at the onset relative to the track.
  - The stem is peak-normalised before inference, and the SD and TT thresholds are tuned for Demucs stems (below).
  - The v0.2 classifier is kept as a fallback.
- **Grid.**
  - beat_this `final0` finds beats and downbeats on the full mix. They become a piecewise-linear tempo map, so bar 1 is placed automatically and the grid follows tempo drift.
  - Manual overrides: fixed BPM plus the time of bar 1, tempo ×½/×2, beats per bar, bar lines ±1 beat, nudge, and cells of 1/8–1/32 including triplets.
  - Grid changes re-render the score only. Playback is not restarted and nothing is reanalysed.
- **Editing and exports.**
  - Click a lane cell to add or remove a hit; the edit is saved to the server and the synth plays it.
  - Exports use the edited hits: MIDI at the audio's own timing, quantized MIDI with the tempo map as MIDI tempo events, ASCII tab, MusicXML 4.0 (percussion staff), and the drum stem.
- **Waveform.** The drum stem's waveform is drawn under every score row on the same time axis as the cells.

Example timings on this box (4 vCPU):

| Input | Total | Demucs | Other stages |
|---|---|---|---|
| 2:59 song | 161 s | 130 s | ADTOF 9 s, beat_this 10 s |
| 20 s excerpt, through the UI | 32 s | | |
| 2:53 song | 306 s | 283 s | |

The 2:53 run shared the CPU with evaluation runs, so it is slower than the box normally manages.

## Evaluation: old vs new

Onset F-measure per lane, with mir_eval (±50 ms) and micro-averaging (TP/FP/FN summed over tracks), using the harness in `investigation/2026-12-06-drumextract/01-eval-harness/evaluate.py`.

- **Data:** 23 MDB Drums songs (real recordings) and 64 ENST-Drums sequences (drums plus accompaniment, summed). Both have full mixes and five-lane annotations, and both are non-commercial licensed, so they were used for local evaluation only.
- **Input:** the htdemucs drum stem of each mix, as in the app. The stems were made on the user's Mac with the same model and settings (topic 07).
- **Transcribers:** "new" is `drumextract/transcribe.py` as shipped; "old" is the v0.2 classifier (`drumextract/legacy.py`, unchanged). v0.2 has no tom or cymbal output.

| Set | Transcriber | BD | SD | HH | TT | CY | Macro BD/SD/HH |
|---|---|---|---|---|---|---|---|
| MDB (23) | v0.2 | 0.769 | 0.692 | 0.537 | — | — | 0.666 |
| MDB (23) | **0.3** | **0.932** | **0.790** | **0.864** | 0.485 | 0.844 | **0.862** |
| ENST (64) | v0.2 | 0.707 | 0.551 | 0.459 | — | — | 0.572 |
| ENST (64) | **0.3** | **0.825** | **0.769** | **0.834** | 0.402 | 0.757 | **0.809** |
| All 87 | v0.2 | 0.720 | 0.592 | 0.478 | — | — | 0.597 |
| All 87 | **0.3** | **0.848** | **0.775** | **0.840** | 0.414 | 0.785 | **0.821** |

Precision and recall for 0.3 on all 87: BD 0.95 / 0.76, SD 0.90 / 0.68, HH 0.84 / 0.84, TT 0.58 / 0.32, CY 0.87 / 0.71. Missed hits (recall) are the main remaining error for BD, SD and TT.

Input matters for both transcribers. On MDB, macro BD/SD/HH:

| Input | v0.2 | 0.3 (ADTOF; mix and drum-only rows with default thresholds) | Source |
|---|---|---|---|
| Full mix | 0.341 | 0.804 | rerun |
| Demucs stem | 0.666 | 0.862 | table above |
| Ground-truth drum-only track | 0.724 | 0.884 | rerun |

Separation recovers most of the gap between the full mix and clean drums. Topic 07 gives the same picture on all 87 tracks.

**Threshold tuning, and how far to trust it.** On stems, ADTOF's default peak-picking thresholds were high-precision and low-recall. A sweep (`eval/tune_thresholds.py`, results in `eval/results/thresholds_demucs.json`) tuned on one dataset and tested on the other:

- BD: the two datasets disagree on the best threshold (ENST prefers 0.06, MDB 0.22–0.24), so BD stays at 0.22.
- SD: the threshold moved from 0.24 to 0.10, because both datasets gain.
- TT: the threshold moved from 0.32 to 0.40, the peak on both datasets.
- HH and CY keep the defaults.

The chosen values were picked from curves that include the data they are reported on. The tuned-on-one, tested-on-the-other splits show the direction of each change holds, but the size of the gain is in-sample. Against untuned ADTOF on the same stems, macro BD/SD/HH rises 0.858 → 0.862 on MDB and 0.791 → 0.809 on ENST, almost all of it from SD.

Not measured: grid and downbeat accuracy of beat_this against v0.2's librosa grid (no annotated data was run; one smoke-test clip only), separation quality (SDR), and accuracy on music outside rock, pop and jazz drum kits.

How these were produced is in the [investigation synthesis](investigation/2026-12-06-drumextract/00-synthesis.md), which links the reports of each topic (data, models, beats, separation, player, Mac offload).

## Tests

| Test | What it covers | Result |
|---|---|---|
| `tests/test_grid.py` | tempo map, downbeat repair, 3/4, triplets, overrides, MIDI tempo events | 9 pass |
| `tests/e2e_smoke.py` | headless Chromium against the running server, 17 checks (list below) | all pass |
| `tests/e2e_upload.py` | upload through the UI → progress view → job finishes → player plays → delete the job | pass |

`e2e_smoke.py` checks:
- the playhead advances with the audio clock, and the highlighted cell advances;
- the default mix is 0 / −18 dB / muted;
- mute silences the bus, unmuting the original loads it, and the fader works;
- adding a hit is saved on the server and changes the tab export;
- all four exports return files;
- the bar shift moves the bar lines, and a grid change does not stop playback;
- 0.75x runs at 0.75 s per second;
- follow-scroll keeps the current row visible;
- no page errors.

Screenshots are in `screenshots/`.

## Known limitations

- **Licence:** the ADTOF weights are CC BY-NC-SA 4.0, so the transcription is for non-commercial use. The ADTOF-pytorch port has no licence file. dettato-drums (Apache-2.0) is the permissive candidate, but it is not evaluated yet (topic 02).
- **Speed:** Demucs on 4 CPU cores runs at about 0.7–1.2x real time, so a 5-minute song takes about 4–7 minutes. Only one job runs at a time.
- **Toms are weak** (F about 0.4), and hi-hat open/closed and crash/ride are not distinguished. Ghost notes and flams are often missed or merged.
- **Downbeats can still be wrong.** beat_this was not evaluated here. When it fails, the bar-line ±1 beat, tempo ×½/×2 and fixed-BPM controls fix the grid by hand.
- **Player:**
  - Speed changes shift pitch, because AudioBufferSourceNode changes pitch with rate; that was chosen for sample-accurate sync.
  - Each track is fully decoded in the browser, about 110 MB per 5-minute track, and two to three tracks are loaded.
  - There is no spectrogram view, only a waveform.
- **Score:** a lane grid, not engraved notation. The MusicXML export writes every grid cell as its own note or rest, with no beaming and no merged rests, so it needs tidying in a notation editor.
- **Stems are not bit-reproducible:** Demucs' default `--shifts 1` applies a random offset. `--shifts 0` would make them reproducible at the same cost, but it has not been switched on.
- **Edits:** hit edits store time, lane and velocity. Whether a hit was added by hand is not kept after a reload.
- **Security:** the server is meant for 127.0.0.1 behind an SSH tunnel. It has no authentication and no upload size limit.
