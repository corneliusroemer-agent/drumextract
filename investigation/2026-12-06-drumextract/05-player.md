# 05 Frontend player: one Web Audio clock for 4 tracks, score, waveform, streaming

## Question

How should the browser player play the drum stem, the rest of the song (`no_drums`, -18 dB), the original mix and a synthesized transcription on one clock, with the score highlight locked to it, editable hits, a waveform, and streamed audio? Includes a working prototype and a Playwright test.

## Answer

- **Use `AudioBufferSourceNode`s on one `AudioContext`** (fetch + `decodeAudioData`), not one `<audio>` element per track. Every source starts at the same context time. Seek and speed changes restart all sources from the exact position the clock reaches at a shared start time 30 ms ahead. All three stems and the synth then stay sample-aligned: in a 175 s control run, the measured offset between sources and the context clock was 0.000 ms. The costs are memory (+113 MB of RSS per 5-minute stereo stem, as Float32) and a decode of about 0.5 s per stem. Playback speed also changes pitch, tape-style (0.75x is about 5 semitones lower). For checking whether a transcription lines up, that pitch change is acceptable. If users ask for pitch-preserving slow-down, add it later as a time-stretch AudioWorklet.
- **Media elements do not drift in Chromium, but they cannot be aligned.** An element routed through `MediaElementAudioSourceNode` is pulled by the Web Audio render thread, so its clock follows the context clock: drift was 0.000 ms over 148 s at 1.0x, and there was no trend over 163 s at 0.75x. The problems are elsewhere:
  - Start and seek offsets between elements cannot be controlled: 0 or 8.7 ms on a fast link, up to 29 ms after seeks on a 4 Mbit/s link, where seek latency was 430–460 ms.
  - There is no API to start an element at a given context time, so the synth would have to follow `currentTime`. Readings of `currentTime` from different elements disagree by 8–22 ms.
  - At 0.75x the pitch-preserving time-stretch moves each drum onset by ±15 ms (σ 10.5 ms). For an app whose purpose is checking timing, that rules media elements out.
- **The synth follows the same clock mapping.** A 25 ms timer schedules each hit at `ctxTimeOf(hit.t) = anchor.ctx + (hit.t - anchor.pos) / rate`, with a lookahead of 0.2 s (1.5 s when the tab is hidden). Measured lag between synth and stem onsets was 0.73 ms at both 1.0x and 0.75x. That equals the detector's resolution of one 32-sample block. The scheduled times matched the clock mapping exactly (error 0).
- **Highlight:** each `requestAnimationFrame` computes the position from the context clock, compensated for output latency through `getOutputTimestamp()`, then finds the cell by binary search on `cells[].t`. The position advanced at exactly 1.000000 per context second (0.750000 at 0.75x). The highlighted cell equalled the expected cell in 88–92% of samples and was never more than one cell off; the misses are samples taken in the same frame across a cell boundary. Under load, the context clock in headless Chromium ran 5% slower than `performance.now()` (0.947). This is why nothing may be timed from `performance.now()`.
- **Compute the waveform in the browser** from the decoded drum-stem buffer: 75–79 ms for 5 minutes at 200 peaks/s. The PCM is already in memory with the AudioBuffer design, so a separate server peaks file would add an endpoint and a cache with nothing gained. `Waveform.fromJSON()` accepts the same shape if the server ever sends peaks, for example for very long files.
- **Streaming:** serve the stems as files over HTTP and never as base64. Starlette 1.10's `FileResponse` already handles `Range` requests; `python -m http.server` does not, which is why `rangeserver.py` exists. With AudioBuffers each stem is downloaded whole, so file size matters more than Range support. **Deliver Ogg Opus at 160 kb/s to the player**: a 5:40 MUSDB mix is 6.9 MB instead of 60 MB as WAV. Decoded, Opus marker timing was sample-exact (0.000 ms offset), as were FLAC and MP3. FLAC (62% of WAV size on real music) is the lossless fallback. Keep WAV on the server for analysis.

