"""Grid from analysis + user settings, and exports (MIDI, ASCII tab, MusicXML)."""
from __future__ import annotations

import io

import numpy as np
import pretty_midi

from . import LANES, Hit

RESOLUTIONS = (8, 12, 16, 24, 32)


def clean_settings(body: dict, analysis: dict | None) -> dict:
    a = analysis or {}
    if body.get("auto"):
        body = {"bpm": a.get("bpm"), "origin": a.get("origin", 0.0), "resolution": body.get("resolution", 16),
                "beats_per_bar": 4, "mode": "tracked"}
    bpm = float(body.get("bpm") or a.get("bpm") or 120.0)
    origin = float(body.get("origin", a.get("origin", 0.0)) or 0.0)
    res = int(body.get("resolution", 16))
    return {
        "bpm": min(400.0, max(20.0, bpm)),
        "origin": max(-10.0, origin),
        "resolution": res if res in RESOLUTIONS else 16,
        "beats_per_bar": int(body.get("beats_per_bar", 4)) if int(body.get("beats_per_bar", 4)) in (2, 3, 4, 5, 6, 7) else 4,
        "mode": body.get("mode") if body.get("mode") in ("fixed", "tracked") else "tracked",
    }


def grid_from(analysis: dict | None, settings: dict | None) -> dict:
    """A grid is a list of cell start times plus (bar, beat, sub) labels, ending after the audio."""
    a = analysis or {}
    s = clean_settings(settings or {}, a)
    duration = float(a.get("duration", 0.0))
    per_beat = s["resolution"] // 4
    bpb = s["beats_per_bar"]
    if s["mode"] == "tracked" and len(a.get("beats", [])) >= 2:
        beats = np.asarray(a["beats"], float)
        beats = beats[beats >= s["origin"] - 1e-6]
        period = float(np.median(np.diff(beats))) if len(beats) > 1 else 60 / s["bpm"]
        while beats[-1] < duration:  # extend past the last tracked beat
            beats = np.append(beats, beats[-1] + period)
    else:
        step = 60.0 / s["bpm"]
        n = int(np.ceil((duration - s["origin"]) / step)) + 1
        beats = s["origin"] + step * np.arange(max(n, 1))
    cells = []
    for i in range(len(beats) - 1):
        b0, b1 = beats[i], beats[i + 1]
        for k in range(per_beat):
            cells.append({"t": round(float(b0 + (b1 - b0) * k / per_beat), 4),
                          "bar": i // bpb, "beat": i % bpb, "sub": k})
    return {"settings": s, "cells": cells, "beats": [round(float(b), 4) for b in beats]}


def _quantize(hits: list[Hit], cells: list[dict]) -> list[tuple[int, Hit]]:
    if not cells:
        return []
    t = np.array([c["t"] for c in cells])
    out = []
    for h in hits:
        i = int(np.argmin(np.abs(t - h.time)))
        if h.time >= t[0] - (t[1] - t[0] if len(t) > 1 else 0.1) / 2:
            out.append((i, h))
    return out


def midi_bytes(hits: list[Hit], grid: dict, quantize: bool = False) -> bytes:
    s = grid["settings"]
    song = pretty_midi.PrettyMIDI(initial_tempo=s["bpm"])
    kit = pretty_midi.Instrument(program=0, is_drum=True, name="Drums")
    cells = grid["cells"]
    for i, h in (_quantize(hits, cells) if quantize else [(None, h) for h in hits]):
        t = cells[i]["t"] if i is not None else h.time
        kit.notes.append(pretty_midi.Note(int(h.velocity), LANES[h.lane], max(0.0, t), max(0.0, t) + 0.05))
    song.instruments.append(kit)
    buf = io.BytesIO()
    song.write(buf)
    return buf.getvalue()


def ascii_tab(hits: list[Hit], grid: dict, bars_per_line: int = 4) -> str:
    s, cells = grid["settings"], grid["cells"]
    per_bar = s["resolution"] // 4 * s["beats_per_bar"]
    occupied = {(i, h.lane): h for i, h in _quantize(hits, cells)}
    n_bars = max((i // per_bar + 1 for i, _ in occupied), default=1)
    sym = {"CY": "x", "HH": "x", "TT": "o", "SD": "o", "BD": "o"}
    lines = [f"BPM {s['bpm']:.1f}  first bar at {s['origin']:.3f}s  grid 1/{s['resolution']}  "
             f"{s['beats_per_bar']}/4", ""]
    for b0 in range(0, n_bars, bars_per_line):
        bars = range(b0, min(n_bars, b0 + bars_per_line))
        lines.append("   " + "".join(f"{b + 1:<{per_bar + 1}}" for b in bars))
        for lane in LANES:
            row = []
            for b in bars:
                cells_ = []
                for k in range(per_bar):
                    h = occupied.get((b * per_bar + k, lane))
                    cells_.append("-" if h is None else (sym[lane].upper() if h.velocity >= 110 else sym[lane]))
                row.append("".join(cells_))
            lines.append(f"{lane}|" + "|".join(row) + "|")
        lines.append("")
    return "\n".join(lines)


def musicxml(hits: list[Hit], grid: dict, title: str = "Drums") -> str:
    raise NotImplementedError("MusicXML export is not implemented yet")
