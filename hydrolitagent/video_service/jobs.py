"""Durable single-host queue shared by API processes and worker processes."""

import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path

from hydrolitagent.literature.video_notes import online
from hydrolitagent.literature.video_notes import modes as profiles

from . import approval, contract, preview
from .errors import VideoError

_SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS jobs (
    job TEXT PRIMARY KEY, client TEXT NOT NULL, source TEXT NOT NULL,
    kind TEXT NOT NULL, status TEXT NOT NULL, attempt INTEGER NOT NULL DEFAULT 1,
    queued_at REAL, stage TEXT NOT NULL, progress INTEGER DEFAULT 0,
    error TEXT, result TEXT
);
CREATE INDEX IF NOT EXISTS jobs_source ON jobs(client, source, kind);
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status, queued_at);
CREATE TABLE IF NOT EXISTS requests (
    client TEXT NOT NULL, request TEXT NOT NULL, job TEXT NOT NULL REFERENCES jobs(job),
    PRIMARY KEY(client, request)
);
"""
    + approval.SCHEMA
)


@contextmanager
def _transaction(root):
    try:
        with closing(sqlite3.connect(root / "jobs.sqlite3", timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db
    except (sqlite3.Error, OSError):
        raise VideoError("STATE_UNAVAILABLE") from None


def _owned(db, client, job):
    contract.identifier(client)
    contract.identifier(job)
    row = db.execute(
        "SELECT * FROM jobs WHERE job=? AND client=?", (job, client)
    ).fetchone()
    if not row:
        raise VideoError("JOB_NOT_FOUND")
    return row


def _status(db, row):
    video = row["kind"] == "video"
    info = {
        key: row[key]
        for key in ("job", "kind", "source", "status", "stage", "progress", "attempt")
    }
    info.update(
        url=online.watch_url(row["source"]),
        may_incur_cost=video,
        max_seconds=contract.MAX_SECONDS,
        approved=video and row["status"] in ("queued", "running", "ready"),
    )
    if row["error"]:
        info.update(error=row["error"], failed_attempt=row["attempt"] - 1)
    if video:
        info["modes"] = row["modes"].split(",")
        info["estimated_max"] = profiles.estimate(info["modes"], contract.MAX_SECONDS)
    if row["result"]:
        info.update(json.loads(row["result"])["public"])
    info.update(approval.challenge(db, row))
    return info


def _capacity(db, *, submitting=False):
    # Expired consent prompts must not permanently consume a queue slot.
    # Check again on authorization since an older prompt may have been renewed.
    count = db.execute(
        """SELECT count(*) FROM jobs WHERE status IN ('queued','running')
           OR (? AND status='needs_consent' AND EXISTS
              (SELECT 1 FROM grants WHERE grants.job=jobs.job AND expires>?))""",
        (submitting, time.time()),
    ).fetchone()[0]
    if count + int(submitting) > contract.MAX_PENDING:
        raise VideoError("QUEUE_FULL")


def _fail(db, job, code):
    db.execute(
        """UPDATE jobs SET status='failed', error=?, attempt=attempt+1
           WHERE job=? AND status IN ('running','queued')""",
        (code, job),
    )


def record_progress(root, job, attempt, stage):
    """The isolated child publishes only fixed stage names, never PC log lines."""
    progress = contract.STAGES[stage]
    with _transaction(root) as db:
        changed = db.execute(
            """UPDATE jobs SET stage=?, progress=? WHERE job=? AND attempt=?
               AND status='running' AND progress<=?""",
            (stage, progress, job, attempt, progress),
        )
        if not changed.rowcount and not _running(db, job, attempt):
            raise VideoError("CANCELLED")


def _running(db, job, attempt):
    return (
        db.execute(
            "SELECT 1 FROM jobs WHERE job=? AND attempt=? AND status='running'",
            (job, attempt),
        ).fetchone()
        is not None
    )


def execution_spec(root, job, attempt, *, include_modes=False):
    """Read the approved source inside the child. Only reuse this client's media."""
    with _transaction(root) as db:
        row = db.execute(
            "SELECT * FROM jobs WHERE job=? AND attempt=? AND status='running'",
            (job, attempt),
        ).fetchone()
        if not row:
            raise VideoError("CANCELLED")
        if not approval.valid(db, row):
            raise VideoError("APPROVAL_EXPIRED")
        other = db.execute(
            """SELECT job FROM jobs WHERE client=? AND source=? AND status='ready'
               AND kind='download'""",
            (row["client"], row["source"]),
        ).fetchone()
        cached = root / other["job"] / "work" if other else None
        spec = (row["source"], row["kind"], cached)
        return (*spec, row["modes"].split(",")) if include_modes else spec


