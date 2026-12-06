"""Beat/downbeat trackers behind one interface: track(method, y, sr) -> (beats, downbeats) in seconds.

y is mono float32. Methods:
  librosa      v0.2 settings (22.05 kHz, hop 128, beat_track); downbeats = every 4th beat from the first (v0.2 assumption)
  madmom       RNNDownBeatProcessor + DBNDownBeatTrackingProcessor(beats_per_bar=[3, 4], fps=100)
  madmom_beat  RNNBeatProcessor + DBNBeatTrackingProcessor (beats only; downbeats = every 4th beat)
  bt_final0    beat_this final0, minimal postprocessing (no DBN)
  bt_small0    beat_this small0, minimal postprocessing
  bt_final0_dbn beat_this final0 + madmom DBN postprocessing
"""
import numpy as np

_cache = {}


def _bt(name, dbn):
    key = ("bt", name, dbn)
    if key not in _cache:
        from beat_this.inference import Audio2Beats
        _cache[key] = Audio2Beats(checkpoint_path=name, device="cpu", dbn=dbn)
    return _cache[key]


def track(method, y, sr):
    y = np.asarray(y, dtype=np.float32)
    if method == "librosa":
        import librosa
        y22 = librosa.resample(y, orig_sr=sr, target_sr=22050) if sr != 22050 else y
        hop = 128
        onset = librosa.onset.onset_strength(y=y22, sr=22050, hop_length=hop)
        _, frames = librosa.beat.beat_track(onset_envelope=onset, sr=22050, hop_length=hop)
        beats = librosa.frames_to_time(frames, sr=22050, hop_length=hop)
        return beats, beats[::4]
    if method in ("madmom", "madmom_beat"):
        import librosa
        from madmom.audio.signal import Signal
        y44 = librosa.resample(y, orig_sr=sr, target_sr=44100) if sr != 44100 else y
        sig = Signal(y44, sample_rate=44100)
        if method == "madmom":
            from madmom.features.downbeats import RNNDownBeatProcessor, DBNDownBeatTrackingProcessor
            if "mm_db" not in _cache:
                _cache["mm_db"] = (RNNDownBeatProcessor(),
                                   DBNDownBeatTrackingProcessor(beats_per_bar=[3, 4], fps=100))
            rnn, dbn = _cache["mm_db"]
            out = dbn(rnn(sig))
            if len(out) == 0:
                return np.array([]), np.array([])
            return out[:, 0], out[out[:, 1] == 1, 0]
        from madmom.features.beats import RNNBeatProcessor, DBNBeatTrackingProcessor
        if "mm_b" not in _cache:
            _cache["mm_b"] = (RNNBeatProcessor(), DBNBeatTrackingProcessor(fps=100))
        rnn, dbn = _cache["mm_b"]
        beats = dbn(rnn(sig))
        return beats, beats[::4]
    if method.startswith("bt_"):
        parts = method[3:].split("_")
        b, d = _bt(parts[0], dbn=("dbn" in parts))(y, sr)
        return np.asarray(b), np.asarray(d)
    raise ValueError(method)
