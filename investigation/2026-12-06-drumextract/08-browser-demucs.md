# 08 Browser Demucs (htdemucs two-stem, onnxruntime-web): stopped early at handover

## Answer up front

- **Export works.** The ONNX core has STFT/iSTFT outside the graph and uses the same contract as sevagh/demucs.onnx. Its parity with PyTorch on one 7.8 s segment is **SDR 81.9 dB drums / 89.8 dB no_drums, max abs diff 3.2e-4** on the normalised scale (drums peak 5.8). Python ORT CPU, fp32 and w16 give identical numbers.
- **Use `htdemucs_2s_w16.onnx` (90.4 MB).** The released htdemucs checkpoint is stored in fp16, so fp16 *storage* with a Cast to fp32 loses nothing. It is bit-identical to fp32 (174 MB, which is also over Pages' 100 MB file limit).
- **The JS STFT/iSTFT matches torch.** Against `HTDemucs._spec`/`_ispec`, `demucs-dsp.js` reaches max abs diff 5e-7 (spec) and 1.4e-6 (iSTFT). One segment's DSP takes about 0.6 s in node.
- **The worker runs end to end in headless Chromium** on the WASM backend: 4 threads with crossOriginIsolated (COOP/COEP served), on a 20 s clip of Delay Rock.
  - Separation took 51.5 s, or **154 s per audio minute**, about 2.6x slower than realtime. Model load (fetch plus session create) took 9.0 s.
  - Peak RSS was 2.7 GB in the largest Chromium process and 3.2 GB across all Chromium processes.
- **Not measured:**
  - browser-vs-Python SDR on whole clips (the browser stems are saved, but the Python reference was never run)
  - the single-threaded (non-COI) run
  - the eval mixes
  - WebGPU
  - the compressed model sizes

## Model files (all in `~/work/drumextract/data/08-browser-demucs/`)

| file | bytes | how made | status |
|---|---|---|---|
| `htdemucs_2s.onnx` | 174,266,996 | `flock ~/work/drumextract/.heavy.lock .venv/bin/python investigation/2026-12-06-drumextract/08-browser-demucs/export_onnx.py ~/work/drumextract/data/08-browser-demucs` (torch 2.5.1, legacy exporter, opset 17, MHA fastpath disabled) | fp32, parity verified |
| `htdemucs_2s_w16.onnx` | 90,412,406 | `.venv/bin/python 08-browser-demucs/make_variants.py data/08-browser-demucs/htdemucs_2s.onnx data/08-browser-demucs w16` | fp16 storage + Cast, identical to fp32; ran in ORT-web WASM. **Recommended.** One 98 KB folded constant stays fp32 |
| `htdemucs_2s_fp16.onnx` | 87,701,432 | `uv run --no-project --with onnxconverter-common --with onnx==1.23.2 python make_variants.py htdemucs_2s.onnx . fp16` | **Broken**: ORT refuses to load it ("Type (tensor(float16)) of output arg (/Cast_output_0) ... does not match expected type (tensor(float))"). Don't use |

The mixed-precision attempt (`make_fp16_mixed.py`: fp16 except Conv, normalisation and similar ops) was killed before it finished, so no file exists.

## Graph contract

| | name | shape | content |
|---|---|---|---|
| input | `mix` | (1, 2, 343980) f32 | one segment, track-normalised |
| input | `spec` | (1, 4, 2048, 336) f32 | CaC STFT, channels [L.re, L.im, R.re, R.im] |
| output | `spec_out` | (1, 2, 4, 2048, 336) | freq branch |
| output | `wave_out` | (1, 2, 2, 343980) | time branch |

- In both outputs the stems are [drums, bass+other+vocals].
- Per-segment mean/std normalisation is inside the graph.
- Each stem is `iSTFT(spec_out) + wave_out`.

## JS deliverables (`08-browser-demucs/`)

- `demucs-worker.js`: a module worker.
  - Input: `{cmd:'separate', left, right, sampleRate:44100, modelUrl|model, backend:'auto'|'webgpu'|'wasm', ortUrl?, wasmPaths?, numThreads?}`.
  - Progress: `{type:'progress', stage:'model'|'separate', frac}`.
  - Result: `{type:'result', drums:[L,R], no_drums:[L,R], backend, ms, msModel, numThreads, crossOriginIsolated}`.
  - Threads: `min(hardwareConcurrency, 8)` if crossOriginIsolated, otherwise 1.
  - `auto` tries WebGPU, then WASM.
  - It reproduces `--shifts 0 --overlap 0.25`: track normalisation from separate.py, the chunk plan of apply_model with `TensorChunk.padded` context and `center_trim`, and the triangular weight.
  - **`no_drums` = bass + other + vocals**, de-normalised as `3*mean`, which matches demucs/separate.py. It is not mix − drums.
- `demucs-dsp.js`: STFT, iSTFT, `plan`, `WEIGHT`, `trackStats`.
- `bench/` (`run_bench.py`, `serve.py` with `--coi`, `bench.html`): the Playwright harness. With `--channel chrome --headed --webgpu --backend webgpu` it is the starting point for the Mac WebGPU test. **The dedicated `webgpu_bench.py` was not written.**
- Parity and test scripts: `parity_onnx.py`, `tests/dsp_ref.py` + `tests/dsp_test.mjs`, `ref_python.py` (Python `--shifts 0` reference, float output) and `compare_sdr.py`.

## Open: next steps on the Mac

1. Run `ref_python.py CLIP.f32 PREFIX`, then `compare_sdr.py PREFIX www/results/demo30_coi`. The browser stems already exist in `data/08-browser-demucs/www/results/`. The target is above 40 dB.
2. Run the same comparison on two eval mixes. They are already decoded in `data/08-browser-demucs/evalclips/`; keep them out of deliverables.
3. Run without `--coi` for single-threaded timing.
4. Measure WebGPU timing and parity with the w16 model.
5. Measure the brotli and gzip sizes of `htdemucs_2s_w16.onnx`.

## Prior art

Summary from a sub-agent; repos were read at the commits shown.

- **sevagh/demucs.onnx** @ 81fa192 (MIT): the same in/out contract, opset 17, native CPU only.
- **sevagh/demucs.cpp** @ 4edae49 (MIT): the C++/WASM reference.
- **sevagh/free-music-demixer** @ c8581c4: the code is MIT, but the README calls its weights proprietary. It is archived and the site is now a cloud service.
- No GPL or AGPL code was found in these repos.
- Other MIT ORT-web WebGPU ports:
  - timcsy/demucs-web
  - monteslu/htdemucs-web-onnx: full fp16 hurts drums and bass, and fp16 normalisation gives NaN on WebGPU. About 8–22x realtime on an RX 7600.
  - StemSplit/demucs-onnx
  - webnn/stem-separator
  - bakkot/demucs-js: its weights are "personal/research use only".
- Avoid MrCitron and Acapellas (tagged CC-BY-NC).
