# DrumExtract v0.1
Linux local prototype. Python 3.11 recommended.

```bash
sudo apt install ffmpeg libsndfile1
python3.11 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
streamlit run app.py --server.address 127.0.0.1
```

For non-Debian distributions install ffmpeg and libsndfile using your package manager. The first Demucs run downloads model weights. CPU inference can take several minutes. The app does not upload audio. Streamlit's optional usage telemetry can be disabled with `--browser.gatherUsageStats false`.

## Scope
Demucs htdemucs separation, librosa beat/onset detection, experimental spectral kick/snare/hi-hat classifier, fixed-tempo 4/4 ASCII tab and raw-timing General MIDI export. Set the first bar offset manually; the first detected beat is not necessarily the downbeat. Hits before the selected offset are omitted from the tab, but not MIDI. No trained drum transcription model yet. No tab editor yet. Dependencies and real audio inference have not been integration tested in the authoring environment.

Replace `analyze`'s hit classifier with a trained automatic drum transcription model in the next iteration, keeping the Hit interface. Evaluate against annotated drum recordings before relying on transcription accuracy.

## v0.2 synchronized score preview
The embedded browser player uses the WAV audio clock to highlight grid cells and scroll two-bar systems. Click a cell to seek; change playback speed without changing the score. Changing Streamlit settings rebuilds the player and resets playback. The SVG is a fixed-grid preview, not fully engraved notation (no rests or beams yet). The original classifier and separation are unchanged; only kick, snare and hi-hat are detected. WAV is embedded in the page, so long tracks can use significant browser memory. No additional dependencies or network assets are needed.
