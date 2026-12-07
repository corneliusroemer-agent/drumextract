## Grid and exports in JavaScript: parity with Python

**Result:** `grid.js` + `export.js` (plain ES modules, no dependencies, browser and node) give output identical to `drumextract/grid.py` + `export.py` in all 238 test cases. Grid JSON, tempo map, quantized cells, MIDI tempo events, tab, MusicXML, and raw and quantized MIDI bytes all match. There are 0 differences.

Files (in `09-browser-adtof/`):
- `grid.js`: TempoMap (`fromBeats(beats, downbeats, {meter, duration, kicks, snares, source})`, `constant`, `fromJSON`, `toJSON`, `position`, `time`, `barOf`, `toBBS`, `fromBBS`, `bpmAt`, `medianBpm`, `gridLines` → `[[t, level]]`, `midiEvents` → `[start, [[tick, us]], [[tick, num, den]]]`), `applyOverrides(tm, ov, duration)` (Python key names), `quantizeHits`, `inferDownbeatPhase`, `subsPerBeat`. It also exports the Python-semantics helpers `roundHalfEven`, `pyRound`, `pyFormat`, `percentile` and `interp`.
  - Bar: `{index, start, beats, pickup}`.
  - Hit: `{t, lane, vel}` (the hits.json form; vel defaults to 90).
  - Cell: `{bar, beat, sub, lane, velocity, time, gridTime}`.
