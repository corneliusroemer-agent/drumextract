"""Rerun transcription and beat tracking for finished jobs without rerunning Demucs.

    .venv/bin/python -m drumextract.reanalyze [job_id ...]   # default: all finished jobs
Keeps user edits in hits.json unless --reset-edits is given. Stop the server first or accept that
a job being viewed will pick up the new analysis on reload."""
import argparse
import sys
from pathlib import Path

from .jobs import Job
from .pipeline import beats
from .server import JOBS_DIR
from .transcribe import transcribe


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("jobs", nargs="*")
    ap.add_argument("--reset-edits", action="store_true")
    ap.add_argument("--reset-settings", action="store_true")
    a = ap.parse_args(argv)
    ids = a.jobs or [p.name for p in JOBS_DIR.iterdir() if (p / "job.json").exists()]
    for jid in ids:
        job = Job(JOBS_DIR / jid)
        m = job.meta()
        if m["status"] != "done":
            continue
        hits = transcribe(job.root / "drums.wav")
        auto = [h.to_json() for h in hits]
        edited = job.read("hits.json") != job.read("hits_auto.json")
        job.write("hits_auto.json", auto)
        if a.reset_edits or not edited:
            job.write("hits.json", auto)
        an = beats(job.root / "original.wav", m["duration"], hits)
        an.update(duration=m["duration"], transcriber="ADTOF Frame_RNN (PyTorch port)")
        job.write("analysis.json", an)
        if a.reset_settings or not job.read("settings.json"):
            job.write("settings.json", {"resolution": 16})
        job.update(transcriber=an["transcriber"])
        print(jid, m["name"], len(hits), "hits", an["beat_tracker"], an["bpm"], "BPM, bar 1 at", an["origin"])


if __name__ == "__main__":
    sys.exit(main())