## The prototype (`05-player-prototype/proto/`)

`index.html` + `player.js` (one ES module, 646 lines, no dependencies, no build step). To run it:

```
cd ~/work/drumextract/investigation/2026-12-06-drumextract/05-player-prototype
~/work/drumextract/.venv/bin/python make_test_audio.py           # numpy test audio -> data/player/, symlinks proto/media
~/work/drumextract/.venv/bin/python test_player.py               # serves proto/ on 127.0.0.1:8771, runs the test, stops the server
~/work/drumextract/.venv/bin/python -m http.server 8771 --bind 127.0.0.1 --directory proto   # manual use
```

Module boundaries, which the coordinator can reuse as they are:

| Export | Role | Key API |
|---|---|---|
| `AudioEngine` | One `AudioContext`; one bus (GainNode) per track; the clock | `load([{id,url,db,muted}], onProgress)`, `play/pause/toggle/seek(pos)/setRate(r)`, `setVolume(id,dB)`, `setMute(id,b)`, `positionAt(ctxT)`, `ctxTimeOf(pos)`, `audiblePosition()`, `on(fn)` events `play/pause/seek/rate/loaded/mix/ended` |
| `Synth` | Lookahead scheduler on bus `synth`; `VOICES` BD/SD/HH/TT/CY built from oscillators and noise | `new Synth(engine,{db})`, `setHits(hits)`, `log` (debug) |
| `renderHits` | Offline alternative: renders the hit list into an AudioBuffer in 4-second segments | `renderHits(hits, dur, sr)` |
| `Waveform` | min/max peaks | `fromAudioBuffer(buf, pps)`, `fromJSON({pps,min,max})`, `pathD(...)` |
| `Score` | SVG lane grid (CY/HH/TT/SD/BD rows), one SVG per row of N bars, cell widths equal within a bar (so a tempo map works), waveform drawn under each row on the same time-to-x mapping, highlight rectangle plus smooth playhead, follow-scroll | `setGrid(cells)`, `setHits(hits)`, `setWaveform(w)`, `update(pos)`, `toggle(cell, lane)`, callbacks `onEdit(hits, change)`, `onSeek(t)` |
| `createPlayer(root, opts)` | Transport, speed, 4-track mixer, rAF loop, debounced save | `opts = {stems:{drums,no_drums,mix}, hits:[{t,lane,vel}], cells:[{t,bar,beat,sub}], saveUrl \| onSave, peaks?}`, returns `{engine, synth, score, hits, setGrid(cells), setHits(hits), destroy()}` |

Design points:
- Clock: `position = anchor.pos + (ctxTime - anchor.ctx) * rate`. Play, seek and rate changes only move the anchor. A rate change keeps the previous anchor until the new sources start, so the position stays continuous.
- Speed change restarts the sources at the new rate rather than automating `playbackRate`. Automation applies at render-quantum boundaries (up to 2.9 ms off); a restart is sample-exact.
- Defaults: drums 0 dB, rest of song -18 dB, original muted, transcription -6 dB. The original is fetched only when it is first unmuted. A stem that arrives while playing starts in sync at the current position (tested), so the default memory cost is 2 stems.
- Edits: clicking a lane cell toggles a hit (`{t: cell.t, lane, vel: 100, src: 'user'}`). Clicking the bar-number strip or the waveform, or shift-clicking, seeks. After a toggle only that row is redrawn, the synth gets the new list, and after 400 ms the full list is POSTed as `{"hits": [...]}` to `saveUrl`. The server owns exports.
- Settings changes go through `player.setGrid(cells)`, which re-renders the score only. The test confirms the same `AudioBufferSourceNode` keeps playing and the position advances exactly with the context clock.
- Hits snap to their nearest cell for display only; hit times are never changed by the grid.

## Results