- `export.js`: `cleanSettings(body, analysis)`, `tempoMap(analysis, settings)` → `[tm, settings]`, `gridFrom(analysis, settings)` (the server's `grid` JSON), `midiBytes(hits, analysis, settings, {quantize})` → `Uint8Array`, `asciiTab(hits, analysis, settings)`, `musicxml(hits, analysis, settings, title)`. It includes a small SMF writer.
- `parity_run.mjs` (JS side) and `test_grid_parity.py` (Python side, driver and comparison).

Rerun (about 95 s, almost all of it in Python):
```
cd ~/work/drumextract && .venv/bin/python investigation/2026-12-06-drumextract/09-browser-adtof/test_grid_parity.py
```

### Inputs

There are 11 analyses × 20 settings = 220 export cases, plus 18 direct `from_beats` cases, for 238 in total.

**Analyses:**
- The demo job `dc05334c1a20` (990 hits), run three ways:
  - with its stored `tempo_map`;
  - without it (`from_beats` from `beats`/`downbeats`);
  - with `downbeats: []` (phase default).
- 8 synthetic beat lists, each with synthetic hits (jitter, flams, accents ≥110):
  - a 96→132 BPM ramp;
  - missing plus spurious downbeats;
  - a 2-beat pickup;
  - 3/4 with a 2-beat bar and a 5-beat gap;
  - 7/4;
  - a late first beat with unrounded times, duplicate beats and beats closer than 30 ms;
  - no downbeats;
  - a single beat (the constant-120 fallback).

**Settings:**
- default, the stored `settings.json`, resolution 8/12/24/32;
- `tempo_factor` 2 and 0.5, meter 3 and 7, phase +1 and −2, nudge 0.03;
- fixed mode with 111.11 BPM and first downbeat 1.12, and fixed mode with the analysis bpm and origin;
- `auto` (with other keys that must be dropped);
- 3 combinations: tf2+phase+meter3+res12; fixed 87.3/0.4567 with nudge −0.02, phase −1 and res24; tf0.5+phase −3+nudge 0.011+res32;
- out-of-range values (resolution 10, tf 3, meter 9, phase 12, nudge 2, bpm 900).

**Direct cases:** `TempoMap.from_beats` with no downbeats, where the bar phase is inferred from kicks and snares. Hits are generated with the backbeat at phase 0–3 on the ramp and pickup lists, plus the demo hits. Each is run with and without `{phase: 1, tempo_factor: 2}`.

**Per-case probes:** `position`, `time`, `toBBS`, `fromBBS` and `bpmAt` at edge times (−1.3 s, 0, the duration, the duration + 2.7 s) and at sampled hit times.

### Results (identical / different)

| Output | Identical | Different |
|---|---|---|
| grid JSON (`grid_from`: settings, cells, summary) | 220 | 0 |
| MIDI raw bytes (pretty_midi) | 220 | 0 |
| MIDI quantized bytes (mido) | 220 | 0 |
| ASCII tab text | 220 | 0 |
| MusicXML text | 220 | 0 |
| tempo map JSON after overrides | 238 | 0 |
| quantized cells (all 7 fields, exact floats) | 238 | 0 |
| `midi_events` | 238 | 0 |
| `grid_lines` | 238 | 0 |
| `median_bpm` | 238 | 0 |
| probes | 238 | 0 |
| `infer_downbeat_phase` | 18 | 0 |

**Test sensitivity check.** I replaced the Python rounding in a copy of `grid.js` with JS-native `Math.round` / `toFixed`. That copy produces differences in 10 grid, 18 raw MIDI, 16 quantized MIDI, 16 tab, 16 MusicXML and 19 cell cases. So exact ties do occur in these inputs, and the harness catches them. In a second copy, sorting raw-MIDI notes by tick only, without pretty_midi's pitch and velocity ordering, breaks 200 of 220 raw MIDI files.

### What the port must reproduce

- **Rounding.** Python `round()` and numpy `rint` round half to even; `roundHalfEven` reproduces this. `round(x, n)` and `f"{x:.nf}"` are correctly rounded on the exact binary value, with exact ties going to even. `pyFormat` uses `toFixed(100)` (exact for |x| < 1e21), then BigInt rounding with ties to even. Plain `toFixed` rounds ties away from zero.
- **numpy.** `np.interp` uses `slope*(x-xp[j])+fp[j]` and returns `fp[j]` exactly on a knot. `np.median` takes the mean of the two middle values. `np.percentile` (linear) evaluates `b - d*(1-g)` when `g ≥ 0.5`. `Counter.most_common(1)` and `np.argmax` both pick the first maximum on a tie.
- **Raw MIDI (pretty_midi 0.2.11).**
  - Resolution is 220, and the tempo is `int(6e7/(60/(tick_scale*220)))`.
  - `time_to_tick` is `round(t/tick_scale)` (0 for t ≤ 0).
  - Track 0 is set_tempo, time_signature 4/4 (24, 8), then end_of_track with delta 1.
  - The drum track is track_name, program change `C9 00`, then note_on/velocity-0 pairs sorted by (tick, pitch·256 + velocity), then end_of_track with delta 1.
  - pretty_midi's comparator treats track_name as equal to everything at tick 0, but nothing sorts before it, so a stable key sort reproduces CPython's timsort result.
- **MIDI encoding (mido 1.3.3).** mido uses running status for channel messages and resets it after meta messages. The quantized drum track alternates `99`/`89`, so running status rarely applies there.

### Caveats

- **JSON spelling.** Python writes integral floats as `1.0`, while JS `JSON.stringify` writes `1`. Values compare equal after parsing, but the JSON text differs in 204/220 grid cases (for example `"nudge": 0.0`, `"t": 2.0`). This does not matter to consumers. The browser never sees Python's JSON text. Key order in `settings` follows Python's DEFAULTS order.
- **Not covered by the tests.**
  - Error paths: no case raised. Inputs that would raise in Python (for example a TempoMap with fewer than 2 anchors) throw in JS, but those paths were not compared.
  - Times ≥ 1e21 s (not meaningful).
  - Non-ASCII MIDI track names (the name is always "Drums").
  - Hit velocities above 127. mido raises on these; JS writes the byte unchecked.
- **Speed in node 20** (demo job, 179 s, 990 hits): `gridFrom` 9.9 ms, raw MIDI 6.4 ms, quantized MIDI 6.5 ms, tab 2.8 ms, MusicXML 7.4 ms.
