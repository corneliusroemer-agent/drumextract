#!/usr/bin/env python
"""Magenta Onsets and Frames Drums (E-GMD checkpoint model.ckpt-569400) -> lane JSON.

Usage: run_egmd.py <wav> <out.json>
Re-execs itself in envs/egmd38 (Python 3.8, tensorflow-cpu 2.9.1, magenta 2.1.4 --no-deps).
Same pipeline as magenta's onsets_frames_transcription_transcribe --config=drums.
Prints a JSON timing line on stderr (load_s = graph build + session init,
infer_s = feature extraction + estimator.predict incl. checkpoint restore).
"""
import json, os, sys, time, resource

ROOT = os.path.expanduser("~/work/drumextract/data/02-transcription-models")
ENV = f"{ROOT}/envs/egmd38"
CKPT_DIR = f"{ROOT}/dl/egmd"
T0 = time.time()
if os.path.realpath(sys.prefix) != os.path.realpath(ENV):
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
    os.execv(f"{ENV}/bin/python", [f"{ENV}/bin/python", "-I", os.path.abspath(__file__)] + sys.argv[1:])

import warnings; warnings.filterwarnings("ignore")
import tensorflow.compat.v1 as tf
tf.disable_v2_behavior()
tf.logging.set_verbosity(tf.logging.ERROR)
from magenta.models.onsets_frames_transcription import (configs, data, infer_util,
                                                          train_util, audio_label_data_utils)
from note_seq.protobuf import music_pb2

wav, outp = os.path.abspath(sys.argv[1]), sys.argv[2]
# 8-hit base pitches -> lanes; 75 (claves/sticks) dropped.
LANE = {36: "BD", 38: "SD", 48: "TT", 46: "HH", 51: "CY", 53: "CY", 49: "CY"}

t0 = time.time()
config = configs.CONFIG_MAP["drums"]
hp = config.hparams
hp.batch_size = 1
hp.truncated_length_secs = 0
sess_cfg = tf.ConfigProto(intra_op_parallelism_threads=4, inter_op_parallelism_threads=1)
g = tf.Graph()
with g.as_default():
    examples = tf.placeholder(tf.string, [None])
    dataset = data.provide_batch(examples=examples, preprocess_examples=True, params=hp,
                                 is_training=False, shuffle_examples=False, skip_n_initial_records=0)
    est = train_util.create_estimator(config.model_fn, CKPT_DIR, hp)
    it = tf.data.make_initializable_iterator(dataset)
    nxt = it.get_next()
    sess = tf.Session(config=sess_cfg)
    sess.run([tf.initializers.global_variables(), tf.initializers.local_variables()])
    t_load = time.time() - t0

    t1 = time.time()
    ex = list(audio_label_data_utils.process_record(
        wav_data=open(wav, "rb").read(), sample_rate=hp.sample_rate, ns=music_pb2.NoteSequence(),
        example_id=wav, min_length=0, max_length=-1, allow_empty_notesequence=True,
        load_audio_with_librosa=True))[0].SerializeToString()
    sess.run(it.initializer, {examples: [ex]})
    rec = sess.run(nxt)
    input_fn = infer_util.labels_to_features_wrapper(lambda params: tf.data.Dataset.from_tensors(rec))
    preds = list(est.predict(input_fn, yield_single_examples=False))
    seq = music_pb2.NoteSequence.FromString(preds[0]["sequence_predictions"][0])
    t_inf = time.time() - t1

out = {k: [] for k in ("BD", "SD", "HH", "TT", "CY")}
other = {}
for n in seq.notes:
    lane = LANE.get(n.pitch)
    if lane:
        out[lane].append(round(n.start_time, 4))
    else:
        other[n.pitch] = other.get(n.pitch, 0) + 1
os.makedirs(os.path.dirname(os.path.abspath(outp)), exist_ok=True)
json.dump({k: sorted(v) for k, v in out.items()}, open(outp, "w"))
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
print(json.dumps({"model": "egmd-onsets-frames", "load_s": round(t_load, 2), "infer_s": round(t_inf, 2),
                  "total_s": round(time.time() - T0, 2), "peak_rss_mb": round(rss),
                  "counts": {k: len(v) for k, v in out.items()}, "dropped": other}), file=sys.stderr)
