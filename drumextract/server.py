"""FastAPI app: upload, job list/status, results, edits, streamed audio and exports."""
from __future__ import annotations

import logging
import os
import shutil
from urllib.parse import quote
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import Hit, __version__, export, pipeline
from .jobs import JobStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
ROOT = Path(__file__).resolve().parent
JOBS_DIR = Path(os.environ.get("DRUMEXTRACT_JOBS", ROOT.parent / "jobs"))
ALLOWED = {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".opus", ".aac", ".mp4", ".webm"}
TRACKS = {"drums": "drums", "rest": "no_drums", "mix": "original"}

app = FastAPI(title="DrumExtract", version=__version__)
store = JobStore(JOBS_DIR, pipeline.run)


def _job(job_id: str):
    job = store.get(job_id)
    if job is None:
        raise HTTPException(404, "no such job")
    return job


def _done(job_id: str):
    job = _job(job_id)
    if job.meta()["status"] != "done":
        raise HTTPException(409, "job not finished")
    return job


@app.get("/api/jobs")
def list_jobs():
    metas = [j.meta() for j in store.all()]
    keep = ("id", "name", "status", "stage", "progress", "created", "error", "duration", "elapsed")
    return sorted(({k: m.get(k) for k in keep} for m in metas), key=lambda m: -m["created"])


@app.post("/api/jobs", status_code=201)
async def create_job(file: UploadFile = File(...)):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED:
        raise HTTPException(400, f"unsupported file type {suffix!r}; use one of {sorted(ALLOWED)}")

    def write(dst: Path):
        with dst.open("wb") as f:
            shutil.copyfileobj(file.file, f, length=1 << 20)

    job = store.create(file.filename or f"upload{suffix}", write)
    return job.meta()


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    m = _job(job_id).meta()
    m.pop("traceback", None)
    return m


@app.delete("/api/jobs/{job_id}", status_code=204)
def delete_job(job_id: str):
    try:
        store.delete(_job(job_id))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc
    return Response(status_code=204)


@app.get("/api/jobs/{job_id}/result")
def job_result(job_id: str):
    job = _done(job_id)
    return {
        "meta": job.meta(),
        "hits": job.read("hits.json"),
        "hits_auto": job.read("hits_auto.json"),
        "analysis": job.read("analysis.json"),
        "settings": job.read("settings.json"),
        "grid": export.grid_from(job.read("analysis.json"), job.read("settings.json")),
        "audio": {k: f"/api/jobs/{job_id}/audio/{k}" for k in TRACKS},
    }


@app.put("/api/jobs/{job_id}/hits")
async def save_hits(job_id: str, request: Request):
    job = _done(job_id)
    body = await request.json()
    if isinstance(body, dict):
        body = body.get("hits", [])
    try:
        hits = sorted((Hit.from_json(h) for h in body), key=lambda h: (h.time, h.lane))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(400, f"bad hit list: {exc}") from exc
    bad = {h.lane for h in hits} - set(export.LANES)
    if bad:
        raise HTTPException(400, f"unknown lanes {sorted(bad)}")
    job.write("hits.json", [h.to_json() for h in hits])
    return {"saved": len(hits)}


@app.post("/api/jobs/{job_id}/hits/reset")
def reset_hits(job_id: str):
    job = _done(job_id)
    job.write("hits.json", job.read("hits_auto.json"))
    return job.read("hits.json")


@app.put("/api/jobs/{job_id}/settings")
async def save_settings(job_id: str, request: Request):
    job = _done(job_id)
    body = await request.json()
    settings = export.clean_settings(body, job.read("analysis.json"))
    job.write("settings.json", settings)
    return export.grid_from(job.read("analysis.json"), settings)


@app.get("/api/jobs/{job_id}/audio/{track}")
def job_audio(job_id: str, track: str):
    if track not in TRACKS:
        raise HTTPException(404, "unknown track")
    job = _done(job_id)
    for ext, mime in ((".ogg", "audio/ogg"), (".wav", "audio/wav")):
        p = job.root / (TRACKS[track] + ext)
        if p.exists():
            # FileResponse answers HTTP Range requests, so the browser can stream/seek.
            return FileResponse(p, media_type=mime, headers={"Cache-Control": "private, max-age=86400"})
    raise HTTPException(404, "audio missing")


@app.get("/api/jobs/{job_id}/export/{kind}")
def job_export(job_id: str, kind: str):
    job = _done(job_id)
    hits = [Hit.from_json(h) for h in job.read("hits.json", [])]
    a, st = job.read("analysis.json"), job.read("settings.json")
    stem = Path(job.meta()["name"]).stem or "drums"
    if kind == "midi":
        data, mime, ext = export.midi_bytes(hits, a, st), "audio/midi", "mid"
    elif kind == "midi-quantized":
        data, mime, ext = export.midi_bytes(hits, a, st, quantize=True), "audio/midi", "quantized.mid"
    elif kind == "tab":
        data, mime, ext = export.ascii_tab(hits, a, st).encode(), "text/plain; charset=utf-8", "txt"
    elif kind == "musicxml":
        data, mime, ext = export.musicxml(hits, a, st, title=stem).encode(), "application/vnd.recordare.musicxml+xml", "musicxml"
    else:
        raise HTTPException(404, "unknown export")
    return Response(data, media_type=mime,
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(f"{stem}.{ext}")})


@app.get("/api/health")
def health():
    return {"ok": True, "version": __version__, "queue": store.q.qsize()}


@app.exception_handler(FileNotFoundError)
async def _missing(_req, exc):
    return JSONResponse({"detail": f"missing file: {Path(str(exc.filename)).name}"}, status_code=404)


app.mount("/", StaticFiles(directory=ROOT / "static", html=True), name="static")


def main():
    import uvicorn
    uvicorn.run(app, host=os.environ.get("DRUMEXTRACT_HOST", "127.0.0.1"),
                port=int(os.environ.get("DRUMEXTRACT_PORT", "8765")), log_level="info")


if __name__ == "__main__":
    main()
