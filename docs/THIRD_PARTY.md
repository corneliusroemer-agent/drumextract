# Third-party components

| Component | Used for | Licence |
|---|---|---|
| [Demucs](https://github.com/facebookresearch/demucs) htdemucs (code and weights) | drum / rest-of-song separation (precomputed for the demo songs) | MIT |
| [ADTOF](https://github.com/MZehren/ADTOF) Frame_RNN weights, via [ADTOF-pytorch](https://github.com/xavriley/ADTOF-pytorch) @ 85c192e | drum transcription (precomputed for the demo songs) | weights CC BY-NC-SA 4.0 (non-commercial); the port has no licence file |
| [beat_this](https://github.com/CPJKU/beat_this) final0 | beat and downbeat tracking (precomputed for the demo songs) | MIT (code and weights) |
| Demo songs | see [demos/LICENSES.md](demos/LICENSES.md) | CC BY 3.0 / CC0 |

Because the ADTOF weights are non-commercial, this site must stay non-commercial while it uses them. No evaluation dataset audio (MDB Drums, ENST-Drums, IDMT) is included.
