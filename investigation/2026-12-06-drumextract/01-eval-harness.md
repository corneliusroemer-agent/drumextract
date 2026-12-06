# 01 Test data and evaluation harness

## Questions

1. Which annotated drum datasets can be downloaded here and used for local evaluation, and under which licence?
2. Build `data/eval/` (manifest + ref JSONs, lanes BD/SD/HH/TT/CY).
3. Provide `evaluate.py` (importable + CLI) and a runner for the v0.2 classifier.
4. Baseline numbers for v0.2 on ground-truth drum-only audio and on the full mix; Demucs stems for a few mixes.

## Answer

- **Eval set: 87 tracks with full mix + drum-only audio + 5-lane onset refs, 82.7 min in total.**
  - 23 MDB Drums tracks (real MedleyDB songs, 21.8 min).
  - 64 ENST-Drums minus-one sequences (60.9 min): real drummers playing to an accompaniment, mixed here.
  - A separate drum-only set of 95 IDMT-SMT-Drums loops (24 min, BD/SD/HH only) is in `manifest_drumsonly.json`.
- **All three datasets are non-commercial licences.** MDB is CC BY-NC-SA 4.0; ENST and IDMT are CC BY-NC-ND 4.0, and ENST is limited to research use. Local evaluation is fine. The audio must not ship with the app, and ENST/IDMT may not be redistributed in modified form (our ENST mixes are derivatives, so keep them local).
- **v0.2 baseline, micro F, 50 ms window (BD / SD / HH, then macro):**

| v0.2 input | set | BD | SD | HH | macro BD/SD/HH | TT | CY |
|---|---|---|---|---|---|---|---|
| ground-truth drum-only | MDB (23) | 0.848 | 0.773 | 0.550 | **0.724** | 0 | 0 |
| full mix | MDB (23) | 0.466 | 0.494 | 0.063 | **0.341** | 0 | 0 |
| ground-truth drum-only | ENST (64) | 0.703 | 0.550 | 0.328 | **0.527** | 0 | 0 |
| full mix | ENST (64) | 0.503 | 0.358 | 0.098 | **0.320** | 0 | 0 |
| ground-truth drum-only | all 87 | 0.727 | 0.620 | 0.390 | **0.579** | 0 | 0 |
| full mix | all 87 | 0.494 | 0.402 | 0.090 | **0.329** | 0 | 0 |
| drum-only loops | IDMT (95) | 0.813 | 0.882 | 0.714 | **0.803** | – | – |

v0.2 has no TT/CY output, so those lanes score 0 by construction. Macro over all five lanes: 0.347 on drum-only and 0.197 on the mix (all 87 tracks). The hi-hat lane is the weakest: recall is 0.27 on drum-only and 0.05 on the mix, with precision 0.6–0.7. In the app, v0.2 runs on a Demucs stem, so its real-world score lies between the mix and drum-only rows; see the Demucs section below.

## Data layout (`~/work/drumextract/data/eval/`)

```
manifest.json            87 items: mdb_* (23), enst_* (64); each has mix + drums
manifest_drumsonly.json  95 idmt_* items, "mix": null
audio/{mdb,enst,idmt}/   <id>_mix.wav, <id>_drums.wav (44.1 kHz PCM16; idmt: <id>.wav)
ref/{mdb,enst,idmt}/<id>.json   {"BD": [...], "SD": [...], "HH": [...], "TT": [...], "CY": [...]} seconds, sorted
stems/htdemucs/<id>/{drums,no_drums}.wav   Demucs htdemucs two-stem (only for some items; see below)
```

Item fields: `id, mix, drums, ref, source, license, duration`. ENST items also have `mix_note`. Items with a Demucs stem have `demucs_drums` and `demucs_no_drums`. Every ref JSON has all five keys, possibly empty; IDMT refs have only BD/SD/HH.

Raw downloads are in `~/work/drumextract/data/eval-harness/` (MDBDrums clone 3.2 GB, ENST tar.zst 9.6 GB plus the extracted wet_mix/accompaniment/annotation, IDMT zip 287 MB). `data/eval/` is 1.7 GB.

### Lane mapping

| Lane | MDB Drums (21-class *subclass* files) | ENST-Drums labels | IDMT |
|---|---|---|---|
| BD | KD | bd | KD |
| SD | SD, SDB (brush), SDD (drag), SDF (flam), SDG (ghost), SDNS (snares off), SST (side stick) | sd, sd-, rs (rimshot), cs (cross-stick) | SD |
| HH | CHH, OHH, PHH (pedal) | chh, ohh | HH |
| TT | HFT, HIT, MHT, LFT | lt, mt, lmt, lft, mtr, ltr | – |
| CY | CRC, CHC (china), RDC, RDB (bell), SPC | rc*, cr*, ch*, spl*, c1, c4 | – |
| dropped | TMB (tambourine, 32 onsets) | cb (cowbell, 680), sweep (7), sticks (7) | – |

