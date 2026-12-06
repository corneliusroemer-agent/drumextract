"""Score grid (tempo map + user settings) and exports: MIDI, quantized MIDI, ASCII tab, MusicXML."""
from __future__ import annotations

import io
from xml.sax.saxutils import escape

import mido
import numpy as np
import pretty_midi

from . import LANES, Hit
from .grid import TempoMap, apply_overrides, quantize_hits, subs_per_beat

RESOLUTIONS = (8, 12, 16, 24, 32)
DEFAULTS = {"mode": "tracked", "resolution": 16, "tempo_factor": 1, "meter": 0, "phase": 0, "nudge": 0.0,
            "bpm": None, "first_downbeat": None}


def clean_settings(body: dict, analysis: dict | None) -> dict:
    """Validate user grid settings. `auto` resets everything except the resolution."""
    a = analysis or {}
    if body.get("auto"):
        body = {"resolution": body.get("resolution", 16)}
    s = dict(DEFAULTS)
    s["mode"] = body.get("mode") if body.get("mode") in ("tracked", "fixed") else "tracked"
    res = int(body.get("resolution") or 16)
    s["resolution"] = res if res in RESOLUTIONS else 16
    tf = float(body.get("tempo_factor") or 1)
    s["tempo_factor"] = tf if tf in (0.5, 1, 2) else 1
    s["tempo_factor"] = int(s["tempo_factor"]) if s["tempo_factor"] >= 1 else 0.5
    meter = int(body.get("meter") or 0)
    s["meter"] = meter if 2 <= meter <= 7 else 0
    s["phase"] = max(-7, min(7, int(body.get("phase") or 0)))
    s["nudge"] = max(-0.5, min(0.5, float(body.get("nudge") or 0.0)))
    bpm = float(body.get("bpm") or a.get("bpm") or 120.0)
    s["bpm"] = round(min(400.0, max(20.0, bpm)), 3)
    fd = body.get("first_downbeat")
    s["first_downbeat"] = round(float(a.get("origin", 0.0) if fd is None else fd), 4)
    return s


def tempo_map(analysis: dict | None, settings: dict | None) -> tuple[TempoMap, dict]:
    a = analysis or {}
    s = clean_settings(settings or {}, a)
    duration = float(a.get("duration") or 1.0)
    if a.get("tempo_map"):
        tm = TempoMap.from_json(a["tempo_map"])
    else:
        tm = TempoMap.from_beats(a.get("beats", []), a.get("downbeats") or None, duration=duration)
    ov = {"tempo_factor": s["tempo_factor"], "phase": s["phase"], "nudge": s["nudge"]}
    if s["meter"]:
        ov["meter"] = s["meter"]
    if s["mode"] == "fixed":
        ov.update(bpm=s["bpm"], first_downbeat=s["first_downbeat"])
    return apply_overrides(tm, ov, duration=duration), s


def grid_from(analysis: dict | None, settings: dict | None) -> dict:
    """Grid cells for the player: [{t, bar, beat, sub}] covering 0..duration, plus a summary."""
    a = analysis or {}
    tm, s = tempo_map(a, settings)
    subs = subs_per_beat(s["resolution"])
    duration = float(a.get("duration") or tm.times[-1])
    p0 = int(np.ceil(tm.position(0.0) * subs))
    p1 = int(np.floor(tm.position(duration) * subs))
    cells = []
    for k in range(p0, p1 + 1):
        p = k / subs
        bar = tm.bar_of(p)
        rel = p - bar.start
        beat = int(np.floor(rel + 1e-9))
        cells.append({"t": round(float(tm.time(p)), 4), "bar": bar.index, "beat": beat,
                      "sub": int(round((rel - beat) * subs))})
    first_bar = next((b for b in tm.bars if b.index == 0), tm.bars[0])
    summary = {"median_bpm": round(tm.median_bpm(), 2), "first_downbeat": round(float(tm.time(first_bar.start)), 4),
               "meter": int(first_bar.beats), "source": tm.source,
               "bpm_range": [round(float(x), 1) for x in np.percentile(
                   60.0 / (np.diff(tm.times) / np.diff(tm.positions)), [5, 95])]}
    return {"settings": s, "cells": cells, "summary": summary}


