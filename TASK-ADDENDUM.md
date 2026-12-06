# Addendum to TASK.md: work as a coordinator with an investigation layout

TASK.md still defines the goals and deliverables. This changes how you work: you coordinate, parallel subagents (Agent tool, Opus) do the research and the measurements, and everything they find stays on disk.

## Layout

```
~/work/drumextract/investigation/2026-12-06-drumextract/
  00-synthesis.md            <- you write it last; links every report; the one entry point
  SUBAGENT_BRIEF_common.md   <- shared context, written before you start any subagent
  01-<slug>.md               <- one agent's report
  01-<slug>/                 <- that agent's scripts, small data samples, plots, eval output
  02-<slug>.md
  02-<slug>/
  ...
```

Top level: numbered reports, the brief, the synthesis, nothing else. The number is the topic. Large downloads (models, datasets, separated stems) go in `~/work/drumextract/data/` (gitignored), not in the investigation.

## Steps

1. Make the dir. **Measure the baseline yourself** first, with a few cheap calls: Python, torch, Demucs and ffmpeg versions; how long Demucs takes on a 30 s clip; what the demo video shows. Put real numbers in the brief, so no agent has to rediscover them.
2. **Write `SUBAGENT_BRIEF_common.md`**, 3–6 kB, containing:
   - the goal (from TASK.md)
   - **Established so far (do not redo)** as a table
   - exact paths
   - output rules: the report at the given path, a 5–10 line hand-back with that path, and scripts in the agent's own workdir so the work can be rerun
   - the constraints below
   - permission to fail ("not usable, here is why" is a result)
   - "fine is not a status": give numbers
   - each agent may start up to 2 sub-subagents
3. **Split into non-overlapping topics** and give each a number before you start any agent. A suggested split (adjust it to what the baseline shows):
   - 01 test data and evaluation harness: redistributable annotated drum audio, plus a mir_eval per-lane onset F-measure script that every other topic uses. Start this one first, or give its harness interface in the brief.
   - 02 drum transcription models runnable on CPU here: licences, weights, install, speed and accuracy against the 01 harness, compared with the v0.2 heuristic.
   - 03 beat, downbeat and tempo-map tracking: madmom, beat_this, librosa; accuracy and speed.
   - 04 separation: the htdemucs variants (`htdemucs`, `htdemucs_ft`, `--two-stems`, `--shifts`, segment size): time versus stem quality on 4 cores. Keep `no_drums` for the quiet-music overlay.
   - 05 frontend player design: one Web Audio clock for 4 tracks (drum stem, rest of song, original, synthesized transcription); sync under speed changes; streaming instead of base64. A small working prototype page in its workdir.

   Each prompt says to read the common brief first. It names the topic's questions, the scope fence ("02 owns models; leave beat tracking to 03"), the exact report path and workdir, and asks for a 5–10 line hand-back. Start the independent ones in one message, in the background.
4. While they run, scaffold the web app (FastAPI, job queue, storage layout) in the repo. Don't read their transcripts.
5. **Read every report** and spot-check the load-bearing claims yourself: rerun one eval, open a cited file. Then write `00-synthesis.md`: a reports table, the decision per topic with its numbers, what you are building on, and open questions.
6. Build the app on those decisions (TASK.md goals 1–3), run the end-to-end browser test, and write `REPORT.md`. It links the synthesis and states the final old-versus-new evaluation numbers.

## Constraints for every agent (put them in the brief)

- The box has 4 vCPUs and 15 GB RAM, and is shared. **Run at most one heavy process at a time across all agents** (Demucs, torch inference, model training). Use a lock: wrap heavy commands in `flock ~/work/drumextract/.heavy.lock <cmd>`. Cap threads with `OMP_NUM_THREADS=4` and `torch.set_num_threads(4)`. Do the cheap test on a short clip first, and the full run only for the top candidates.
- No sudo. Use `uv` for Python. ffmpeg comes from `imageio-ffmpeg`, symlinked into `~/.local/bin`.
- Nothing leaves the box: no pushes, GitHub repos, issues, uploads or publishing. Downloading public models and datasets is fine; record each source URL and licence in the report.
- Don't commit large binaries. Commit code and reports to the local git repo in small commits.
