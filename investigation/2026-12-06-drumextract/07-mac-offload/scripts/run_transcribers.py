"""Run v0.2 (box engine.analyze) and ADTOF (box transcribe.py) on every manifest track for one input.

Usage: python -I run_transcribers.py --input {mix,demucs,drums} [--ids a,b] [--adtof-device cpu|mps]
Writes results/preds/<transcriber>_<input>/<id>.json ({"BD": [...], ...}) and _timing.json there.
demucs = this Mac's htdemucs stems in data/stems_mac/htdemucs/<id>/drums.wav (all 87 tracks).
"""
import argparse, json, os, sys, time
from pathlib import Path

ROOT = Path(os.environ.get("DRUMEXTRACT_GPU_ROOT", Path(__file__).resolve().parent.parent))
BOX = "/home/agent/work/drumextract/data/"
os.environ.setdefault("ADTOF_SRC", str(ROOT / "ext/ADTOF-pytorch/src"))
os.environ.setdefault("DRUMEXTRACT_THREADS", "8")
# transcribe.py loads a bare state_dict with strict=True; upstream .pth wraps it in {"model_weights", "model_info"}
os.environ.setdefault("ADTOF_WEIGHTS", str(ROOT / "data/adtof/state_dict.pth"))
sys.path.insert(0, str(ROOT / "boxcode/v02-original"))
sys.path.insert(0, str(ROOT / "boxcode/investigation/2026-12-06-drumextract/02-transcription-models"))
import engine  # noqa: E402
import transcribe  # noqa: E402


def adtof_on_device(device):
    """Patch transcribe.activations to run the model on `device` (same chunking as the original)."""
    import numpy as np, torch
    orig = transcribe.activations
    if device == "cpu":
        return
    model, _ = transcribe._load()
    model.to(device)

    def activations(mag):
        model, proc = transcribe._load()
        spec = proc.apply_filterbank(mag).T
        T, hop, ov = len(spec), int(transcribe.CHUNK_S * transcribe.FPS), int(transcribe.OVERLAP_S * transcribe.FPS)
        out = np.zeros((T, len(transcribe.COLS)), np.float32)
        start = 0
        with torch.inference_mode():
            while start < T:
                a, b = max(0, start - ov), min(T, start + hop + ov)
                x = torch.from_numpy(np.ascontiguousarray(spec[a:b]))[None, :, :, None].to(device)
                act = model(x)[0].cpu().numpy()
                out[start:min(T, start + hop)] = act[start - a:start - a + min(hop, T - start)]
                start += hop
        return out
    transcribe.activations = activations
    transcribe._orig_activations = orig


def src_for(item, inp):
    if inp == "demucs":
        return ROOT / "data/stems_mac/htdemucs" / item["id"] / "drums.wav"
    return Path(item[inp].replace(BOX, str(ROOT / "data") + "/"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", choices=["mix", "demucs", "drums"], required=True)
    ap.add_argument("--ids")
    ap.add_argument("--adtof-device", default="cpu")
    ap.add_argument("--only", choices=["v02", "adtof"])
    ap.add_argument("--out", default=str(ROOT / "results/preds"))
    a = ap.parse_args()
    import torch
    torch.set_num_threads(8)
    adtof_on_device(a.adtof_device)
    items = json.loads((ROOT / "data/eval/manifest.json").read_text())
    if a.ids:
        want = set(a.ids.split(","))
        items = [i for i in items if i["id"] in want]
    names = [n for n in ("v02", "adtof") if a.only in (None, n)]
    outs = {n: Path(a.out) / f"{n}_{a.input}" for n in names}
    for d in outs.values():
        d.mkdir(parents=True, exist_ok=True)
    timing = {n: {} for n in names}
    for it in items:
        src = src_for(it, a.input)
        if "v02" in names:
            t0 = time.perf_counter()
            hits, _, _ = engine.analyze(src)
            timing["v02"][it["id"]] = round(time.perf_counter() - t0, 3)
            pred = {"BD": [], "SD": [], "HH": []}
            for h in hits:
                pred.setdefault(h.lane, []).append(h.time)
            (outs["v02"] / f"{it['id']}.json").write_text(json.dumps(pred))
        if "adtof" in names:
            t0 = time.perf_counter()
            hs = transcribe.transcribe(src)
            timing["adtof"][it["id"]] = round(time.perf_counter() - t0, 3)
            d = {l: [h.time for h in hs if h.lane == l] for l in ("BD", "SD", "HH", "TT", "CY")}
            (outs["adtof"] / f"{it['id']}.json").write_text(json.dumps(d))
        print(it["id"], {n: timing[n][it["id"]] for n in names}, flush=True)
    for n in names:
        (outs[n] / "_timing.json").write_text(json.dumps(timing[n], indent=1))


if __name__ == "__main__":
    main()
