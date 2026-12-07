"""Parity test: drumextract.grid/export (Python) vs grid.js/export.js (node) on the same inputs.

    cd ~/work/drumextract && .venv/bin/python investigation/2026-12-06-drumextract/09-browser-adtof/test_grid_parity.py
Exits 1 on any difference. Writes nothing to the workdir (cases/outputs go to $TMPDIR/grid_parity_*).
"""
import copy, json, os, subprocess, sys, tempfile
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("DRUMEXTRACT_ROOT", HERE.parents[2]))
sys.path.insert(0, str(ROOT))
from drumextract import Hit, export  # noqa: E402
from drumextract.grid import TempoMap, apply_overrides, infer_downbeat_phase, quantize_hits, subs_per_beat  # noqa: E402

JOB = ROOT / "jobs" / "dc05334c1a20"
SETTINGS = {
    "default": {}, "stored": json.loads((JOB / "settings.json").read_text()),
    "res8": {"resolution": 8}, "res12": {"resolution": 12}, "res24": {"resolution": 24}, "res32": {"resolution": 32},
    "tf2": {"tempo_factor": 2}, "tf0.5": {"tempo_factor": 0.5}, "meter3": {"meter": 3}, "meter7": {"meter": 7},
    "phase+1": {"phase": 1}, "phase-2": {"phase": -2}, "nudge0.03": {"nudge": 0.03},
    "fixed": {"mode": "fixed", "bpm": 111.11, "first_downbeat": 1.12},
    "fixed-default-bpm": {"mode": "fixed"},
    "auto": {"auto": True, "resolution": 24, "phase": 3, "meter": 5},
    "combo1": {"tempo_factor": 2, "phase": 1, "meter": 3, "resolution": 12},
    "combo2": {"mode": "fixed", "bpm": 87.3, "first_downbeat": 0.4567, "nudge": -0.02, "phase": -1, "resolution": 24},
    "combo3": {"tempo_factor": 0.5, "phase": -3, "nudge": 0.011, "resolution": 32},
    "junk": {"resolution": 10, "tempo_factor": 3, "meter": 9, "phase": 12, "nudge": 2, "bpm": 900},
}


def synth(rng, kind):
    """Synthetic beat_this-like analyses (times rounded to 0.01 s like the tracker unless noted)."""
    dur = 95.0
    if kind == "tempo-change":       # 96 -> 132 BPM ramp, 4/4
        t, beats = 0.37, []
        while t < dur - 0.5:
            beats.append(t); t += 60 / (96 + 36 * t / dur) + rng.normal(0, 0.006)
        db = beats[::4]
    elif kind == "missing-spurious":  # downbeats dropped and a spurious one mid-bar
        beats = list(np.arange(0.52, dur - 0.3, 0.5) + rng.normal(0, 0.005, len(np.arange(0.52, dur - 0.3, 0.5))))
        db = [b for i, b in enumerate(beats[::4]) if i not in (3, 7, 8, 15)] + [beats[42]]
    elif kind == "pickup":            # first downbeat on the third tracked beat
        beats = list(np.arange(0.21, dur - 0.2, 0.61)); db = beats[2::4]
    elif kind == "odd-bars-3-4":      # 3/4 with one 2-beat bar and one 5-beat gap
        beats = list(np.arange(0.8, dur - 0.2, 0.43)); idx = list(range(0, 40, 3)) + [41] + list(range(44, len(beats), 3))
        db = [beats[i] for i in idx]
    elif kind == "meter7":
        beats = list(np.arange(0.11, dur, 0.37)); db = beats[1::7]
    elif kind == "late-start-unrounded":  # first beat at 6.3 s, no rounding, duplicate/near-duplicate beats
        beats = list(6.3 + np.cumsum(rng.uniform(0.44, 0.47, 180))) + [10.0, 10.0, 20.01]
        return {"beats": beats, "downbeats": sorted(beats)[::4], "duration": 99.123, "bpm": 131.2, "origin": 6.3}
    elif kind == "no-downbeats":
        beats = list(np.arange(0.3, dur, 0.55)); db = []
    elif kind == "one-beat":
        beats, db = [1.0], []
    else:
        raise ValueError(kind)
    beats = [round(float(b), 2) for b in beats]
    return {"beats": beats, "downbeats": [round(float(d), 2) for d in db], "duration": dur, "bpm": 120.0, "origin": beats[0]}


