# DrumExtract: from Streamlit prototype to a web app

You are working in `~/work/drumextract` on the agent box (Debian 13, 4 vCPU, 15 GB RAM, no GPU, no sudo). Work autonomously until done; nobody is watching live.

## Inputs

- `v02-original/`: the current prototype (Streamlit). `README.md` there explains it: Demucs `htdemucs --two-stems drums` separation, librosa beat/onset detection, a hand-tuned spectral kick/snare/hi-hat classifier, a fixed-tempo 4/4 grid, ASCII tab + MIDI export, and an SVG score player that follows the audio clock.
- `input/demo-video.mp4` (69 s): a phone recording of the user running v0.2 on a laptop. Extract frames and the audio track (ffmpeg) to see the current UX and what it sounds like.

## Goals

1. **A real web app instead of Streamlit.** Python backend (e.g. FastAPI) that accepts an upload, runs separation + transcription as a background job with progress reporting, and stores results per job; a browser frontend (plain HTML/JS or a light framework, no CDN needed at runtime) to upload, watch progress, and open the result. Settings changes (BPM, bar offset, grid) must not reset playback or rerun separation.
2. **Verification overlay: the actual music, quiet, under the drums.** Demucs two-stem mode already produces `no_drums.wav` next to `drums.wav`: keep both. In the player, play the drum stem with the rest of the song mixed in low (default about -18 dB, i.e. clearly in the background) so the user can check that the drum line and the transcription line up with the song. Use the Web Audio API with one clock for all tracks. Give each track its own volume and mute: drum stem, rest-of-song, original mix, and a **synthesized playback of the transcription** (short kick/snare/hi-hat sounds generated in the browser or rendered server-side) so transcription errors are audible. The score highlight stays locked to that clock; speed changes keep sync.
3. **Make it better.** Your judgement, in rough priority order:
   - Better transcription than the hand-tuned FFT thresholds. Survey what can run on CPU here (e.g. a trained automatic drum transcription model such as ADTOF, Omnizart drums, or similar; check licences and that weights are downloadable) and adopt the best that works, keeping the `Hit` interface. If none is usable, improve the heuristic classifier (per-band onset detection on the drum stem, adaptive thresholds, velocity from onset strength) and say so.
   - Better timing grid: downbeat tracking (e.g. madmom or beat_this if they install), a tempo map rather than one fixed BPM, automatic first-bar offset with manual override.
   - Hit editing in the score (click a cell to add/remove a hit per lane), with exports (MIDI, ASCII tab, ideally MusicXML) reflecting the edits.
   - Waveform/spectrogram view of the drum stem under the score, to check hits visually.
   - Long tracks: stream audio from the server (no base64 embedding).
4. **Evaluate.** Get a few legally redistributable test songs with drums (e.g. MUSDB18 7-second sample clips, Creative Commons tracks, or the ENST/IDMT drum datasets if downloadable with annotations) and measure onset F-measure per lane (mir_eval) for the old classifier vs. yours. Report the numbers; don't claim accuracy you have not measured.

## Constraints

- No sudo. ffmpeg is not installed: get a static build into `~/.local/bin` or use `imageio-ffmpeg`. Use `uv` for the Python environment (pin a Python that Demucs/torch support).
- CPU only. Keep the 4 cores usable: Demucs on one song should finish in minutes, not hours.
- Bind the server to `127.0.0.1` (the user will reach it with an SSH port forward). Pick port 8765.
- Commit to the local git repo in small, meaningful commits. Do **not** push anywhere, create GitHub repos, or publish anything.
- Test the frontend in a headless browser (Playwright/Chromium via uv or npx) end to end: upload a test song, wait for the job, play, check the highlight moves and the mixer works. Save a few screenshots in `screenshots/`.

## Deliverables

- The app in this directory, runnable with one command documented in `README.md` (and a `just`/`make` target or a script if useful).
- Leave the server running in a tmux window named `drumextract-server` at the end, with one processed demo song already in its job list.
- `REPORT.md`: what the app does now, how to run it, the evaluation numbers (old vs new), and known limitations. State what is; no development diary.
