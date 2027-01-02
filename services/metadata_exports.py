"""Durable export queue shared by all API workers on the metadata volume."""
import sqlite3
from contextlib import contextmanager
from threading import Event, Lock, Thread
from time import time
from uuid import uuid4

from filelock import FileLock, Timeout

from app.extensions import logger
from services.metadata_editor import EXPORT_SECONDS, MetadataEditor
from services.workspace_common import Conflict


class MetadataExports:
    def __init__(self, metadata):
        self.metadata = metadata
        self.root = metadata.data_dir / "editor" / "exports"
        self.wake = Event()
        self.guard = Lock()
        self.worker = None
        self.next_cleanup = 0

    @contextmanager
    def _jobs(self):
        # Independent from editor.sqlite so polling stays fast even during imports.
        self.root.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.root / "jobs.sqlite", timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, revision INTEGER, status TEXT NOT NULL,
                token TEXT, expires INTEGER NOT NULL, message TEXT
            )""")
            yield db
            db.commit()
        finally:
            db.close()

    def enqueue(self, revision):
        if revision is not None and (type(revision) is not int or not 0 <= revision < 2**63):
            raise ValueError("编辑区版本无效")
        with self._jobs() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("""SELECT id,status FROM jobs WHERE revision IS ?
                             AND status IN ('queued','running') AND expires>?""", (revision, time())).fetchone()
            if job:
                return dict(job)
            job_id = uuid4().hex
            db.execute("INSERT INTO jobs(id,revision,status,expires) VALUES(?,?,'queued',?)",
                       (job_id, revision, int(time()) + EXPORT_SECONDS))
        self.wake.set()
        return dict(id=job_id, status="queued")

    def get(self, job_id):
        with self._jobs() as db:
            row = db.execute("SELECT id,status,token,expires,message FROM jobs WHERE id=? AND expires>?",
                             (job_id, time())).fetchone()
            return dict(row) if row else None

    def start(self):
        with self.guard:
            if self.worker is None or not self.worker.is_alive():
                self.worker = Thread(target=self._schedule, name="metadata-exports", daemon=True)
                self.worker.start()

    def _schedule(self):
        while True:
            try:
                if self.run_once():
                    continue
            except Exception:
                logger.exception("Metadata export scheduler failed")
            self.wake.wait(5)
            self.wake.clear()

    def run_once(self):
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(str(self.root / "worker.lock"), timeout=0):
                return self._run_locked()
        except Timeout:
            return False

    def _run_locked(self):
        editor = MetadataEditor(self.metadata)
        if time() >= self.next_cleanup:
            editor.cleanup()
            # No other writer can be compressing while we hold worker.lock.
            for stage in self.root.glob("*.tmp"):
                try:
                    stage.unlink(missing_ok=True)
                except OSError:
                    logger.warning("Could not remove stale export staging file %s", stage)
            with self._jobs() as db:
                db.execute("DELETE FROM jobs WHERE expires<=?", (time(),))
            self.next_cleanup = time() + 60

        with self._jobs() as db:
            # A running job without the worker lock was interrupted by a restart.
            job = db.execute("""SELECT id,revision FROM jobs WHERE status IN ('queued','running')
                              AND expires>? ORDER BY rowid LIMIT 1""", (time(),)).fetchone()
            if not job:
                return False
            db.execute("UPDATE jobs SET status='running' WHERE id=?", (job["id"],))

        try:
            result = editor.export(job["revision"])
        except Exception as error:
            message = str(error) if isinstance(error, Conflict) else "元数据打包失败，请重试"
            if not isinstance(error, Conflict):
                logger.exception("Metadata export failed for %s", job["id"])
            with self._jobs() as db:
                db.execute("UPDATE jobs SET status='failed', message=? WHERE id=?", (message, job["id"]))
        else:
            with self._jobs() as db:
                db.execute("UPDATE jobs SET status='ready',token=?,expires=? WHERE id=?",
                           (result["token"], result["expires"], job["id"]))
        return True