def synth_hits(rng, beats, phase=0):
    """Kick on beat 1 (+phase), snare on 2/4, hats on eighths, with timing jitter and a few flams."""
    out = []
    for i, b in enumerate(beats[:-1]):
        nxt = beats[i + 1]
        r = (i - phase) % 4
        if r == 0: out.append({"t": round(b + rng.normal(0, 0.01), 4), "lane": "BD", "vel": int(rng.integers(60, 127))})
        if r in (1, 3): out.append({"t": round(b + rng.normal(0, 0.01), 4), "lane": "SD", "vel": int(rng.integers(60, 127))})
        for h in (b, (b + nxt) / 2):
            out.append({"t": round(h + rng.normal(0, 0.008), 4), "lane": "HH", "vel": int(rng.integers(40, 120))})
        if rng.random() < 0.05: out.append({"t": round(b + 0.012, 4), "lane": "BD", "vel": 100})
        if rng.random() < 0.03: out.append({"t": round(b, 4), "lane": rng.choice(["TT", "CY"]), "vel": 115})
    return sorted(out, key=lambda h: (h["t"], h["lane"]))


def probes(dur, hits):
    return [-1.3, 0.0, 0.01, 0.5, 1.0, 1.12, 33.333, dur / 2, dur - 0.001, dur, dur + 2.7] + [h["t"] for h in hits[::97]]


def build_cases():
    rng = np.random.default_rng(7)
    a_demo = json.loads((JOB / "analysis.json").read_text())
    hits_demo = json.loads((JOB / "hits.json").read_text())
    a_beats = {k: v for k, v in a_demo.items() if k != "tempo_map"}
    analyses = {"demo-tempo_map": (a_demo, hits_demo), "demo-from_beats": (a_beats, hits_demo),
                "demo-no-downbeats": ({**a_beats, "downbeats": []}, hits_demo)}
    for kind in ("tempo-change", "missing-spurious", "pickup", "odd-bars-3-4", "meter7", "late-start-unrounded",
                 "no-downbeats", "one-beat"):
        a = synth(rng, kind)
        analyses["syn-" + kind] = (a, synth_hits(rng, sorted(a["beats"])))
    cases = []
    for an, (a, hits) in analyses.items():
        for sn, s in SETTINGS.items():
            cases.append({"name": f"{an}/{sn}", "analysis": a, "settings": s, "hits": hits,
                          "title": "Demo & <song>", "probes": probes(float(a.get("duration") or 1), hits)})
    # direct TempoMap.from_beats without downbeats: bar phase inferred from kicks/snares
    for an in ("demo-from_beats", "syn-tempo-change", "syn-pickup"):
        a, hits = analyses[an]
        for ph in (0, 1, 2, 3):
            h = hits if an.startswith("demo") else synth_hits(rng, sorted(a["beats"]), phase=ph)
            d = {"beats": a["beats"], "downbeats": None, "duration": a["duration"],
                 "kicks": [x["t"] for x in h if x["lane"] == "BD"], "snares": [x["t"] for x in h if x["lane"] == "SD"]}
            for ov in ({}, {"phase": 1, "tempo_factor": 2}):
                cases.append({"name": f"direct-{an}/phase{ph}/{json.dumps(ov)}", "direct": d, "overrides": ov,
                              "hits": h, "probes": probes(a["duration"], h)})
            if an.startswith("demo"):
                break
    return cases


def guard(f):
    try:
        return f()
    except Exception as e:  # noqa: BLE001
        return {"error": repr(e)}