MDB's 6-class files put side stick (SST) and tambourine together in "OT". I used the subclass files so that side stick goes to SD, as the brief requires. Pedal hi-hat (PHH, 523 onsets in MDB) is in HH, and v0.2 hardly ever detects it.

### How the ENST mixes are built

ENST ships each minus-one sequence as `wet_mix` (stereo drum mix) and `accompaniment` (stereo backing track, 44.1 kHz).
- mix = wet_mix + accompaniment at 0 dB each, trimmed to the shorter file.
- A mix that would clip is scaled to a -1 dBFS peak; this is recorded in `mix_note`.
- drums = the wet_mix.

The accompaniment is MIDI-rendered backing, not a produced song, so these mixes are easier than real records in places (no reverb/mastering glue) and harder in others (drums are not mixed on top). Use MDB as the "real song" headline and ENST to add volume.

### Annotation sanity check

The median offset of v0.2 estimates against the references (matched pairs on drum-only audio) is consistent across datasets:
- MDB: BD +10.0, SD +8.3, HH +12.6 ms.
- ENST: BD +17.1, SD +12.4, HH +19.9 ms (IQR BD 12.9–23.0 ms).

The positive offset is v0.2's onset-detection latency (librosa peak picking, 128-hop at 22.05 kHz). It is not a reference misalignment, because it has the same sign and similar size on all three datasets. It does use 10–20 ms of the 50 ms window, so a model with better timing gains some F from that alone.

## Harness (`01-eval-harness/`)

- `evaluate.py`
  - `evaluate(pred, ref, window=0.05)` returns `{lane: {f, p, r, n_ref, n_est, tp}}` for every lane present in `ref`. The matching is `mir_eval.util.match_events`, the same as `mir_eval.onset.f_measure`, and each result is asserted equal to it.
  - A lane missing from `pred` counts as zero estimates.
  - A lane with n_ref = n_est = 0 gives `nan` and is excluded from means. That way MDB tracks without a ride do not score a free 1.0.
  - Times are de-duplicated with `np.unique`.
  - CLI: `python evaluate.py --preds DIR [--manifest M] [--prefix mdb_|enst_|idmt_] [--ids a,b] [--window 0.05] [--json OUT] [--quiet]`. It prints the micro table (TP/FP/FN summed over tracks), macro F over BD/SD/HH, macro over all five lanes when TT/CY are in the refs, then per-track F. `--json` writes everything, including per-track counts; NaN is written as JSON `NaN`, which Python reads.
- `run_v02.py --input {drums,mix,demucs_drums} --out DIR [--manifest M] [--ids ...]` runs `v02-original/engine.py::analyze` and writes `DIR/<id>.json` and `DIR/_timing.json`. Items without the chosen input are skipped.
- `convert_mdb.py`, `convert_enst.py`, `convert_idmt.py` rebuild `data/eval/` from the raw downloads. Manifest writes are atomic (tmp + rename) and keep existing `demucs_*` fields.
- `demucs_stems.sh ID...` runs htdemucs two-stem under `flock .heavy.lock` into `stems/htdemucs/<id>/`. `add_demucs_field.py` then adds the paths to the manifest, and can be rerun after anyone adds stems.
- `preds/v02_{drums,mix,idmt_drums,demucs}/`: v0.2 predictions. `results_v02_*.json`: full results.

Reproduce:
```
cd ~/work/drumextract
P=.venv/bin/python; D=investigation/2026-12-06-drumextract/01-eval-harness
$P $D/convert_mdb.py; $P $D/convert_enst.py; $P $D/convert_idmt.py
$P $D/run_v02.py --input drums --out $D/preds/v02_drums
$P $D/run_v02.py --input mix   --out $D/preds/v02_mix
cd $D && ../../../.venv/bin/python evaluate.py --preds preds/v02_mix --prefix mdb_
```

v0.2 runtime: 65.3 s for all 23 MDB drum-only files (21.8 min of audio, about 0.05 RTF) and 57.4 s on the mixes.

## Demucs stems (htdemucs two-stem)

