from pathlib import Path
import tempfile
import subprocess
import streamlit as st
from engine import separate, analyze, tab, midi
from player import score_player

st.set_page_config(page_title='DrumExtract', layout='wide')
st.title('DrumExtract')
st.caption('Local drum isolation and experimental kick / snare / hi-hat transcription')
upload = st.file_uploader('Song', type=['mp3','wav','flac','m4a','ogg'])
if upload and st.button('Process song'):
    st.session_state.pop('result', None)
    try:
        with tempfile.TemporaryDirectory() as tmp, st.spinner('Separating and analyzing audio…'):
            root = Path(tmp)
            source = root / ('song'+Path(upload.name).suffix.lower())
            source.write_bytes(upload.getvalue())
            drums = separate(source, root/'stems')
            hits, bpm, origin = analyze(drums)
            st.session_state.result = (drums.read_bytes(), hits, bpm, origin)
    except subprocess.CalledProcessError as exc:
        st.error(exc.stderr or str(exc))
    except Exception as exc:
        st.exception(exc)
if 'result' in st.session_state:
    audio, hits, estimated, first_beat = st.session_state.result
    st.download_button('Download drums', audio, 'drums.wav', 'audio/wav')
    bpm = st.number_input('BPM', min_value=20., max_value=400., value=float(min(400,max(20,estimated))))
    origin = st.number_input('First bar offset (seconds)', value=0., step=.01, format='%.3f', help=f'First detected beat: {first_beat:.3f}s (not necessarily a downbeat)')
    resolution = st.selectbox('Grid', [8,16,32], index=1)
    result = tab(hits,bpm,origin,resolution)
    score_player(audio, hits, bpm, origin, resolution)
    with st.expander("ASCII tab"):
        st.code(result, language=None)
    st.download_button('Download tab', result, 'drums.txt')
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)/'drums.mid'
        midi(hits,bpm,p)
        st.download_button('Download unquantized MIDI',p.read_bytes(),'drums.mid','audio/midi')
    st.caption('Experimental spectral classifier: cymbals may appear as hi-hats; simultaneous hits and ghost notes may be missed.')