def tm_outputs(tm, hits, subs, probes_):
    def probe(t):
        bbs = tm.to_bbs(t, subs)
        return [tm.position(t), tm.time(t), list(bbs), tm.from_bbs(*bbs, subs), tm.bpm_at(t)]
    st, tempos, sigs = tm.midi_events(480)
    return {"tempo_map": tm.to_json(), "midi_events": [st, tempos, sigs], "grid_lines": tm.grid_lines(subs),
            "cells": [[c.bar, c.beat, c.sub, c.lane, c.velocity, c.time, c.grid_time] for c in quantize_hits(hits, tm, subs)],
            "median_bpm": tm.median_bpm(), "probes": [probe(t) for t in probes_]}


def py_outputs(c):
    hits = [Hit.from_json(h) for h in c["hits"]]
    if "direct" in c:
        d = c["direct"]
        out = {"phase": infer_downbeat_phase(d["beats"], 4, d["kicks"], d["snares"])}
        out["direct"] = guard(lambda: tm_outputs(apply_overrides(TempoMap.from_beats(
            d["beats"], d["downbeats"], duration=d["duration"], kicks=d["kicks"], snares=d["snares"]),
            c["overrides"], d["duration"]), hits, 4, c["probes"]))
        return out
    a, s = copy.deepcopy(c["analysis"]), c["settings"]

    def tmo():
        tm, cs = export.tempo_map(a, s)
        return tm_outputs(tm, hits, subs_per_beat(cs["resolution"]), c["probes"])
    return {"tm": guard(tmo), "grid": guard(lambda: export.grid_from(a, s)),
            "tab": guard(lambda: export.ascii_tab(hits, a, s)),
            "musicxml": guard(lambda: export.musicxml(hits, a, s, title=c["title"])),
            "midi": guard(lambda: export.midi_bytes(hits, a, s).hex()),
            "midi_q": guard(lambda: export.midi_bytes(hits, a, s, quantize=True).hex())}


def norm(x):
    return json.loads(json.dumps(x, default=lambda o: o.item()))


def main():
    cases = build_cases()
    tmp = Path(tempfile.mkdtemp(prefix="grid_parity_"))
    (tmp / "cases.json").write_text(json.dumps(cases))
    subprocess.run(["node", str(HERE / "parity_run.mjs"), str(tmp / "cases.json"), str(tmp / "js.json")], check=True)
    js = json.loads((tmp / "js.json").read_text())
    same, diff, errors, textdiff = Counter(), Counter(), Counter(), Counter()
    for c, j in zip(cases, js):
        p = norm(py_outputs(c))
        for key in p:
            split = key in ("tm", "direct") and "error" not in p[key] and "error" not in j[key]
            groups = [(f"{key}.{k}", p[key][k], j[key].get(k)) for k in p[key]] if split else [(key, p[key], j[key])]
            for name, pv, jv in groups:
                name = name.replace("direct.", "tm.")
                if isinstance(pv, dict) and "error" in pv:
                    errors[name] += 1
                    ok = isinstance(jv, dict) and "error" in jv
                else:
                    ok = pv == jv
                    if ok and json.dumps(pv) != json.dumps(jv):
                        textdiff[name] += 1   # equal values, differing int/float spelling (1.0 vs 1)
                (same if ok else diff)[name] += 1
                if not ok and diff[name] <= 3:
                    print(f"DIFF {c['name']} {name}: py={str(pv)[:200]} js={str(jv)[:200]}")
    print(f"{len(cases)} cases; temp dir {tmp}")
    print(f"{'output':22s} {'identical':>9s} {'different':>9s} {'both-error':>10s} {'json 1.0-vs-1':>13s}")
    for k in sorted(set(same) | set(diff)):
        print(f"{k:22s} {same[k]:9d} {diff[k]:9d} {errors[k]:10d} {textdiff[k]:13d}")
    sys.exit(1 if sum(diff.values()) else 0)


if __name__ == "__main__":
    main()
