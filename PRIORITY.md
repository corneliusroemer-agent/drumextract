# Priority change from the user: ship a first website now, then iterate

The user wants to see the app working soon. Hours of waiting hide whether the work is going the right way. Research stops being the critical path.

1. **Within about 30 minutes, have a first version running** on 127.0.0.1:8765 in tmux window `drumextract-server`, with one processed song in its job list. Build it on what you already know:
   - **ADTOF** as the transcriber. Measured on MDB, full mix, BD/SD/HH: 0.85 / 0.71 / 0.85, against v0.2's 0.47 / 0.49 / 0.06. Keep v0.2 as a fallback.
   - the **05 player** design
   - htdemucs two-stem with default settings
   - librosa beats for now

   Must work in that first version:
   - upload, then job progress
   - the 4-track Web Audio mixer, with the rest of the song at -18 dB under the drums, plus the synth of the transcription
   - the score locked to the clock

   When it is up, append a line to `~/work/drumextract/STATUS.md` with the time, what works and what is missing.
2. **Wrap up topics 01–04 now.** Each agent writes its report from what it has measured so far and lists what was not run. Don't wait for long benchmarks: kill them if needed (`flock` holders included) so the CPU goes to the app. Write a short `00-synthesis.md` afterwards, not before the app is up.
3. **Then iterate in small visible steps.** After each one (tempo map or downbeats, hit editing, waveform, exports), restart the server and add a line to `STATUS.md`. The user will look in between and steer.
4. Don't start new research subagents unless the user asks. Topic 06 (pattern-based gap filling) is for later.
