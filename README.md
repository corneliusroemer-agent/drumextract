# DrumExtract 0.3

Local web app: upload a song, get the drum stem (Demucs), a kick/snare/hi-hat/tom/cymbal transcription (ADTOF), and a score that follows the music. The player plays the drum stem with the rest of the song quietly underneath (−18 dB), the original mix, and a synthesized playback of the transcription, all on one Web Audio clock. You can edit the hits and export MIDI, ASCII tab and MusicXML.

## Run

```bash
./setup.sh          # once: uv env (Python 3.11, CPU torch), ffmpeg link, ADTOF weights, model downloads
./run.sh            # serves http://127.0.0.1:8765
```

From your laptop: `ssh -L 8765:127.0.0.1:8765 <box>`, then open http://localhost:8765.

Needs `uv` and `git`; no sudo. ffmpeg comes from `imageio-ffmpeg`. The first `setup.sh` downloads about 1 GB (torch CPU wheels, Demucs htdemucs 80 MB, beat_this final0 77 MB, ADTOF 3.6 MB). Jobs are stored under `jobs/<id>/` (override with `DRUMEXTRACT_JOBS`); port and host via `DRUMEXTRACT_PORT` / `DRUMEXTRACT_HOST`.

On this box the server runs in tmux: `tmux attach -t main`, window `drumextract-server`; log in `data/server.log`.

## Use

1. Upload an audio file (mp3, wav, flac, m4a, ogg, opus, aac, mp4, webm). A job is queued. Jobs run one at a time, with a progress bar per stage. A 3-minute song takes about 2.5–5 minutes on 4 CPU cores, mostly Demucs.
2. Open the finished job:
   - **Mixer:** a Drums card with one Drums volume and an equal-power crossfader A: Drum stem ↔ B: Transcription; the A/B button or the T key flips instantly between the two, and "Hearing: …" shows which is audible. Rest of song (−18 dB) and Original (muted; loaded on first unmute) have their own volume and mute. Speed is 0.5–1.25x and keeps every track in sync; pitch changes with speed, as on tape.
   - **Score:** lanes CY/HH/TT/SD/BD on a grid from the tempo map, with the drum-stem waveform under each row. The highlighted cell follows the audio clock. Click a lane cell to add or remove a hit; edits are saved and the synth plays them. Click the bar numbers or the waveform to seek. Space toggles play/pause.
   - **Grid:** tempo map from tracked beats, or a fixed BPM with a manual position for bar 1. Further controls: tempo ×½/×2, beats per bar, bar lines ±1 beat, nudge, and cells of 1/8 to 1/32 including triplets. "Auto" restores the analysed grid. Changing the grid never restarts playback or reruns analysis.
   - **Exports** (they include your edits): MIDI at the audio's own timing, quantized MIDI with the tempo map as tempo events, ASCII tab, MusicXML (percussion staff, opens in MuseScore), and the drum stem.
3. `Reset edits` restores the automatic transcription.

`.venv/bin/python -m drumextract.reanalyze [job ...]` reruns transcription and beat tracking on finished jobs without Demucs. It keeps hit edits and grid settings unless `--reset-edits` / `--reset-settings` is given.

## Tests and evaluation

```bash
.venv/bin/python -m pytest -q tests/test_grid.py
./setup.sh --browser                                   # once: headless Chromium + libs
.venv/bin/python tests/e2e_smoke.py                    # against the running server, first finished job
.venv/bin/python tests/e2e_upload.py                   # uploads a 20 s excerpt through the UI, then deletes it
.venv/bin/python eval/run_app_transcriber.py --model adtof --input demucs_drums --out data/evalpreds/x
.venv/bin/python investigation/2026-12-06-drumextract/01-eval-harness/evaluate.py --preds data/evalpreds/x
```

The evaluation data (MDB Drums, ENST-Drums) is non-commercial and lives in `data/eval/` (not in git). `investigation/2026-12-06-drumextract/01-eval-harness.md` explains how to rebuild it. Results: [REPORT.md](REPORT.md).

## Layout

| Path | What |
|---|---|
| `drumextract/server.py` | FastAPI: jobs, results, hit edits, settings, Range-streamed audio, exports |
| `drumextract/jobs.py` | on-disk job store, one worker thread, requeue after restart |
| `drumextract/pipeline.py` | decode → Demucs → ADTOF → beat_this → Opus encode |
| `drumextract/audio.py` | ffmpeg decode, Demucs subprocess with progress |
| `drumextract/transcribe.py` | ADTOF Frame_RNN (PyTorch port) → `Hit(time, lane, velocity)` |
| `drumextract/legacy.py` | the v0.2 classifier (fallback and baseline) |
| `drumextract/grid.py`, `export.py` | tempo map, grid overrides, quantization, MIDI/tab/MusicXML |
| `drumextract/static/` | `index.html`, `app.js` (shell), `player.js` (AudioEngine, Synth, Score, Waveform) |
| `investigation/2026-12-06-drumextract/` | research reports, starting at `00-synthesis.md` |
| `v02-original/` | the Streamlit prototype this replaces |

## Licence

The code is MIT-licensed (see `LICENSE`). Model weights, demo music and `v02-original/` are excluded and carry their own terms, listed below and in `LICENSE`.

## Licences of models

- Demucs: MIT.
- beat_this: MIT, code and weights.
- **ADTOF weights: CC BY-NC-SA 4.0, non-commercial use only.** The PyTorch port has no licence file of its own.

The demo song in the job list is "Delay Rock" by Kevin MacLeod (incompetech.com), CC BY 3.0, via Wikimedia Commons.