class VideoJobs:
    def __init__(self, root: Path):
        try:
            self.root = Path(root).resolve()
            self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
            with closing(sqlite3.connect(self.root / "jobs.sqlite3", timeout=10)) as db:
                db.executescript(_SCHEMA)
                # Older submissions were all lectures. Serialize a first start
                # by two local hosts so only one migrates the existing queue.
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    if "modes" not in {r[1] for r in db.execute("PRAGMA table_info(jobs)")}:
                        db.execute("ALTER TABLE jobs ADD COLUMN modes TEXT NOT NULL DEFAULT 'lecture'")
                    db.execute("CREATE INDEX IF NOT EXISTS jobs_modes ON jobs(client,source,kind,modes)")
        except (sqlite3.Error, OSError):
            raise VideoError("STATE_UNAVAILABLE") from None

    def submit(self, *, client, request_id, url, kind="video", modes=None):
        contract.identifier(client)
        contract.identifier(request_id)
        if kind not in ("video", "download") or (kind == "download" and modes is not None):
            raise VideoError("INVALID_REQUEST")
        try:
            selection = ",".join(profiles.resolve(modes, service=True)) if kind == "video" else "lecture"
        except ValueError:
            raise VideoError("INVALID_REQUEST") from None
        try:
            source = online.identify(url)
        except online.SourceError as exc:
            raise VideoError(str(exc)) from None
        with _transaction(self.root) as db:
            prior = db.execute(
                "SELECT job FROM requests WHERE client=? AND request=?",
                (client, request_id),
            ).fetchone()
            if prior:
                row = _owned(db, client, prior["job"])
                if ((row["source"], row["kind"]) != (source, kind)
                        or (modes is not None and row["modes"] != selection)):
                    raise VideoError("JOB_CONFLICT")
                return _status(db, row)

            # Different messages about the same video share one paid attempt.
            match = db.execute(
                """SELECT job FROM jobs WHERE client=? AND source=? AND kind=? AND modes=?
                   AND status!='cancelled' AND NOT (status='failed' AND kind='download')""",
                (client, source, kind, selection),
            ).fetchone()
            if match:
                job = match["job"]
            else:
                _capacity(db, submitting=True)
                job = secrets.token_hex(16)
                status = "queued" if kind == "download" else "needs_consent"
                db.execute(
                    """INSERT INTO jobs(job,client,source,kind,status,stage,queued_at,modes)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (job, client, source, kind, status, status, time.time(), selection),
                )
            db.execute("INSERT INTO requests VALUES(?,?,?)", (client, request_id, job))
            return _status(db, _owned(db, client, job))

    def get(self, *, client, job):
        with _transaction(self.root) as db:
            return _status(db, _owned(db, client, job))

    def approve(self, *, client, job, confirmation, event_id, via):
        with _transaction(self.root) as db:
            row = _owned(db, client, job)
            approval.approve(db, row, confirmation, event_id, via)
            return _status(db, row)

    def authorize(self, *, client, job, confirmation):
        with _transaction(self.root) as db:
            row = _owned(db, client, job)
            approval.authorize(db, row, confirmation)
            updated = _owned(db, client, job)
            if row["status"] != "queued" and updated["status"] == "queued":
                _capacity(db)
            return _status(db, updated)

    def cancel(self, *, client, job):
        with _transaction(self.root) as db:
            row = _owned(db, client, job)
            if row["status"] == "ready":
                raise VideoError("JOB_FINISHED")
            db.execute(
                "UPDATE jobs SET status='cancelled',error=NULL WHERE job=?", (job,)
            )
            return _status(db, _owned(db, client, job))

    def _draft(self, client, job):
        with _transaction(self.root) as db:
            row = _owned(db, client, job)
            if row["kind"] != "video" or row["status"] != "ready":
                raise VideoError("NOT_READY")
            return self.root / job / "work", json.loads(row["result"])

    def _variant(self, client, job, mode):
        work, result = self._draft(client, job)
        variants = result.get("variants") or {"lecture": result}
        chosen = next(iter(variants)) if mode is None else mode
        if chosen not in profiles.NAMES or chosen not in variants:
            raise VideoError("INVALID_REQUEST")
        return profiles.draft_dir(work, chosen), variants[chosen]

    def preview(self, *, client, job, offset=0, mode=None):
        work, result = self._variant(client, job, mode)
        return dict(job=job, status="ready", **preview.page(work, result, offset))

    def image(self, *, client, job, image, mode=None):
        work, result = self._variant(client, job, mode)
        return dict(job=job, status="ready", **preview.image(work, result, image))

    def run_once(self) -> bool:
        # An independent SQLite write lock limits total parallelism to one per
        # private state root. Process exit releases it, even after a hard kill.
        try:
            with closing(
                sqlite3.connect(self.root / "consumer.sqlite3", timeout=0)
            ) as lock:
                try:
                    lock.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
                        return False
                    raise
                return self._consume()
        except (sqlite3.Error, OSError):
            raise VideoError("STATE_UNAVAILABLE") from None

    def _consume(self):
        from . import executor

        with _transaction(self.root) as db:
            # Never automatically replay a potentially billed call.
            db.execute("""UPDATE jobs SET status='failed', error='INTERRUPTED',
                          attempt=attempt+1 WHERE status='running'""")
            row = db.execute(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY queued_at,rowid LIMIT 1"
            ).fetchone()
            if not row:
                return False
            job, attempt = row["job"], row["attempt"]
            if not approval.valid(db, row):
                _fail(db, job, "APPROVAL_EXPIRED")
                return True
            db.execute(
                "UPDATE jobs SET status='running',stage='source',progress=2 WHERE job=?",
                (job,),
            )

        def cancelled():
            with _transaction(self.root) as db:
                return not _running(db, job, attempt)

        try:
            result = executor.execute(self.root, job, attempt, cancelled)
            payload = json.dumps(result, allow_nan=False)
        except (Exception, SystemExit) as exc:  # noqa: BLE001 - isolate one failed job
            with _transaction(self.root) as db:
                _fail(
                    db,
                    job,
                    str(exc) if isinstance(exc, VideoError) else "WORKER_FAILED",
                )
        else:
            with _transaction(self.root) as db:
                db.execute(
                    """UPDATE jobs SET status='ready', stage='ready', progress=100, result=?
                       WHERE job=? AND attempt=? AND status='running'""",
                    (payload, job, attempt),
                )
        return True
