"""Python references for the 09 parity tests (run under the heavy lock).

    .venv/bin/python py_reference.py adtof IDS        # app transcriber on demucs_drums -> data/09-browser-adtof/py/{preds,hits}
    .venv/bin/python py_reference.py beats NAMES      # beat_this final0/small0 (File2Beats, dbn=False, as the app)
                                                      #   on data/09-browser-adtof/beats/<name>.wav -> beats/<name>.<ckpt>.json
    .venv/bin/python py_reference.py melspec NAME     # LogMelSpect of the first 30 s, after soxr -> beats/<name>.{y22,mel}.f32
"""
import json, sys, time
from pathlib import Path
import numpy as np

ROOT = Path.home() / "work/drumextract"
D = ROOT / "data/09-browser-adtof"
sys.path.insert(0, str(ROOT))
mode, names = sys.argv[1], sys.argv[2].split(",")

if mode == "adtof":
    from drumextract.transcribe import transcribe
    man = {m["id"]: m for m in json.load(open(ROOT / "data/eval/manifest.json"))}
    (D / "py/preds").mkdir(parents=True, exist_ok=True); (D / "py/hits").mkdir(exist_ok=True)
    tim = []
    for id_ in names:
        t0 = time.time(); hits = transcribe(man[id_]["demucs_drums"]); dt = time.time() - t0
        (D / "py/hits" / f"{id_}.json").write_text(json.dumps([h.to_json() for h in hits]))
        (D / "py/preds" / f"{id_}.json").write_text(json.dumps({l: [h.time for h in hits if h.lane == l] for l in ("BD", "SD", "HH", "TT", "CY")}))
        tim.append({"id": id_, "s": dt}); print(id_, len(hits), f"{dt:.1f}s", flush=True)
    (D / "py/timing.json").write_text(json.dumps(tim))
elif mode == "beats":
    import torch
    torch.set_num_threads(4)
    from beat_this.inference import File2Beats
    for ck in ("final0", "small0"):
        f2b = File2Beats(checkpoint_path=ck, device="cpu", dbn=False)
        for n in names:
            t0 = time.time(); b, db = f2b(str(D / "beats" / f"{n}.wav")); dt = time.time() - t0
            (D / "beats" / f"{n}.{ck}.json").write_text(json.dumps({"beats": [float(x) for x in b], "downbeats": [float(x) for x in db], "s": dt}))
            print(n, ck, len(b), len(db), f"{dt:.1f}s", flush=True)
elif mode == "melspec":
    import soxr, torch
    from beat_this.preprocessing import LogMelSpect, load_audio
    sig, sr = load_audio(str(D / "beats" / f"{names[0]}.wav"))
    y = soxr.resample(sig.mean(1), sr, 22050)[: 22050 * 30].astype(np.float32)
    mel = LogMelSpect()(torch.tensor(y)).numpy()
    y.tofile(D / "beats" / f"{names[0]}.y22.f32"); mel.astype(np.float32).tofile(D / "beats" / f"{names[0]}.mel.f32")
    print(mel.shape)