def _cells(hits: list[Hit], tm: TempoMap, s: dict):
    return quantize_hits(hits, tm, subs_per_beat(s["resolution"]))


def midi_bytes(hits: list[Hit], analysis: dict, settings: dict, quantize: bool = False) -> bytes:
    """Unquantized: notes at their audio times, one tempo (the median). Quantized: notes on the grid
    with the tempo map as MIDI tempo events, bar 1 at tick 0 (so bars line up in a DAW)."""
    tm, s = tempo_map(analysis, settings)
    if not quantize:
        song = pretty_midi.PrettyMIDI(initial_tempo=tm.median_bpm())
        kit = pretty_midi.Instrument(program=0, is_drum=True, name="Drums")
        for h in hits:
            kit.notes.append(pretty_midi.Note(int(h.velocity), LANES[h.lane], h.time, h.time + 0.05))
        song.instruments.append(kit)
        buf = io.BytesIO()
        song.write(buf)
        return buf.getvalue()
    ppq = 480
    _start, tempos, sigs = tm.midi_events(ppq)
    p0 = tm.bars[0].start
    meta = mido.MidiTrack()
    events = [(t, mido.MetaMessage("set_tempo", tempo=us, time=0)) for t, us in tempos]
    events += [(t, mido.MetaMessage("time_signature", numerator=n, denominator=d, time=0)) for t, n, d in sigs]
    subs = subs_per_beat(s["resolution"])
    notes = []
    for c in _cells(hits, tm, s):
        tick = int(round((tm.position(c.grid_time) - p0) * ppq))
        if tick < 0:
            continue
        notes += [(tick, 1, mido.Message("note_on", channel=9, note=LANES[c.lane], velocity=c.velocity)),
                  (tick + ppq // (2 * subs), 0, mido.Message("note_off", channel=9, note=LANES[c.lane], velocity=0))]
    drum = mido.MidiTrack()
    for track, evs in ((meta, sorted(events, key=lambda e: e[0])), (drum, [(t, m) for t, _, m in sorted(notes, key=lambda e: (e[0], e[1]))])):
        last = 0
        for t, msg in evs:
            track.append(msg.copy(time=t - last))
            last = t
    drum.insert(0, mido.MetaMessage("track_name", name="Drums", time=0))
    mf = mido.MidiFile(type=1, ticks_per_beat=ppq)
    mf.tracks += [meta, drum]
    buf = io.BytesIO()
    mf.save(file=buf)
    return buf.getvalue()


def _bars_layout(tm: TempoMap, cells):
    last_bar = max((c.bar for c in cells), default=0)
    return [b for b in tm.bars if 0 <= b.index <= last_bar]


def ascii_tab(hits: list[Hit], analysis: dict, settings: dict, bars_per_line: int = 4) -> str:
    tm, s = tempo_map(analysis, settings)
    subs = subs_per_beat(s["resolution"])
    cells = _cells(hits, tm, s)
    occ = {(c.bar, c.beat, c.sub, c.lane): c for c in cells}
    bars = _bars_layout(tm, cells)
    sym = {"CY": "x", "HH": "x", "TT": "o", "SD": "o", "BD": "o"}
    out = [f"Tempo ~{tm.median_bpm():.1f} BPM (tempo map from {tm.source}), bar 1 at "
           f"{float(tm.time(next(b.start for b in tm.bars if b.index == 0))):.3f}s, grid 1/{s['resolution']}. "
           "Upper case = accent.", ""]
    for i in range(0, len(bars), bars_per_line):
        chunk = bars[i:i + bars_per_line]
        out.append("   " + "".join(f"{b.index + 1:<{b.beats * subs + 1}}" for b in chunk))
        for lane in LANES:
            row = []
            for b in chunk:
                row.append("".join(
                    "-" if (c := occ.get((b.index, k // subs, k % subs, lane))) is None
                    else (sym[lane].upper() if c.velocity >= 110 else sym[lane])
                    for k in range(b.beats * subs)))
            out.append(f"{lane}|" + "|".join(row) + "|")
        out.append("")
    return "\n".join(out)


# MusicXML percussion: display positions on a 5-line staff (treble-clef steps).
_XML = {"CY": ("A", 5, "x", "Crash/Ride"), "HH": ("G", 5, "x", "Hi-hat"), "TT": ("D", 5, "normal", "Tom"),
        "SD": ("C", 5, "normal", "Snare"), "BD": ("F", 4, "normal", "Kick")}


def musicxml(hits: list[Hit], analysis: dict, settings: dict, title: str = "Drums") -> str:
    """Score-partwise MusicXML 4.0, one percussion part. Every subdivision is written as its own note
    or rest (no merging/beaming), voice 1 = cymbals/hats, voice 2 = drums, so it opens cleanly in
    MuseScore and can be tidied there."""
    tm, s = tempo_map(analysis, settings)
    subs = subs_per_beat(s["resolution"])
    cells = _cells(hits, tm, s)
    occ: dict[tuple, list] = {}
    for c in cells:
        occ.setdefault((c.bar, c.beat, c.sub), []).append(c)
    divisions = subs  # one division = one grid cell; a quarter = subs divisions
    types = {1: "quarter", 2: "eighth", 3: "eighth", 4: "16th", 6: "16th", 8: "32nd"}
    ntype = types.get(subs, "16th")
    triplet = subs in (3, 6)
    x = ['<?xml version="1.0" encoding="UTF-8" standalone="no"?>',
         '<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" "http://www.musicxml.org/dtds/partwise.dtd">',
         '<score-partwise version="4.0">', f'<work><work-title>{escape(title)}</work-title></work>',
         '<identification><encoding><software>DrumExtract</software></encoding></identification>',
         '<part-list><score-part id="P1"><part-name>Drums</part-name>']
    for lane, (_st, _o, _h, name) in _XML.items():
        x.append(f'<score-instrument id="P1-{lane}"><instrument-name>{name}</instrument-name></score-instrument>')
    for lane in _XML:
        x.append(f'<midi-instrument id="P1-{lane}"><midi-channel>10</midi-channel><midi-unpitched>{LANES[lane] + 1}</midi-unpitched></midi-instrument>')
    x.append('</score-part></part-list><part id="P1">')
    prev_beats = None
    for b in _bars_layout(tm, cells):
        x.append(f'<measure number="{b.index + 1}">')
        if prev_beats is None or b.beats != prev_beats:
            attrs = f'<divisions>{divisions}</divisions><time><beats>{b.beats}</beats><beat-type>4</beat-type></time>' if prev_beats is None \
                else f'<time><beats>{b.beats}</beats><beat-type>4</beat-type></time>'
            if prev_beats is None:
                attrs += '<clef><sign>percussion</sign></clef>'
            x.append(f'<attributes>{attrs}</attributes>')
            if prev_beats is None:
                x.append(f'<direction placement="above"><direction-type><metronome><beat-unit>quarter</beat-unit>'
                         f'<per-minute>{round(tm.bpm_at(float(tm.time(b.start))))}</per-minute></metronome></direction-type>'
                         f'<sound tempo="{tm.bpm_at(float(tm.time(b.start))):.1f}"/></direction>')
            prev_beats = b.beats
        for vi, voice_lanes in enumerate((("CY", "HH"), ("TT", "SD", "BD")), start=1):
            if vi == 2:
                x.append(f'<backup><duration>{b.beats * subs}</duration></backup>')
            for k in range(b.beats * subs):
                here = [c for c in occ.get((b.index, k // subs, k % subs), []) if c.lane in voice_lanes]
                tm_mod = '<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>' if triplet else ''
                stem = "up" if vi == 1 else "down"
                if not here:
                    x.append(f'<note><rest/><duration>1</duration><voice>{vi}</voice><type>{ntype}</type>{tm_mod}</note>')
                for j, c in enumerate(sorted(here, key=lambda c: c.lane)):
                    st, octv, head, _ = _XML[c.lane]
                    accent = '<notations><articulations><accent/></articulations></notations>' if c.velocity >= 110 else ''
                    x.append(f'<note>{"<chord/>" if j else ""}<unpitched><display-step>{st}</display-step>'
                             f'<display-octave>{octv}</display-octave></unpitched><duration>1</duration>'
                             f'<instrument id="P1-{c.lane}"/><voice>{vi}</voice><type>{ntype}</type>{tm_mod}'
                             f'<stem>{stem}</stem><notehead>{head}</notehead>{accent}</note>')
        x.append('</measure>')
    x.append('</part></score-partwise>')
    return "\n".join(x)
