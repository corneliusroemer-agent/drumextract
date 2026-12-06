"""Tempo map and score grid for DrumExtract.

Model
-----
A TempoMap is a strictly increasing list of beat anchors (time_s, position) where position is an
integer beat count (0 = downbeat of bar 1; pickup beats are negative).  Between anchors, time and
position are linear, so a subdivision is an even split of *that* beat interval: quantizing under a
varying tempo is "round the fractional beat position", nothing more.  Outside the anchors the edge
tempo is extended.  Bars are a separate list of (start_position, n_beats), so 3/4, odd bars and
meter changes are just different n_beats.

Hits stay in seconds (source of truth).  The grid is a view computed from (auto map + overrides);
changing BPM/offset/meter/resolution never touches the audio analysis.

Typical use
-----------
    tm = TempoMap.from_beats(beats, downbeats, duration=dur)           # beat_this / madmom output
    tm = apply_overrides(tm, {"phase": 1})                              # user: "bar starts one beat later"
    cells = quantize_hits(hits, tm, subs_per_beat=4)                    # 16ths in 4/4
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

__all__ = ["Bar", "TempoMap", "Cell", "quantize_hits", "apply_overrides", "subs_per_beat",
           "infer_downbeat_phase"]


@dataclass(frozen=True)
class Bar:
    index: int          # 0-based; display as index + 1. Pickup bar has index -1.
    start: int          # beat position of the bar's first beat
    beats: int          # beats in this bar (meter numerator)
    pickup: bool = False


@dataclass(frozen=True)
class Cell:
    bar: int            # Bar.index
    beat: int           # 0-based beat within bar
    sub: int            # 0-based subdivision within beat
    lane: str
    velocity: int
    time: float         # original hit time (s)
    grid_time: float    # time of the grid cell (s)

    @property
    def error(self) -> float:
        return self.time - self.grid_time


def subs_per_beat(resolution: int, beat_unit: int = 4) -> int:
    """Note resolution (8, 16, 32; 12/24 for triplets) -> subdivisions per tracked beat.
    beat_unit=4: the tracked beat is a quarter note (4/4, 3/4). Use beat_unit=8 with 3 subs
    for 6/8 counted in eighths, etc."""
    if resolution % beat_unit:
        raise ValueError(f"resolution {resolution} not divisible by beat unit {beat_unit}")
    return resolution // beat_unit


def _clean_beats(beats: Sequence[float], min_gap: float = 0.03) -> np.ndarray:
    b = np.unique(np.asarray(beats, dtype=float))
    if len(b) < 2:
        return b
    keep = np.concatenate([[True], np.diff(b) >= min_gap])
    return b[keep]


def _edge_ibi(b: np.ndarray, end: bool, n: int = 4) -> float:
    d = np.diff(b[-(n + 1):] if end else b[: n + 1])
    return float(np.median(d))


def _extend(b: np.ndarray, t0: float, t1: float) -> tuple[np.ndarray, int]:
    """Extrapolate beats at the edge tempo so they cover [t0, t1]. Returns (beats, n_prepended)."""
    pre, post = [], []
    ibi = _edge_ibi(b, end=False)
    t = b[0] - ibi
    while b[0] > t0 and t > t0 - ibi:
        pre.append(t)
        t -= ibi
    ibi = _edge_ibi(b, end=True)
    t = b[-1] + ibi
    while b[-1] < t1 and t < t1 + ibi:
        post.append(t)
        t += ibi
    return np.concatenate([pre[::-1], b, post]), len(pre)


def _bar_lengths(idx: list[int], meter: int) -> list[int]:
    """Bar lengths between consecutive downbeat beat-indices, repaired:
    a spurious downbeat (two gaps summing to a multiple of meter) is dropped,
    a missed downbeat (gap = k*meter) is split, other gaps stay as odd bars."""
    gaps = list(np.diff(idx))
    out: list[int] = []
    i = 0
    while i < len(gaps):
        g = gaps[i]
        if g % meter and i + 1 < len(gaps) and (g + gaps[i + 1]) % meter == 0:
            g += gaps[i + 1]
            i += 1
        if g % meter == 0:
            out += [meter] * (g // meter)
        elif g > meter:
            out += [meter] * (g // meter) + [g % meter]
        else:
            out.append(g)
        i += 1
    return out


def infer_downbeat_phase(beats: Sequence[float], meter: int,
                         kicks: Sequence[float] = (), snares: Sequence[float] = (),
                         tol: float = 0.07) -> int:
    """Fallback when there are no downbeats: choose the beat index (0..meter-1) of the first bar
    line.  Backbeat rule: kick on beat 1 scores +1, snare on beat 1 scores -1, snare on beat 2 (of 4)
    scores +0.5.  With no drum hits, returns 0 (first beat is the downbeat, the v0.2 assumption)."""
    b = np.asarray(beats, dtype=float)
    if len(b) == 0 or (len(kicks) == 0 and len(snares) == 0):
        return 0

    def beat_index(times):
        t = np.asarray(times, dtype=float)
        if len(t) == 0:
            return np.array([], dtype=int)
        j = np.clip(np.searchsorted(b, t), 1, len(b) - 1)
        j = np.where(np.abs(b[j - 1] - t) < np.abs(b[j] - t), j - 1, j)
        return j[np.abs(b[j] - t) <= tol]

    k, s = beat_index(kicks), beat_index(snares)
    scores = []
    for p in range(meter):
        sc = np.sum(k % meter == p) - np.sum(s % meter == p)
        if meter == 4:
            sc += 0.5 * np.sum(s % meter == (p + 1) % meter) + 0.5 * np.sum(s % meter == (p + 3) % meter)
        scores.append(sc)
    return int(np.argmax(scores))


class TempoMap:
    def __init__(self, times: Sequence[float], positions: Sequence[int], bars: Sequence[Bar],
                 source: str = ""):
        self.times = np.asarray(times, dtype=float)
        self.positions = np.asarray(positions, dtype=float)
        if len(self.times) < 2 or np.any(np.diff(self.times) <= 0) or np.any(np.diff(self.positions) <= 0):
            raise ValueError("need >= 2 strictly increasing anchors")
        self.bars = list(bars)
        self._bar_starts = np.array([b.start for b in self.bars], dtype=float)
        self.source = source

    # ---------- construction ----------
    @classmethod
    def from_beats(cls, beats: Sequence[float], downbeats: Sequence[float] | None = None,
                   meter: int | None = None, duration: float | None = None,
                   kicks: Sequence[float] = (), snares: Sequence[float] = (),
                   source: str = "auto") -> "TempoMap":
        """Build from tracker output.  downbeats may be None/empty (librosa, beat-only trackers):
        then the bar phase comes from infer_downbeat_phase(kicks, snares) or defaults to beat 0.
        meter: force beats per bar; default = most common downbeat gap (2..7), else 4."""
        b = _clean_beats(beats)
        if len(b) < 2:
            return cls.constant(120.0, 0.0, meter or 4, duration or 1.0, source=source + ":no-beats")
        idx: list[int] = []
        if downbeats is not None and len(downbeats):
            for d in np.asarray(downbeats, dtype=float):
                j = int(np.argmin(np.abs(b - d)))
                ibi = np.diff(b)[min(j, len(b) - 2)]
                if abs(b[j] - d) <= 0.35 * ibi and (not idx or j > idx[-1]):
                    idx.append(j)
        if meter is None:
            gaps = [g for g in np.diff(idx) if 2 <= g <= 7]
            meter = Counter(gaps).most_common(1)[0][0] if gaps else 4
        if len(idx) == 0:
            idx = [infer_downbeat_phase(b, meter, kicks, snares)]
            source += ":phase-inferred" if (len(kicks) or len(snares)) else ":phase-default"
        lengths = _bar_lengths(idx, meter) if len(idx) > 1 else []

        # extend beats so the grid covers the whole track
        t1 = duration if duration is not None else b[-1]
        ext, npre = _extend(b, 0.0, t1)
        first = idx[0] + npre                      # index in ext of bar 1's downbeat
        positions = np.arange(len(ext)) - first

        p_at0 = float(np.interp(0.0, ext, positions)) if ext[0] <= 0 else float(positions[0])
        bars = _make_bars(lengths, p_at0, positions[-1], meter)
        return cls(ext, positions, bars, source=source)

    @classmethod
    def constant(cls, bpm: float, first_downbeat: float, meter: int, duration: float,
                 source: str = "manual") -> "TempoMap":
        """Fixed-tempo grid (manual override and last-resort fallback)."""
        ibi = 60.0 / bpm
        n_pre = int(np.ceil(first_downbeat / ibi)) + 1
        n_post = int(np.ceil(max(duration - first_downbeat, 0) / ibi)) + 2
        pos = np.arange(-n_pre, n_post)
        times = first_downbeat + pos * ibi
        bars = _make_bars([], -first_downbeat / ibi, pos[-1], meter)
        return cls(times, pos, bars, source=source)

    # ---------- conversions ----------
    def _ext_ibi(self, end: bool) -> float:
        i = -2 if end else 0
        return (self.times[i + 1] - self.times[i]) / (self.positions[i + 1] - self.positions[i])

    def position(self, t):
        """time (s) -> beat position (float); linear within beats, edge tempo outside."""
        t = np.asarray(t, dtype=float)
        p = np.interp(t, self.times, self.positions)
        lo, hi = t < self.times[0], t > self.times[-1]
        p = np.where(lo, self.positions[0] + (t - self.times[0]) / self._ext_ibi(False), p)
        p = np.where(hi, self.positions[-1] + (t - self.times[-1]) / self._ext_ibi(True), p)
        return p if p.ndim else float(p)

    def time(self, p):
        """beat position -> time (s)."""
        p = np.asarray(p, dtype=float)
        t = np.interp(p, self.positions, self.times)
        lo, hi = p < self.positions[0], p > self.positions[-1]
        t = np.where(lo, self.times[0] + (p - self.positions[0]) * self._ext_ibi(False), t)
        t = np.where(hi, self.times[-1] + (p - self.positions[-1]) * self._ext_ibi(True), t)
        return t if t.ndim else float(t)

    def bar_of(self, p: float) -> Bar:
        """Bar containing beat position p (bars are extended at the edge meter outside the list)."""
        p = float(np.floor(p + 1e-9))
        first, last = self.bars[0], self.bars[-1]
        if p < first.start:
            k = int(np.ceil((first.start - p) / first.beats))
            return Bar(first.index - k, first.start - k * first.beats, first.beats)
        if p >= last.start + last.beats:
            k = int((p - last.start) // last.beats)
            return Bar(last.index + k, last.start + k * last.beats, last.beats)
        return self.bars[int(np.searchsorted(self._bar_starts, p, side="right")) - 1]

    def to_bbs(self, t: float, subs: int) -> tuple[int, int, int]:
        """time -> nearest (bar index, beat in bar, subdivision) at `subs` per beat."""
        q = round(self.position(t) * subs) / subs
        bar = self.bar_of(q)
        rel = q - bar.start
        beat = int(np.floor(rel + 1e-9))
        sub = int(round((rel - beat) * subs))
        return bar.index, beat, sub

    def from_bbs(self, bar: int, beat: int, sub: int, subs: int) -> float:
        """(bar index, beat, subdivision) -> time (s)."""
        b = next((x for x in self.bars if x.index == bar), None)
        if b is None:
            last = self.bars[-1] if bar > self.bars[-1].index else self.bars[0]
            start = last.start + (bar - last.index) * last.beats
        else:
            start = b.start
        return self.time(start + beat + sub / subs)

    # ---------- views ----------
    def bpm_at(self, t) -> float:
        """Local tempo (quarter-note BPM if beat = quarter)."""
        p = self.position(t)
        return 60.0 / (self.time(np.floor(p) + 1) - self.time(np.floor(p)))

    def median_bpm(self) -> float:
        return float(60.0 / np.median(np.diff(self.times) / np.diff(self.positions)))

    def grid_lines(self, subs: int, t0: float = 0.0, t1: float | None = None):
        """[(time, level)] with level 0 = bar line, 1 = beat, 2 = subdivision; for drawing."""
        t1 = self.times[-1] if t1 is None else t1
        p0, p1 = np.ceil(self.position(t0) * subs), np.floor(self.position(t1) * subs)
        starts = set(int(b.start) for b in self.bars)
        out = []
        for k in range(int(p0), int(p1) + 1):
            p = k / subs
            level = 2 if k % subs else (0 if int(p) in starts else 1)
            out.append((float(self.time(p)), level))
        return out

    def midi_events(self, ppq: int = 480):
        """Tempo map for MIDI export so quantized notes line up with the audio:
        returns (start_time_s, [(tick, us_per_beat)], [(tick, numerator, denominator)]).
        Tick 0 is the start of the first bar; start_time_s is its audio time (may be < 0)."""
        p0 = self.bars[0].start
        tempos = []
        for i in range(len(self.times) - 1):
            if self.positions[i + 1] <= p0:
                continue
            us = 1e6 * (self.times[i + 1] - self.times[i]) / (self.positions[i + 1] - self.positions[i])
            tick = 0 if not tempos else int(round((self.positions[i] - p0) * ppq))
            if not tempos or round(us) != tempos[-1][1]:
                tempos.append((tick, int(round(us))))
        sigs = []
        for b in self.bars:
            if not sigs or sigs[-1][1] != b.beats:
                sigs.append((int((b.start - p0) * ppq), b.beats, 4))
        return float(self.time(p0)), tempos, sigs

    def to_json(self) -> dict:
        return {"source": self.source,
                "anchors": [[round(float(t), 4), int(p)] for t, p in zip(self.times, self.positions)],
                "bars": [[int(b.index), int(b.start), int(b.beats), bool(b.pickup)] for b in self.bars]}

    @classmethod
    def from_json(cls, d: dict) -> "TempoMap":
        a = np.asarray(d["anchors"], dtype=float)
        return cls(a[:, 0], a[:, 1].astype(int), [Bar(int(i), int(s), int(n), bool(pu)) for i, s, n, pu in d["bars"]],
                   source=d.get("source", ""))


# ---------- overrides ----------
def _make_bars(lengths: Sequence[int], pmin: float, pmax: float, meter: int) -> list[Bar]:
    """Bars starting at position 0 with the given lengths, extended with the last length up to
    pmax and with `meter`-beat bars back to pmin (the beat position of audio time 0).
    The first bar is a pickup (anacrusis) if it starts before pmin, i.e. before the audio starts."""
    bars, pos = [], 0
    for n in lengths:
        bars.append(Bar(len(bars), pos, int(n)))
        pos += int(n)
    last = meter
    while pos <= pmax:
        bars.append(Bar(len(bars), pos, last))
        pos += last
    pre, pos = [], 0
    while pos > pmin:
        pos -= meter
        pre.append(pos)
    pre = pre[::-1]
    return [Bar(i - len(pre), s, meter, pickup=(i == 0 and s < pmin)) for i, s in enumerate(pre)] + bars


def _dominant_meter(tm: TempoMap) -> int:
    return Counter(b.beats for b in tm.bars if not b.pickup).most_common(1)[0][0]


def apply_overrides(tm: TempoMap, ov: dict | None, duration: float | None = None) -> TempoMap:
    """Settings layer on top of the tracked map; cheap and deterministic (no audio analysis).
    Keys (all optional), applied in this order:
      bpm, first_downbeat : manual fixed-tempo grid; replaces the tracked map
      tempo_factor        : 2 (tracker locked to half tempo) or 0.5 (double tempo); bar 1 stays put
      meter               : force regular bars of this many beats from the bar-1 downbeat
      phase               : integer; bar lines move this many beats later (negative = earlier)
      nudge               : seconds added to every grid time (fine alignment)
    Tempo factor and meter make the bars regular (they discard odd bars from the tracker)."""
    ov = ov or {}
    dur = duration if duration is not None else float(tm.times[-1])
    meter = int(ov.get("meter") or _dominant_meter(tm))
    if ov.get("bpm"):
        tm = TempoMap.constant(float(ov["bpm"]), float(ov.get("first_downbeat", 0.0)), meter, dur)
    times, pos = tm.times, tm.positions
    f = ov.get("tempo_factor", 1)
    if f == 2:
        times = np.concatenate([np.column_stack([times[:-1], (times[:-1] + times[1:]) / 2]).ravel(), times[-1:]])
        pos = np.concatenate([np.column_stack([2 * pos[:-1], 2 * pos[:-1] + 1]).ravel(), 2 * pos[-1:]])
    elif f == 0.5:
        keep = pos % 2 == 0
        times, pos = times[keep], pos[keep] // 2
    elif f != 1:
        raise ValueError("tempo_factor must be 0.5, 1 or 2")
    if f != 1 or ov.get("meter"):
        p_at0 = float(np.interp(0.0, times, pos)) if times[0] <= 0 else float(pos[0])
        tm = TempoMap(times, pos, _make_bars([], p_at0, pos[-1], meter), source=tm.source + "+ov")
    k = int(ov.get("phase", 0))
    if k:
        lengths = [b.beats for b in tm.bars if b.index >= 0]
        # bar lengths are kept from the old bar 1 on; the bars before move with it
        tm = TempoMap(tm.times, tm.positions - k,
                      _make_bars(lengths, max(tm.position(0.0), tm.positions[0]) - k, tm.positions[-1] - k, meter),
                      source=tm.source + f"+phase{k}")
    if ov.get("nudge"):
        tm = TempoMap(tm.times + float(ov["nudge"]), tm.positions, tm.bars, source=tm.source + "+nudge")
    return tm


# ---------- quantization ----------
def quantize_hits(hits: Iterable, tm: TempoMap, subs: int, max_error_subs: float = 0.5) -> list[Cell]:
    """Snap hits to the nearest subdivision of their own beat interval.
    hits: objects with .time, .lane, .velocity (v0.2 Hit) or (time, lane, velocity) tuples.
    Two hits of one lane in one cell merge (max velocity, earliest time).
    max_error_subs < 0.5 drops hits further than that from any cell (flams/ornaments)."""
    cells: dict[tuple, Cell] = {}
    for h in hits:
        t, lane, vel = (h.time, h.lane, h.velocity) if hasattr(h, "time") else (h[0], h[1], h[2] if len(h) > 2 else 90)
        p = tm.position(t) * subs
        q = round(p)
        if abs(p - q) > max_error_subs + 1e-9:
            continue
        qp = q / subs
        bar = tm.bar_of(qp)
        rel = qp - bar.start
        beat = int(np.floor(rel + 1e-9))
        sub = int(round((rel - beat) * subs))
        if sub == subs:
            beat, sub = beat + 1, 0
        key = (bar.index, beat, sub, lane)
        c = Cell(bar.index, beat, sub, lane, int(vel), float(t), float(tm.time(qp)))
        if key in cells:
            o = cells[key]
            c = Cell(*key, max(o.velocity, c.velocity), min(o.time, c.time), o.grid_time)
        cells[key] = c
    return sorted(cells.values(), key=lambda c: (c.grid_time, c.lane))