Environment: Chromium headless shell 159.0.8154.6 (Playwright 1.65.3), with the context at 44.1 kHz (fake audio device). The box was shared with Demucs runs from other topics, load average 4.4–6.0 on 4 vCPU, so decode times are noisy.

### Decode time and memory, 5-minute stereo 44.1 kHz file (`bench_run.py decode`, `results/decode.json`)

| Format | Bytes | decodeAudioData ms (5 runs, latest) | median | Marker offset |
|---|---|---|---|---|
| WAV 16-bit | 52.9 MB | 2382, 469, 434, 712, 1194 | 712 (earlier run: 486) | 0.000 ms |
| FLAC | 20.3 MB* | 607, 523, 463, 2589, 526 | 526 (earlier run: 422) | 0.000 ms |
| Opus 160k | 4.3 MB | 1945, 1876, 3060, 2269, 1891 | 1945 | 0.000 ms |
| MP3 192k (LAME) | 7.2 MB | 1203, 923, 841, 907, 995 | 923 | 0.000 ms |
| WAV into a 48 kHz context (resampled) | 52.9 MB | 1458, 1613, 1550, 1461, 2394 | 1550 | – |

\* The test signal is a sine plus noise, which FLAC compresses badly. On a real MUSDB mix (5:40, `data/separation/long_musdb50_mix.wav`) the sizes were WAV 60.0 MB, FLAC 37.4 MB (62%), Opus 160k 6.9 MB.

Memory, as RSS of the Chromium process tree:

| Step | MB |
|---|---|
| fetch 53 MB WAV, ArrayBuffer held | +52 (freed after GC) |
| decoded AudioBuffer held | **+112.7** (Float32 PCM expected 105.8; 115.2 if the context runs at 48 kHz) |
| buffer dropped | -101 |

Fetching from localhost took 245–403 ms. Peaks at 200/s from the decoded buffer took 75–79 ms (59,865 min/max pairs).

What this means for a 5-minute song: about 225 MB with drums and rest of song loaded, about 340 MB once the original is unmuted. A 10-minute song is about twice that. This is acceptable on a laptop. If it ever is not, decode at a 22.05 kHz context or downmix the original to mono.

### Drift: three `<audio>` elements → `MediaElementAudioSourceNode` → ChannelMerger → AudioWorklet click detector

The test file had an 8-sample click every 0.5 s. Click times were measured in context frames, run for 180 s, then 5 seeks followed (`bench_run.py drift ...`, `results/drift_*.json`).

| Run | Element clock vs context clock | Offset between elements | `currentTime` spread between elements | After seeks |
|---|---|---|---|---|
| media 1.0x | 0.000 ms over 148.5 s (298 clicks) | 0 / 8.71 ms, constant | median 8.7, max 11.5 ms | 0 or 8.7 ms; latency 0–58 ms |
| media 0.75x, `preservesPitch` | no trend: 30-s block means -14.7, -15.5, -15.2, -15.7, -15.4, -10.6 ms; per-onset jitter σ 10.5 ms (alternating -16.7/+13…16 ms) | 0 / 11.6 ms, max 30 ms | median 7.8, max 22.5 ms | 0 or 8.7 ms; latency 0–90 ms |
| media 1.0x, 4 Mbit/s throttled (CDP), seeks to unbuffered positions | 0.000 ms over 58.5 s | 0–29 ms | median 0, max 2.9 ms | 0–29 ms; **latency 430–461 ms** |
| **AudioBuffer 0.75x (control)** | **0.000 ms over 174.7 s** (263 clicks) | **0.000 ms** | – | – |

8.71 ms is 384 frames, which matches the pull granularity of the media path. Firefox and Safari were not measured; their media elements are not pulled by the context in the same way, which is one more reason not to depend on them.

### Prototype test (`test_player.py`, `results/test_player.json`, all 11 checks pass)

