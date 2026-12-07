# 09 ADTOF, beats and grid/export in the browser

Status: stopped early by the coordinator for the handover to the Mac. Everything below was measured. Anything not measured is listed under "Open".

## What works

- **ADTOF exports to ONNX** and runs in onnxruntime-web 1.31.1 WASM in headless Chromium. On one eval stem the JS port gives **the same hits as Python**: mdb_80sRock `demucs_drums`, 141/141 hits identical in time, lane and velocity.
- **Grid and exports in JS** (`grid.js`, `export.js`) give output identical to Python in all 238 test cases. That covers grid JSON, the tab, MusicXML, and raw and quantized MIDI, all byte-identical. Details are in `09-browser-adtof/grid_parity.md`.
- **`beats.js` is written but not tested.** It contains:
  - the beat_this ONNX path: log-mel front end, 1500-frame chunks with borders, the minimal postprocessor;
  - the JS fallback: onset autocorrelation tempo, DP beats, and downbeat phase from kick/snare hits.

## Measured

| Item | Value |
|---|---|
| ADTOF ONNX fp32 | 1.82 MB. Opset 17 ops: Conv, BatchNorm, MaxPool, Pad, GRU, MatMul, Sigmoid, etc. Input `spec` (1, T, **84**, 1); the filterbank has 84 bands, not 168. Output `act` (1, T, 5). T is dynamic |
| ONNX vs PyTorch activations (onnxruntime CPU, 36.9 s stem) | max abs diff 1.07e-6, mean 2.9e-8 |
| ADTOF ONNX fp16 | 0.93 MB, but **segfaults in onnxruntime CPU** (fp16 GRU). Not used: fp32 is already small |
| JS front end vs Python (node, same input) | STFT magnitude max abs diff 6.1e-5 of 276 (about 1 ulp; librosa uses scipy.fft in float32); filterbank max diff 1.5e-8; log spectrogram max diff 9.3e-7 |
| JS peak picking + velocities on Python activations | 141/141 hits identical, including velocity |
| End-to-end JS in Chromium vs Python, mdb_80sRock | 141 vs 141 hits, all identical |
| Speed, single-threaded WASM, no COOP/COEP, first run (includes session creation) | 1.95 s for 36.9 s of audio, **3.2 s per audio minute**: STFT + filterbank 0.43 s, model 1.5 s. Load average was high (other agents) |
| Grid/export parity | 238/238 identical; node timings: gridFrom 9.9 ms, MusicXML 7.4 ms for a 179 s song with 990 hits |

## Open (not run)

- **5-track parity with `evaluate.py`.** Only 1 track was run. The scripts for all 6 are ready: `run_all.sh` → `py_reference.py adtof`, `run_browser.py` (single-threaded) and `run_browser.py --coi --threads 4`. Then score with `01-eval-harness/evaluate.py --preds data/09-browser-adtof/{js_t1,py}/preds --ids ...`.
- **Threaded WASM timing** (`--coi --threads 4`).
- **beat_this ONNX export** (`export_beat_this_onnx.py`: small0 and final0, dynamic T, rotary cache off, parity in a child process). It was never run, so it is not known whether it exports. No beat_this ONNX files exist.
- **The beat comparisons:** `py_reference.py beats`, `run_beats_browser.py` (mir_eval beat/downbeat F against Python final0) and `test_beats_node.mjs` (log-mel and resampler against torchaudio/soxr).
- **`resample.js`** (windowed sinc) is untested. It is only used when the input is not 44.1 kHz.

## Files

ONNX models in `~/work/drumextract/data/09-browser-adtof/`:
- `adtof_frame_rnn.onnx`: 1,822,247 bytes. Use this one.
- `adtof_frame_rnn_fp16.onnx`: 930,631 bytes. Do not use: it crashes onnxruntime CPU.

Both were exported by
```
cd ~/work/drumextract && flock .heavy.lock env OMP_NUM_THREADS=4 .venv/bin/python -W ignore investigation/2026-12-06-drumextract/09-browser-adtof/export_adtof_onnx.py
```
This uses torch 2.5.1 with `torch.onnx.export(dynamo=False, opset 17)` and onnxconverter-common 1.16.0 for fp16, from `data/ADTOF-pytorch` @ 85c192e loaded through `drumextract.transcribe._load()`. Weights are CC BY-NC-SA 4.0.

JS modules in `investigation/2026-12-06-drumextract/09-browser-adtof/`:

| File | Status |
|---|---|
| `adtof.js` | `transcribe(mono, {ort, modelUrl, sr, thresholds, onProgress}) -> [{t, lane, vel}]`. Tested: node stage parity plus 1 track in Chromium, exact |
| `resample.js` | Used by adtof.js and beats.js. Untested |
| `beats.js` | `track(mono, sr, {ort, modelUrl} or {hits}) -> {beats, downbeats, source}`. Untested |
| `grid.js`, `export.js` | 238/238 parity |
| `wav.js` | WAV reader, for tests only |

Tests and tools: `test_frontend_node.mjs`, `dump_py_intermediates.py`, `run_browser.py`, `serve.py` (ports 8775/8776), `run_beats_browser.py` (8777), `test_beats_node.mjs`, `py_reference.py`, `run_all.sh`, `test_grid_parity.py` + `parity_run.mjs`, `grid_parity.md`.
