# Third-party components

DrumExtract's static site runs entirely in your browser. These are the components it ships or downloads, with their licences.

| Component | Version | Used for | Licence | Shipped as |
|---|---|---|---|---|
| [Demucs](https://github.com/facebookresearch/demucs) htdemucs (code and weights) | v4, `htdemucs` | separating the drum stem from the rest of the song | MIT | ONNX conversion of the weights (`models/`), STFT/iSTFT in JS |
| [ADTOF](https://github.com/MZehren/ADTOF) Frame_RNN weights, via [ADTOF-pytorch](https://github.com/xavriley/ADTOF-pytorch) @ 85c192e | | drum transcription (BD, SD, HH, TT, CY) | **CC BY-NC-SA 4.0** (the whole ADTOF repo, code and weights; ADTOF-pytorch has no licence file) | ONNX conversion of the weights, licensed CC BY-NC-SA 4.0 as an adaptation |
| [beat_this](https://github.com/CPJKU/beat_this) | `final0` / `small0` | beat and downbeat tracking | MIT (code and weights) | ONNX conversion or precomputed beats |
| [madmom](https://github.com/CPJKU/madmom) peak picking (logic re-implemented) | | onset peak picking for ADTOF | source code BSD-2-Clause; madmom's models are CC BY-NC-SA 4.0 and are not used | JS re-implementation |
| [ONNX Runtime Web](https://github.com/microsoft/onnxruntime) | onnxruntime-web 1.31.1 | running the models (WebGPU, WASM) | MIT | `vendor/ort/` |
| [coi-serviceworker](https://github.com/gzuidhof/coi-serviceworker) | 0.1.7 (commit 7b1d2a0) | cross-origin isolation on GitHub Pages (enables multi-threaded WASM) | MIT | `coi-serviceworker.js` |
| [demucs.onnx](https://github.com/sevagh/demucs.onnx) / [free-music-demixer](https://github.com/sevagh/free-music-demixer) | (only if code is reused; topic 08) | ONNX export of htdemucs, STFT outside the graph | MIT | |
| Demo songs | | demo tracks with precomputed stems and transcriptions | CC BY 3.0 (Kevin MacLeod) / CC0 (Loyalty Freak Music); see [demos/LICENSES.md](demos/LICENSES.md) | Opus files + JSON |

**Non-commercial.** Because the ADTOF weights are CC BY-NC-SA 4.0, this site must stay non-commercial while it uses them, and the converted ADTOF model file is distributed under CC BY-NC-SA 4.0 with attribution to Mickaël Zehren et al. (ADTOF). The rest of the code is under the repo's own licence.

**Not included.** No evaluation dataset audio (MDB Drums, ENST-Drums, IDMT-SMT-Drums) is in this site: those datasets are non-commercial or no-derivatives.

Attribution for the CC BY tracks, as requested by the artist: "<title>" Kevin MacLeod (incompetech.com), licensed under Creative Commons: By Attribution 3.0, http://creativecommons.org/licenses/by/3.0/
