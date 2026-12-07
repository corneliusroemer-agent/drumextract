# Third-party components

| Component | Used for | Licence |
|---|---|---|
| [Demucs](https://github.com/facebookresearch/demucs) htdemucs (code and weights) | drum / rest-of-song separation (precomputed for the demo songs; `models/htdemucs_2s_w16.onnx`, an ONNX export with STFT/iSTFT in `proc/demucs-dsp.js`, for your own songs) | MIT |
| [ADTOF](https://github.com/MZehren/ADTOF) Frame_RNN weights, via [ADTOF-pytorch](https://github.com/xavriley/ADTOF-pytorch) @ 85c192e | drum transcription (precomputed for the demo songs; `models/adtof_frame_rnn.onnx`, an ONNX export, for your own songs — this file is an adaptation and is itself CC BY-NC-SA 4.0) | weights CC BY-NC-SA 4.0 (non-commercial); the port has no licence file |
| [beat_this](https://github.com/CPJKU/beat_this) final0 | beat and downbeat tracking (precomputed for the demo songs; your own songs use an onset-autocorrelation tracker written for this site) | MIT (code and weights) |
| [ONNX Runtime Web](https://github.com/microsoft/onnxruntime) 1.31.1 (`vendor/ort/`) | running the models (WebGPU, WASM) | MIT |
| [Signalsmith Stretch](https://signalsmith-audio.co.uk/code/stretch/) 1.3.2, npm `signalsmith-stretch` (`vendor/signalsmith-stretch/`) | time-stretching at speeds other than 1× in Keep pitch mode (WASM AudioWorklet). Patched: `schedule()` keeps earlier future changes, and an idle node skips processing | MIT (`vendor/signalsmith-stretch/LICENSE.txt`) |
| [coi-serviceworker](https://github.com/gzuidhof/coi-serviceworker) 0.1.7 | cross-origin isolation on GitHub Pages (threaded WASM) | MIT (`coi-serviceworker.LICENSE`) |
| Demo songs | see [demos/LICENSES.md](demos/LICENSES.md) | CC BY 3.0 / CC0 |

Because the ADTOF weights are non-commercial, this site must stay non-commercial while it uses them. No evaluation dataset audio (MDB Drums, ENST-Drums, IDMT) is included.
