"""Unit tests for grid.py.  Run: ~/work/drumextract/.venv/bin/python -m pytest -q test_grid.py
(or plain `python test_grid.py`)."""
import numpy as np

from drumextract.grid import (TempoMap, apply_overrides, infer_downbeat_phase, quantize_hits, subs_per_beat,
                  _bar_lengths)


def accel_beats(n=64, bpm0=100.0, bpm1=140.0, t0=0.37):
    """Beats of a linear accelerando bpm0 -> bpm1."""
    bpm = np.linspace(bpm0, bpm1, n)
    return t0 + np.concatenate([[0], np.cumsum(60.0 / bpm[:-1])])


def test_constant_roundtrip_and_bbs():
    tm = TempoMap.constant(120, first_downbeat=1.0, meter=4, duration=20)
    assert abs(tm.position(1.0)) < 1e-9
    assert abs(tm.time(4) - 3.0) < 1e-9                       # 4 beats at 0.5 s
    assert tm.to_bbs(3.0, 4) == (1, 0, 0)                     # bar 2 (index 1), beat 1
    assert tm.to_bbs(3.0 + 0.125, 4) == (1, 0, 1)             # one 16th later
    assert abs(tm.from_bbs(1, 2, 3, 4) - (3.0 + 2 * 0.5 + 3 * 0.125)) < 1e-9
    assert abs(tm.median_bpm() - 120) < 1e-6
    # time before the first downbeat: pickup bar index -1
    assert tm.to_bbs(0.5, 4) == (-1, 3, 0)


