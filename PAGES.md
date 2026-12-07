# Next phase: a static, fully client-side version for GitHub Pages

The user wants to share DrumExtract publicly (Show HN). Build a version that runs entirely in the visitor's browser and is hosted as static files on GitHub Pages: no server, no uploads. "Your audio never leaves your browser" is part of the pitch. Keep the FastAPI app working; the static site is a second front end that shares the player code.

## Requirements

1. **Static site** in `site/`, with a build into `docs/` so GitHub Pages can serve it from a branch's `/docs` folder. No GitHub Actions: the user keeps Actions disabled on their repos. Relative paths only, so it works under `https://<user>.github.io/<repo>/`.
2. **In-browser pipeline** in a Web Worker, with progress reporting:
   - **Demucs htdemucs two-stem.** Use ONNX Runtime Web with the WebGPU execution provider, and WASM (SIMD, threads when available) as the fallback. Pick a backend at runtime and show which one is in use.
     - htdemucs's STFT/iSTFT usually has to sit outside the ONNX graph. Look at prior art first (sevagh's demucs.onnx / demucs.cpp and Free Music Demixer) and reuse what is licence-compatible.
     - Consider fp16 weights to halve the download.
   - **ADTOF** (3.6 MB) via onnxruntime-web WASM, with the same thresholds and peak normalisation as the Python app (SD 0.10, TT 0.40, stem at −1 dBFS).
   - **Beat/downbeat tracking:** beat_this as ONNX if it exports cleanly and is small. Otherwise use a JS fallback (onset autocorrelation for tempo plus the manual phase/nudge controls).
3. **Model hosting.** GitHub Pages limits files to 100 MB and sites to about 1 GB, and serves no custom headers.
   - Either ship the weights in `docs/models/`, or load them from a Hugging Face model repo, which has CORS. Make it configurable.
   - Cache the weights in the Cache API so a return visit doesn't download them again.
   - Show the download size before the first run.
4. **SharedArrayBuffer without headers.** GitHub Pages can't send COOP/COEP. Use the coi-serviceworker approach for cross-origin isolation, and fall back cleanly to single-threaded WASM when isolation fails.
5. **Demo tracks, ready to play with no processing.** 3–5 redistributable songs with drums (Kevin MacLeod CC BY, Free Music Archive CC BY / CC0). Record each track's licence and attribution in `site/demos/LICENSES.md` and on the page.
   - Precompute stems and transcription with the Python pipeline, and ship small Opus files plus hits/grid JSON.
   - "Delay Rock" is the first one.
   - No copyrighted tracks: not the user's starly upload.
6. **The player:** the current 4-track Web Audio player with the new Drums volume, the stem↔transcription crossfader and A/B on T, hit editing, waveform, and exports (MIDI, quantized MIDI, ASCII tab, MusicXML). Edits persist in IndexedDB per file hash.
7. **Honest UX:**
   - backend in use (WebGPU or WASM) and an estimated processing time
   - memory warnings for long tracks
   - a desktop-recommended note (on mobile, offer the demo tracks only)
   - "nothing is uploaded", stated where users choose a file
8. **Parity check.** The browser pipeline must match Python.
   - On about 5 eval tracks, run the static build headless (Chromium via Playwright, WASM backend; the box has no GPU) and compare hits to the Python app's output with the existing evaluate.py. Target: F within 0.01 of Python.
   - Record WASM timings per minute of audio.
   - Add a script that can run the same test with WebGPU on the user's Mac.
9. **Licences.**
   - Demucs code and weights are MIT.
   - ADTOF weights are CC BY-NC-SA 4.0. Put that in the README and the site footer: the site must stay non-commercial while it uses them.
   - List every third-party component and its licence in `site/THIRD_PARTY.md`.
   - Don't redistribute any eval dataset audio (MDB, ENST, IDMT are all non-commercial or no-derivatives).

## Process

- Same investigation layout. Add topics 08 (browser Demucs: export, backends, speed, parity), 09 (ADTOF and beats in the browser) and 10 (static hosting: headers, model hosting, caching). Run them as parallel Opus subagents where they are independent, and give each the usual brief.
- **Ship visible steps.**
  1. First, a static build that plays the precomputed demo tracks. Serve it locally on the box at 127.0.0.1:8766, e.g. `python -m http.server` from `docs/`, which mimics Pages with no special headers. The user will reach it through an SSH tunnel.
  2. Then add in-browser processing.

  Add a line to STATUS.md after each step.
- **Do not create GitHub repos, push or publish anything.** The user reviews first and pushes themselves, and Actions must be disabled before the first push. Prepare `docs/` and a short `PUBLISHING.md` with the exact steps: create the repo, disable Actions, push, and enable Pages from `/docs`.
- **Open decisions for the user** go at the top of `PUBLISHING.md`:
  - project name and repo name
  - code licence (MIT suggested)
  - acceptance of the ADTOF non-commercial constraint
  - which demo tracks to use