| Check | Result |
|---|---|
| load: 3 stems over `python -m http.server`, decoded | 168 ms (30-s stems), no page errors |
| highlight follows clock at 1.0x | position slope 1.000000 per context second (0.947 per wall second); highlighted cell = expected in 92% of 25 samples, max offset 1 cell; cell -1 → 37 |
| speed 0.75 via the UI | slope 0.750000; 88% exact, max 1 cell |
| synth vs stem onset lag (envelope cross-correlation) | 0.73 ms at 1.0x, 0.73 ms at 0.75x (resolution 0.73 ms); scheduled-time error 0 |
| seek to 20 s | position 20.18, cell 157 = expected |
| mute (RMS at master) | all muted 0.0; drums only 0.125 |
| lazy original | fetched, decoded and started while playing |
| BPM 120 → 100 while playing | same source node still playing, position advance = context advance (0.3599 s), 236 → 197 cells |
| click a TT cell, click again | hits 174 → 175 → 174; drawn; synth updated; 2 POSTs with 175 and 174 hits |
| 5-minute scale | score render 81 ms (2396 cells, 1740 hits, 38 rows), `update()` 0.66–0.9 ms per frame; offline synth render 300 s: 3.7 s (30 s: 0.31 s) |

Screenshots: `05-player-prototype/screenshots/01-playing-1x.png`, `02-playing-075x.png` (highlight and playhead in bar 5, waveform under each row), `03-after-edit.png` (user-added TT hit outlined).

## Method and files (`05-player-prototype/`)

- `make_test_audio.py`: numpy test audio, written to `data/player/` (not in the investigation dir):
  - 30-s drums / no_drums / mix at 120 BPM, with `hits.json` holding `hits` and `cells`
  - a 5-min song with one marker click at exactly 1.000 s, as WAV/FLAC/Opus/MP3 via ffmpeg
  - a 200-s click track
- `bench/bench.js`, `bench_run.py`: decode, memory and drift benchmarks. `run_drift_all.sh` runs the four drift runs (about 13 min). `rangeserver.py` is an `http.server` with single-range support, used for the media-element runs.
- `test_player.py`: the end-to-end test described above.
- **Chromium system libraries:** the headless shell needs `libnspr4, libnss3, libatk1.0-0t64, libatk-bridge2.0-0t64, libxdamage1, libxkbcommon0, libasound2t64, libatspi2.0-0t64`, which are not installed. Without sudo, I fetched them with `apt-get download` (no root needed), unpacked them with `dpkg-deb -x` into `~/work/drumextract/data/player/syslibs/`, and launched Chromium with `env={"LD_LIBRARY_PATH": ".../syslibs/usr/lib/x86_64-linux-gnu"}`. The coordinator's end-to-end test needs the same.

## What failed or was changed

- A single `OfflineAudioContext` holding all voices of a 5-minute hit list (about 5,000 nodes) did not finish in 2 minutes: Chromium processes every connected node on every render quantum, whether it has started or not. `renderHits` now renders 4-s segments and sums them (3.7 s for 5 min). The real-time `Synth` never has more than about 0.2 s of voices alive, so it is not affected.
- Playwright's default `--mute-audio` and the fake audio device did not stop rendering or the clock. They do mean output latency is synthetic (`outputLatency` 0.032 s), so latency compensation has not been tested against real hardware.

## Open questions

- Pitch at speed below 1: the AudioBuffer design is tape-style. A time-stretch worklet (e.g. a SoundTouch port, LGPL) would bring back transient smearing, the problem measured above for media elements. My suggestion is to leave it out unless users ask.
- Opus support in `decodeAudioData` on Safari was not checked. The server should offer `?fmt=opus|flac|wav`, and the client should pick using `canPlayType('audio/ogg; codecs=opus')`.
- The bandwidth of the user's SSH forward is unknown. At 4 Mbit/s, two Opus stems for a 5-minute song (about 12 MB) take about 25 s; as WAV they would take about 3.5 min.
