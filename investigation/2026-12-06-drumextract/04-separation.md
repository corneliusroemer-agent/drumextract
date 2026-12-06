# 04 Separation settings on 4 CPU cores (partial: stopped early by the coordinator)

## Answer up front

- **Default: keep `htdemucs`, shifts=1, overlap=0.25**, which is the same computation as v0.2's CLI call. Run it in-process through `04-separation/sepcore.py` so the model stays loaded and a progress callback is available. No setting was measured to beat it on quality, because the SDR runs were not done.
- **`--two-stems drums` saves no compute.** In demucs 4.0.1 the full 4-source model always runs, and `no_drums` is the sum of bass, other and vocals (`separate.py` L205-216). The timings agree: full 4-stem took 34.1 s and two-stem took 43.4 s / 74.6 s on the same clip, all inside contention noise.
- **Candidate "high quality" option, untested: `htdemucs_ft` drums sub-model only, at 1x cost instead of 4x.** `htdemucs_ft` is a bag of 4 models whose weight matrix is the identity (`remote/htdemucs_ft.yaml`), so its drums output comes only from sub-model 0 (`f7e0c4bc`). Running that one model gives the bag's exact drums estimate (only the random shift differs) for about htdemucs cost. In that mode `no_drums = mix - drums`. This is implemented as preset `hq` in `sepcore.py`, but neither its quality nor its speed was measured.
- **Peak RSS is about 1.3 GB** for a 30 s clip in every CLI variant measured (1269–1295 MB).
- **MDBDrums drum tracks cannot be used for waveform SDR.** The least-squares gain of the drum track inside the mix ranges from −0.07 to 3.17 across the 23 items, so the drum tracks are not level- or phase-matched to the mixes. Use MDBDrums only for downstream onset F-measure. For SDR, use the MUSDB18 7 s test excerpts (prepared, see below).

## Measured: CLI on the 30 s clip (`data/baseline/clip30.wav`), heavy lock held, 4 threads

| label | args | wall s | CPU s | peak RSS MB | load avg before |
|---|---|---|---|---|---|
| base_2s_s1 | `-n htdemucs --two-stems drums` | 43.4 | – | 1295 | 4.2 |
| base_2s_s1_rep | same | 74.6 | – | 1290 | 7.4 |
| full4_s1 | `-n htdemucs` (4 stems) | 34.1 | – | 1269 | 2.0 |
| 2s_s0 | `--shifts 0` | 74.4 | 184.4 | 1279 | 4.0 |

The wall times are dominated by contention. Other agents ran unlocked CPU work during these runs (madmom, the v0.2 runner, Chromium), with load averages of 2–7.4. The brief's quiet-box figure of 36–38 s for the baseline is still the best number available. The 43 → 75 s spread on identical runs is larger than any difference between settings, so this table does not rank them. I added CPU seconds to `bench_cli.py` midway because they are more robust under load. Only `2s_s0` has a CPU figure: 184 s CPU for 30 s of audio, about 6 core-seconds per audio-second.

## Code facts relevant to settings (demucs 4.0.1, read from source)

- `--shifts` (CLI default 1). Each shift is one extra full pass, so cost scales linearly. Shifts 0 and 1 cost about the same: shift 1 is a single pass on input padded by 0.5 s.
- `--overlap` (default 0.25). The number of chunks is about length / ((1 − overlap) × 7.8 s), so 0.1 is about 17 % cheaper than 0.25 and 0.5 is 1.5x as expensive.
- `--segment` takes an int, and htdemucs allows at most 7.8 s, so only shorter segments are possible: more chunks and no speed gain.
- `-j N` runs chunks on a thread pool on top of torch's 4 intra-op threads. On 4 vCPUs it oversubscribes. Not measured.
- `--mp3` / `--float32` only change the output writer. The default writer is 16-bit with `clip=rescale`, which rescales each stem independently if it peaks above 1 and so breaks `drums + no_drums == mix`. `sepcore.write_pair` applies one shared gain to both stems instead.

