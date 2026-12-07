"""Tables from tools/perf/run_matrix.py output.

    .venv/bin/python tools/perf/summarise.py tmp/perf/before tmp/perf/after [...]   # markdown on stdout

Per run: wall time per stage, Demucs ms per segment (first = includes shader compile / warm-up),
peak footprint (total, renderer, GPU process), footprint after the job (idle, player open), after a
second song, and the measureUserAgentSpecificMemory breakdown (worker vs page JS, incl. WASM memories).
"""
import json, statistics, sys
from pathlib import Path

ORDER_B = {"webgpu": 0, "wasm": 1, "wasm1": 2}
ORDER_S = {"10s": 0, "3min": 1, "8min": 2}
NAME_B = {"webgpu": "WebGPU", "wasm": "WASM 8 thr", "wasm1": "WASM 1 thr"}
gb = lambda mb: f"{mb / 1e3:.2f}"


def phase_max(tl, prefix, key="total"):
    v = [s.get(key, 0) for s in tl if s["phase"].startswith(prefix)]
    return max(v) if v else float("nan")


def phase_last(tl, phase, key="total"):
    v = [s.get(key, 0) for s in tl if s["phase"] == phase]
    return v[-1] if v else float("nan")


def uasm(r):
    u = r.get("uasm") or {}
    w = sum(b["bytes"] for b in u.get("breakdown", []) if any("Worker" in a.get("scope", "") for a in b.get("attribution", [])))
    pg = sum(b["bytes"] for b in u.get("breakdown", []) if any(a.get("scope") == "Window" for a in b.get("attribution", [])))
    return w / 1e9, pg / 1e9


def main():
    rows = []
    for d in map(Path, sys.argv[1:]):
        for f in sorted(d.glob("*.json")):
            if f.name.endswith(".hits.json"):
                continue
            r = json.loads(f.read_text())
            rows.append(r)
    rows.sort(key=lambda r: (r["label"], ORDER_S.get(Path(r["song"]).stem, 9), ORDER_B.get(r["backend"], 9)))
    print("| run | backend | song | total s | model s | Demucs s | ADTOF s | beats s | seg ms first / median | peak GB (renderer / GPU proc) | after job GB | after 2nd song GB | worker JS+WASM GB | page JS GB |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        t, tl = r["run1"]["timings"], r["timeline"]
        seg = t.get("segMs") or []
        segs = f"{seg[0]} / {statistics.median(seg[1:]):.0f}" if len(seg) > 1 else (str(seg[0]) if seg else "-")
        pk = r["peak"]
        w, pg = uasm(r)
        after1 = phase_last(tl, "song1:after")
        after2 = phase_last(tl, "song2:after") if r.get("run2") else float("nan")
        print(f"| {r['label']} | {NAME_B.get(r['backend'], r['backend'])} | {Path(r['song']).stem} | {r['run1']['wallMs'] / 1e3:.1f} | {t['model'] / 1e3:.1f} | "
              f"{t['separate'] / 1e3:.1f} | {t['transcribe'] / 1e3:.1f} | {t['beats'] / 1e3:.1f} | {segs} | "
              f"{gb(pk['total'])} ({gb(pk.get('renderer', 0))} / {gb(pk.get('gpu-process', 0))}) | {gb(after1)} | {gb(after2)} | {w:.2f} | {pg:.2f} |")
    print()
    print("Peak footprint (GB, all Chrome processes) by stage:")
    print()
    stages = ["song1:decode", "init", "separate", "transcribe", "beats", "song1:playback", "song1:after", "song2"]
    print("| run | backend | song | " + " | ".join(stages) + " |")
    print("|---|---|---|" + "---|" * len(stages))
    for r in rows:
        tl = r["timeline"]
        vals = []
        for st in stages:
            v = [s["total"] for s in tl if (s["stage"] == st if ":" not in st else s["phase"] == st) or (st == "song2" and s["phase"].startswith("song2"))]
            vals.append(gb(max(v)) if v else "-")
        print(f"| {r['label']} | {NAME_B.get(r['backend'], r['backend'])} | {Path(r['song']).stem} | " + " | ".join(vals) + " |")


if __name__ == "__main__":
    main()