Stems were made for **3 items only: `mdb_Punk`, `mdb_Rockabilly`, `mdb_Britpop`**. Each has `demucs_drums` and `demucs_no_drums` in the manifest. The run was stopped on the coordinator's wrap-up request before `mdb_FunkJazz` and `mdb_Disco`. Command: `demucs_stems.sh <ids>` (htdemucs, `--two-stems drums`, CPU, `-j 1`, inside `flock`). Wall times were 533 / 817 / 542 s, but those include waiting for the shared lock, so they say nothing about Demucs speed.

v0.2 on those 3 tracks (91 s of audio), micro F:

| v0.2 input | BD | SD | HH | macro BD/SD/HH |
|---|---|---|---|---|
| ground-truth drum-only | 0.702 | 0.907 | 0.547 | 0.719 |
| **htdemucs drum stem (what the app does)** | 0.524 | 0.855 | 0.518 | **0.632** |
| full mix | 0.576 | 0.529 | 0.015 | 0.373 |

On these tracks the Demucs stem recovers most of the gap between the mix and the clean drums: macro F is 0.632, against 0.719 on ground-truth drums. BD is the exception, falling from 0.70 to 0.52, with more false kicks: P drops from 0.73 to 0.50. Three tracks is a small sample, so treat this as an indication only. Results are in `results_v02_{drums,demucs,mix}_demucs3.json`. To add stems: `demucs_stems.sh ID...`, then `add_demucs_field.py`, then `run_v02.py --input demucs_drums`.

## Datasets considered

| Dataset | Source / version | Licence | Content | Status |
|---|---|---|---|---|
| MDB Drums | github.com/CarlSouthall/MDBDrums @ b29e2d63c3a023506f4bf353c5b2e8a558eed135 | CC BY-NC-SA 4.0 (README) | 23 MedleyDB songs, full mix + drum-only + multitracks, 7994 onsets, 6/21 classes, beats | **used** (headline set) |
| ENST-Drums public | Zenodo doi:10.5281/zenodo.21506051 (`enst_drums_v1_1.tar.zst`, 9.6 GB, published 2026-07-23) | CC BY-NC-ND 4.0, research only, cite Gillet & Richard ISMIR 2006 | 3 drummers, 8-channel + wet/dry mixes, 64 minus-one sequences with accompaniment, full annotations | **used**: 64 minus-one items, mixed here |
| IDMT-SMT-Drums V2 | Zenodo doi:10.5281/zenodo.7544164 (v1.0.0) | CC BY-NC-ND 4.0 | 95 annotated drum loops (Real/Wave/Techno), KD/SD/HH only, no music | **used** as separate drum-only manifest |
| MUSDB18 / -HQ | Zenodo 3338373 (22.7 GB, "other-nc") | academic/NC | separation stems, no drum onsets | not used (topic 04 territory, no annotations) |
| StemGMD | Zenodo 7860223/7882857 | CC BY 4.0 | >100 GB synthetic isolated drum stems from GMD MIDI | not used: too big, synthetic, no mix |
| STAR Drums | Zenodo 15690078 | BSD-3-Clause | 64 GB full + 97 MB preview, synthetic ADT set | not checked further; its permissive licence makes it worth a look for anything that must ship |
| DREANSS | Zenodo 1290739 | CC BY-NC 4.0 | annotations only (38 kB), audio elsewhere | not used |

IDMT subsets, v0.2 macro F (BD/SD/HH): RealDrum 0.822, WaveDrum 0.822, TechnoDrum 0.671. Hi-hat recall is again the weak point (0.42 on RealDrum, with precision 1.00).

## Failures and caveats

- MDB's 80sRock, Beatles and Shadows have no hi-hat in the reference. They use ride or toms; Shadows has 118 CY onsets. The `nan` rule keeps these tracks from inflating the HH means.
- ENST mixes are synthetic sums (see above). Don't compare their absolute numbers with published ENST "accompanied" results, which use different accompaniment gains.
- The micro numbers are dominated by long tracks (ENST is 77 % of the onsets). Report MDB and ENST separately (`--prefix`) as well as combined.
- Licences: everything here is NC, and two of the three datasets are ND. That is fine for measuring, but no test audio from these sets can go into the app repo, screenshots or demos. A CC-BY or BSD test song is still needed for the deliverable demo job.

## Not run

- Demucs stems for `mdb_FunkJazz` and `mdb_Disco` (stopped at wrap-up) and for every ENST item.
- STAR Drums preview (BSD-3): only its listing was checked.
- MUSDB18 7 s samples: not downloaded, because they have no drum annotations.

## Open questions

- Should HH be split into closed/open/pedal, or CY into ride/crash? The refs keep only lanes; the raw subclass labels are in `data/eval-harness/` if needed.
- STAR Drums (BSD-3) preview could provide a redistributable demo and test song; not evaluated.