## In-process API (question 3): `04-separation/sepcore.py`

`separate(path, outdir, progress_cb, preset) -> (drums.wav, no_drums.wav)`.

- **Model caching:** `get_separator()` caches the model per process. The load took 0.45 s warm and 2.4 s under load.
- **Progress:** demucs 4.0.1 on PyPI has no `demucs.api`; that module exists only in the unreleased git 4.1. `sepcore` therefore temporarily swaps `demucs.apply.tqdm` for a shim that reports a monotonic fraction over all passes (sub-models × shifts). A module lock makes this safe for one job at a time.
- **Audio loading:** decodes through an `ffmpeg … -f f32le -` pipe. `demucs.audio.AudioFile` needs `ffprobe`, which the imageio-ffmpeg build lacks.
- **Test status:** run only partially. The callback fired at 16.7 % after 16.6 s (the first of 6 chunks), which shows the progress mechanism works. The run was killed at the coordinator's request before it finished, so writing the output files and the warm second run are untested.

## Data prepared (not yet used)

- **MUSDB18 7 s excerpts.** Source: Zenodo record 3270814, `MUSDB18-7-STEMS.zip`, 147 MB, sha256 `365f66ac…87df3`. Licence: CC BY 4.0 on the Zenodo record; the underlying MUSDB18 tracks carry their own, partly non-commercial, licences. The 50 test excerpts are decoded by `prep_musdb7.py` to `data/separation/musdb7/tNN/{mix,drums,bass,other,vocals}.wav`. Because the source is AAC, the mix differs from the sum of its stems by about −23 dB, which limits how precisely SDR can be measured.
- **Long test track.** `data/separation/long_musdb50_{mix,drums}.wav` concatenates all 50 excerpts into 340 s with ground truth: one long-track test with a reference.

## Not run (scripts ready in `04-separation/`)

- SDR evaluation (`eval_sdr.py musdb7 htdemucs_s0 htdemucs_s1 htdemucs_s2 ftdrums_s1 …`, plus the `musdb7cat` set for overlap and segment): **no quality numbers exist.**
- CLI timings for `--shifts 2`, overlap 0.1/0.5, `--segment 4`, `-j 2/4`, `--mp3`, `--float32` and `htdemucs_ft` (`run_cli_bench.sh`). The `htdemucs_ft` weights are downloaded (4 × 84 MB in `~/.cache/torch/hub/checkpoints`).
- The long-track (340 s) timing and RSS run.
- Stems for MDBDrums under `data/eval/stems/<config>/` and `stems_index.json`: **not written.** Topic 01's `demucs_stems.sh` plans `data/eval/stems/htdemucs/`. `eval_sdr.py mdb ftdrums_s1 --save-stems` would add the hq variant.
- The downstream transcription probe (`probe_transcription.py <stems_name>`).
- Codec size and decode benchmark (`codec_bench.py`). The first run failed because Chromium lacked `libnspr4.so`; the script now reuses topic 05's `data/player/syslibs`. Topic 05's `results/decode.json` already has browser decode times for a 300 s track: wav 52.9 MB, 0.5–1.8 s; flac 20.3 MB, 0.36–0.39 s; opus 4.3 MB, 1.4–3.2 s; mp3 7.2 MB, 0.7–1.9 s. Decoded PCM uses about 106 MB per track regardless of codec. On a localhost/SSH forward, **FLAC is the best streaming format**: 2.6x smaller than wav and decodes fastest. Opus/MP3 matter only on slow links.

## Open questions

- The quality gain of the `ftdrums` sub-model and of shifts=2 over htdemucs shifts=1 on MUSDB test is unmeasured.
- Whether MedleyDB/MDBDrums songs were in the Demucs training data (MUSDB18 train includes MedleyDB tracks), which would inflate downstream scores on MDBDrums.