def test_varying_tempo_quantize():
    beats = accel_beats()
    tm = TempoMap.from_beats(beats, beats[::4], duration=beats[-1] + 1)
    assert tm.bars[0].index <= 0 and all(b.beats == 4 for b in tm.bars if not b.pickup)
    # hits exactly at 16ths of each (different-length) beat, jittered by 10 ms
    rng = np.random.default_rng(0)
    hits, truth = [], []
    for i in range(len(beats) - 1):
        for s in range(4):
            t = beats[i] + s / 4 * (beats[i + 1] - beats[i])
            hits.append((t + rng.uniform(-0.01, 0.01), "HH", 80))
            truth.append((i // 4, i % 4, s))
    cells = quantize_hits(hits, tm, subs_per_beat(16))
    assert [(c.bar, c.beat, c.sub) for c in cells] == truth
    assert max(abs(c.error) for c in cells) <= 0.0101
    # a fixed-BPM grid with the median tempo gets many of them wrong (why a tempo map is needed)
    fixed = TempoMap.constant(tm.median_bpm(), beats[0], 4, beats[-1] + 1)
    wrong = sum((c.bar, c.beat, c.sub) != tr for c, tr in
                zip(quantize_hits(hits, fixed, 4), truth))
    assert wrong > len(truth) // 4


def test_resolutions_and_merge():
    tm = TempoMap.constant(100, 0.0, 4, 10)
    ibi = 0.6
    hits = [(0.0, "BD", 100), (ibi / 8 * 0.9, "HH", 70), (ibi / 8 * 1.1, "HH", 90)]
    c32 = quantize_hits(hits, tm, subs_per_beat(32))
    assert [(c.lane, c.sub) for c in c32] == [("BD", 0), ("HH", 1)]   # both HH merge into 32nd #1
    assert c32[1].velocity == 90
    c8 = quantize_hits(hits, tm, subs_per_beat(8))
    assert [(c.lane, c.sub) for c in c8] == [("BD", 0), ("HH", 0)]
    assert subs_per_beat(12) == 3                                      # eighth-note triplets
    # max_error_subs drops hits far from any cell
    assert len(quantize_hits([(ibi / 8, "SD", 90)], tm, 2, max_error_subs=0.2)) == 0


def test_three_four_and_pickup():
    beats = 0.2 + 0.5 * np.arange(40)
    downbeats = beats[2::3]                                 # 2-beat pickup, then 3/4
    tm = TempoMap.from_beats(beats, downbeats, duration=20.5)
    assert tm.bars[0].pickup and tm.bars[0].index == -1
    assert all(b.beats == 3 for b in tm.bars)
    assert tm.to_bbs(beats[0], 4) == (-1, 1, 0)             # first beat = 2nd beat of pickup bar
    assert tm.to_bbs(beats[2], 4) == (0, 0, 0)
    assert tm.to_bbs(beats[5], 4) == (1, 0, 0)


def test_meter_change_and_downbeat_repair():
    # 4 bars of 4, then 4 bars of 3
    idx = [0, 4, 8, 12, 16, 19, 22, 25, 28]
    assert _bar_lengths(idx, 4) == [4, 4, 4, 4, 3, 3, 3, 3]
    # missed downbeat (gap 8) is split, spurious one (gaps 1+3) is dropped
    assert _bar_lengths([0, 4, 12, 13, 16, 20], 4) == [4, 4, 4, 4, 4]
    beats = 0.5 * np.arange(1, 40)
    tm = TempoMap.from_beats(beats, beats[idx])
    assert [b.beats for b in tm.bars if 0 <= b.index < 8] == [4, 4, 4, 4, 3, 3, 3, 3]
    assert tm.to_bbs(beats[19], 4) == (5, 0, 0)


def test_fallback_without_downbeats():
    beats = 1.0 + 0.5 * np.arange(32)
    # kick on beats 1 and 3, snare on 2 and 4, but the track starts on beat 4 (index 0 is a snare beat)
    kicks = beats[1::2]
    snares = beats[0::2]
    # with meter 4: bars start at indices 1, 5, 9, ...  (kick on 1, kick on 3 -> tie broken by snare on 2/4)
    assert infer_downbeat_phase(beats, 4, kicks, snares) in (1, 3)
    kicks_one = beats[1::4]                                    # kick only on beat 1
    assert infer_downbeat_phase(beats, 4, kicks_one, snares) == 1
    tm = TempoMap.from_beats(beats, None, kicks=kicks_one, snares=snares, duration=18)
    assert "phase-inferred" in tm.source
    assert tm.to_bbs(beats[1], 4) == (0, 0, 0)
    tm0 = TempoMap.from_beats(beats, None, duration=18)          # no hints: first beat = downbeat
    assert tm0.to_bbs(beats[0], 4) == (0, 0, 0)
    # no beats at all: constant 120 BPM grid
    tmn = TempoMap.from_beats([], None, duration=10)
    assert abs(tmn.median_bpm() - 120) < 1e-6


def test_grid_covers_track_edges():
    beats = 3.0 + 0.5 * np.arange(10)                         # tracker found beats only in 3..7.5 s
    tm = TempoMap.from_beats(beats, beats[::4], duration=12)
    assert tm.times[0] <= 0.0 + 0.5 and tm.times[-1] >= 12 - 0.5
    assert abs(tm.position(0.0) - (-6)) < 1e-9                # extrapolated at the edge tempo
    lines = tm.grid_lines(2, 0, 12)
    assert lines[0][0] >= 0 and sum(1 for _, lv in lines if lv == 0) >= 5


def test_overrides():
    beats = accel_beats(48)
    tm = TempoMap.from_beats(beats, beats[::4], duration=beats[-1] + 0.5)
    # phase +1: bar 1 now starts one beat later
    tp = apply_overrides(tm, {"phase": 1})
    assert abs(tp.time(0) - beats[1]) < 1e-9 and tp.to_bbs(beats[5], 4) == (1, 0, 0)
    tp2 = apply_overrides(tm, {"phase": -1})
    assert abs(tp2.time(0) - tm.time(-1)) < 1e-9
    # double tempo: twice the beats, bar 1 downbeat unchanged
    td = apply_overrides(tm, {"tempo_factor": 2})
    assert abs(td.time(0) - beats[0]) < 1e-9 and abs(td.time(1) - (beats[0] + beats[1]) / 2) < 1e-9
    assert abs(td.median_bpm() / tm.median_bpm() - 2) < 0.01
    th = apply_overrides(tm, {"tempo_factor": 0.5})
    assert abs(th.time(1) - beats[2]) < 1e-9
    # meter override
    t3 = apply_overrides(tm, {"meter": 3})
    assert t3.to_bbs(beats[3], 4) == (1, 0, 0)
    # manual BPM + offset replaces the map; nudge shifts every grid time
    tmn = apply_overrides(tm, {"bpm": 90, "first_downbeat": 0.25, "nudge": 0.01})
    assert abs(tmn.time(0) - 0.26) < 1e-9 and abs(tmn.median_bpm() - 90) < 1e-6
    assert apply_overrides(tm, {}) is tm


def test_json_roundtrip_and_midi_events():
    beats = accel_beats(24)
    tm = TempoMap.from_beats(beats, beats[2::4], duration=beats[-1])
    tm2 = TempoMap.from_json(tm.to_json())
    assert np.allclose(tm2.time([0, 1.5, 7.25]), tm.time([0, 1.5, 7.25]), atol=1e-4)
    assert tm2.bars == tm.bars
    start, tempos, sigs = tm.midi_events(480)
    assert tempos[0][0] == 0 and sigs[0] == (0, 4, 4)
    # integrating the MIDI tempo map from tick 0 reproduces the audio time of bar 1
    p0 = tm.bars[0].start
    t, tick_prev, us_prev = start, 0, tempos[0][1]
    target_tick = int(-p0 * 480)
    for tick, us in tempos[1:]:
        if tick > target_tick:
            break
        t += (tick - tick_prev) / 480 * us_prev / 1e6
        tick_prev, us_prev = tick, us
    t += (target_tick - tick_prev) / 480 * us_prev / 1e6
    assert abs(t - tm.time(0)) < 1e-3


if __name__ == "__main__":
    import sys
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:  # noqa: BLE001
                fails += 1
                print("FAIL", name, repr(e))
    sys.exit(bool(fails))
