"""Per-job storage on disk and a single background worker (one heavy job at a time)."""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
import traceback
import uuid
from pathlib import Path

log = logging.getLogger("drumextract.jobs")


def _atomic_write(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    os.replace(tmp, path)


class Job:
    def __init__(self, root: Path):
        self.root = root
        self.id = root.name

    @property
    def meta_path(self) -> Path:
        return self.root / "job.json"

    def meta(self) -> dict:
        return json.loads(self.meta_path.read_text())

    def update(self, **fields) -> dict:
        m = self.meta()
        m.update(fields)
        m["updated"] = time.time()
        _atomic_write(self.meta_path, m)
        return m

    def read(self, name: str, default=None):
        p = self.root / name
        return json.loads(p.read_text()) if p.exists() else default

    def write(self, name: str, data) -> None:
        _atomic_write(self.root / name, data)


class JobStore:
    def __init__(self, root: Path, runner):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.runner = runner  # callable(job, progress_cb)
        self.q: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._recover()
        self.worker = threading.Thread(target=self._work, daemon=True, name="job-worker")
        self.worker.start()

    def _recover(self) -> None:
        """Requeue jobs that were queued or interrupted by a server restart."""
        for job in sorted(self.all(), key=lambda j: j.meta().get("created", 0)):
            st = job.meta().get("status")
            if st in ("queued", "running"):
                job.update(status="queued", stage="queued (requeued after restart)", progress=0.0)
                self.q.put(job.id)

    def all(self) -> list[Job]:
        return [Job(p) for p in self.root.iterdir() if (p / "job.json").exists()]

    def get(self, job_id: str) -> Job | None:
        if not job_id.isalnum():
            return None
        p = self.root / job_id
        return Job(p) if (p / "job.json").exists() else None

    def create(self, filename: str, data_path_writer) -> Job:
        job_id = uuid.uuid4().hex[:12]
        root = self.root / job_id
        root.mkdir()
        suffix = Path(filename).suffix.lower() or ".bin"
        src = root / f"upload{suffix}"
        data_path_writer(src)
        _atomic_write(root / "job.json", {
            "id": job_id, "name": Path(filename).name, "upload": src.name,
            "status": "queued", "stage": "queued", "progress": 0.0,
            "created": time.time(), "updated": time.time(), "error": None, "timings": {},
        })
        self.q.put(job_id)
        return Job(root)

    def delete(self, job: Job) -> None:
        import shutil
        if job.meta().get("status") == "running":
            raise RuntimeError("job is running")
        shutil.rmtree(job.root)

    def _work(self) -> None:
        while True:
            job_id = self.q.get()
            job = self.get(job_id)
            if job is None:
                continue
            t0 = time.time()
            job.update(status="running", stage="starting", progress=0.0, started=t0)

            def progress(stage: str, frac: float, _job=job) -> None:
                _job.update(stage=stage, progress=round(max(0.0, min(1.0, frac)), 4))

            try:
                self.runner(job, progress)
                job.update(status="done", stage="done", progress=1.0, finished=time.time(),
                           elapsed=round(time.time() - t0, 1))
            except Exception as exc:  # noqa: BLE001 - report any failure to the UI
                log.exception("job %s failed", job_id)
                job.update(status="failed", error=f"{type(exc).__name__}: {exc}",
                           traceback=traceback.format_exc()[-4000:], finished=time.time())
