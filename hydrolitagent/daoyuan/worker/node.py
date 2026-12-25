"""Single-tenant task journal and private WSGI API. Run behind TLS only."""

import errno
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import stat
import tempfile
import time
from contextlib import closing, contextmanager
from pathlib import Path

from hydrolitagent.daoyuan import contract as api
from scripts.hermes_video_preflight import Problem

from . import pipeline, reader

HOST_VOLUME_QUOTA = 7800 * api.MIB


def used_bytes(root):
    try:
        root_stat = os.lstat(root)
    except OSError:
        return 0
    if not stat.S_ISDIR(root_stat.st_mode):
        return 0
    total = 0
    pending = [root]
    while pending:
        folder = pending.pop()
        try:
            entries = os.scandir(folder)
        except OSError:
            continue
        with entries:
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    pending.append(Path(entry.path))
                elif stat.S_ISREG(info.st_mode):
                    total += info.st_size
    return total


def free_space(root, quota=HOST_VOLUME_QUOTA):
    stat_free = shutil.disk_usage(root).free
    if os.environ.get("MYLIBRARY_HOST_CHECKED_VOLUME") == "1":
        return min(stat_free, max(0, quota - used_bytes(root)))
    return stat_free


class Service:
    def __init__(self, root, token):
        if not re.fullmatch("[a-zA-Z0-9_-]{40,128}", token) or root.resolve() != root:
            raise Problem("INVALID_NODE_CONFIG")
        self.root = root
        self.token = token
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs(
                job TEXT PRIMARY KEY, scope TEXT, source TEXT, spec TEXT, version TEXT,
                status TEXT, error TEXT, attempt INTEGER, updated REAL, pinned INTEGER DEFAULT 0,
                code TEXT, session TEXT, expires REAL)""")

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.root / "jobs.sqlite", timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def get(self, db, job, scope):
        row = db.execute(
            "SELECT * FROM jobs WHERE job=? AND scope=?", (job, scope)
        ).fetchone()
        if row is None:
            raise Problem("JOB_NOT_FOUND")
        return row

    def report(self, row):
        state = dict(
            status=row["status"], attempt=row["attempt"], version=row["version"]
        )
        timings = self.root / row["job"] / "timings.json"
        if timings.is_file() and row["status"] in (
            "running",
            "failed",
            "ready",
            "interrupted",
        ):
            state["timings_ms"] = pipeline.read(timings)
        if row["error"]:
            state["error"] = row["error"]
        if row["status"] == "running":
            stage = self.root / row["job"] / "stage"
            if stage.exists():
                state["stage"] = stage.read_text(encoding="ascii")[:1]
        return state

    def health(self):
        path = self.root / "heartbeat.json"
        if not path.is_file() or abs(time.time() - path.stat().st_mtime) > 60:
            return dict(status="offline", endpoints_called=False)
        return pipeline.read(path)

    def require_media(self, spec):
        """Check the actual stored kind on every transition that can start work."""
        if spec["kind"] == "brief" or "MYLIBRARY_SMOKE" not in os.environ:
            return
        if os.environ["MYLIBRARY_SMOKE"] == "true":
            raise Problem("SMOKE_ONLY")
        health = self.health()
        if health.get("status") != "online":
            raise Problem("NODE_OFFLINE")
        if health.get("video_configured") is not True:
            raise Problem("NODE_VIDEO_UNAVAILABLE")

    def call(self, job, scope, action, data=None):
        if not api.JOB.fullmatch(job) or not api.HASH.fullmatch(scope):
            raise Problem("INVALID_REQUEST")
        if action == "doctor":
            return self.health()
        with self.db() as db:
            if action == "submit":
                if not api.valid_spec(data):
                    raise Problem("INVALID_REQUEST")
                spec = json.dumps(data, sort_keys=True, ensure_ascii=False)
                old = db.execute("SELECT * FROM jobs WHERE job=?", (job,)).fetchone()
                if old:
                    if old["scope"] != scope or old["spec"] != spec:
                        raise Problem("JOB_CONFLICT")
                    return self.report(old)
                self.require_media(data)
                self.check_busy(db, scope, data["id"])
                status = "awaiting_upload" if data["kind"] == "file" else "queued"
                (self.root / job).mkdir(mode=0o700, exist_ok=True)
                db.execute(
                    """INSERT INTO jobs(job,scope,source,spec,version,status,attempt,updated)
                              VALUES(?,?,?,?,?,?,1,?)""",
                    (job, scope, data["id"], spec, api.VERSION, status, time.time()),
                )
                return self.report(self.get(db, job, scope))
            row = self.get(db, job, scope)
            status = row["status"]
            if action == "status":
                return self.report(row)
            if action == "cancel":
                if row["pinned"]:
                    raise Problem("UNFINISHED_UPLOAD")
                db.execute(
                    "UPDATE jobs SET status=?,updated=? WHERE job=?",
                    (
                        "stopping"
                        if status in ("running", "stopping")
                        else "cancelled",
                        time.time(),
                        job,
                    ),
                )
            elif action == "retry":
                if (
                    status not in ("interrupted", "failed")
                    or row["version"] != api.VERSION
                    or data != {"attempt": row["attempt"]}
                ):
                    raise Problem("RETRY_DENIED")
                self.require_media(json.loads(row["spec"]))
                self.check_busy(db, scope, row["source"])
                db.execute(
                    "UPDATE jobs SET status='queued',attempt=attempt+1,error=NULL,updated=? WHERE job=?",
                    (time.time(), job),
                )
            elif status != "ready":
                raise Problem("NOT_READY")
            elif action == "manifest":
                return pipeline.read(self.root / job / "manifest.json")
            elif action == "reader":
                code = secrets.token_hex(10)
                db.execute(
                    "UPDATE jobs SET code=?,session=NULL,expires=? WHERE job=?",
                    (api.fingerprint(code.encode()), time.time() + 1800, job),
                )
                return dict(code=code, expires_in=1800)
            elif action in ("pin", "release"):
                db.execute(
                    "UPDATE jobs SET pinned=?,updated=? WHERE job=?",
                    (int(action == "pin"), time.time(), job),
                )
            else:
                raise Problem("INVALID_REQUEST")
            return self.report(self.get(db, job, scope))

    def check_busy(self, db, scope, key):
        if db.execute(
            """SELECT 1 FROM jobs WHERE scope=? AND source=? AND status IN
                       ('running','stopping','awaiting_upload','queued')""",
            (scope, key),
        ).fetchone():
            raise Problem("JOB_BUSY")

    def upload(self, job, scope, stream, length):
        with self.db() as db:
            row = self.get(db, job, scope)
            spec = json.loads(row["spec"])
            if row["status"] != "awaiting_upload" or length != spec["size"]:
                raise Problem("UPLOAD_MISMATCH")
            self.require_media(spec)
        if free_space(self.root) < length + 512 * api.MIB:
            raise Problem("NODE_LOW_SPACE")
        try:
            with tempfile.TemporaryDirectory(dir=self.root / job) as tmp:
                path = Path(tmp) / "input"
                sha = hashlib.sha256()
                with path.open("wb") as dest:
                    while length:
                        block = stream.read(min(128 * 1024, length))
                        if not block:
                            raise Problem("UPLOAD_MISMATCH")
                        sha.update(block)
                        dest.write(block)
                        length -= len(block)
                if sha.hexdigest() != spec["sha256"]:
                    raise Problem("UPLOAD_MISMATCH")
                with self.db() as db:
                    if self.get(db, job, scope)["status"] != "awaiting_upload":
                        raise Problem("UPLOAD_MISMATCH")
                    self.require_media(spec)
                    db.execute(
                        "UPDATE jobs SET status='queued',updated=? WHERE job=?",
                        (time.time(), job),
                    )
                    os.replace(path, self.root / job / ("input" + spec["ext"]))
                    return self.report(self.get(db, job, scope))
        except sqlite3.OperationalError as exc:
            if "disk is full" in str(exc).lower():
                raise Problem("NODE_LOW_SPACE") from None
            raise
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise Problem("NODE_LOW_SPACE") from None
            raise

    def asset(self, job, scope, index):
        info = self.call(job, scope, "manifest")
        if not 0 <= index < len(info["files"]):
            raise Problem("INVALID_ASSET")
        row = info["files"][index]
        path = self.root / job / "out" / row["name"]
        if (
            path.resolve().parent != self.root / job / "out"
            or path.stat().st_size > api.MAX_ASSET
        ):
            raise Problem("INVALID_ASSET")
        return api.verify_asset(row, path.read_bytes())

    def recover(self):
        # Called only by the exclusive runner after a restart, never on API reload.
        with self.db() as db:
            db.execute("UPDATE jobs SET status='interrupted' WHERE status='running'")
            db.execute("UPDATE jobs SET status='cancelled' WHERE status='stopping'")

    def claim(self):
        with self.db() as db:
            row = db.execute(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY updated LIMIT 1"
            ).fetchone()
            if row:
                spec = json.loads(row["spec"])
                try:
                    if row["version"] != api.VERSION:
                        raise Problem("PC_VERSION_MISMATCH")
                    self.require_media(spec)
                except Problem as exc:
                    db.execute(
                        "UPDATE jobs SET status='failed',error=? WHERE job=?",
                        (str(exc), row["job"]),
                    )
                    return
                db.execute(
                    "UPDATE jobs SET status='running',updated=? WHERE job=?",
                    (time.time(), row["job"]),
                )
                return row["job"], spec

    def stopping(self, job):
        with self.db() as db:
            return (
                db.execute("SELECT status FROM jobs WHERE job=?", (job,)).fetchone()[0]
                == "stopping"
            )

    def finish(self, job, status, error=None):
        with self.db() as db:
            db.execute(
                """UPDATE jobs SET status=CASE WHEN status='stopping' THEN 'cancelled' ELSE ? END,
                        error=?,updated=? WHERE job=? AND status IN ('running','stopping')""",
                (status, error, time.time(), job),
            )

    def expire(self):
        # Keep partial commits until explicitly released. Never recycle a job ID.
        with self.db() as db:
            rows = db.execute(
                """SELECT job FROM jobs WHERE pinned=0 AND (status IN ('cancelled','deleting')
                OR (status IN ('ready','failed','interrupted','awaiting_upload') AND updated<?))""",
                (time.time() - 7 * 86400,),
            ).fetchall()
            for row in rows:
                db.execute(
                    "UPDATE jobs SET status='deleting',spec='',code=NULL,session=NULL WHERE job=?",
                    (row["job"],),
                )
        for row in rows:
            shutil.rmtree(self.root / row["job"], ignore_errors=True)
            if not (self.root / row["job"]).exists():
                with self.db() as db:
                    db.execute(
                        "UPDATE jobs SET status='expired' WHERE job=?", (row["job"],)
                    )

    def rpc(self, env):
        auth = env.get("HTTP_AUTHORIZATION", "")
        if not hmac.compare_digest(auth.encode(), b"Bearer " + self.token.encode()):
            raise Problem("FORBIDDEN")
        path = re.fullmatch(
            r"/v1/([0-9a-f]{20})/([a-z]+|asset/[0-9]{1,4})", env["PATH_INFO"]
        )
        scope = env.get("HTTP_X_SCOPE", "")
        if not path or env["REQUEST_METHOD"] != "POST" or not api.HASH.fullmatch(scope):
            raise Problem("INVALID_REQUEST")
        job, action = path.groups()
        length = int(env.get("CONTENT_LENGTH") or 0)
        if action == "upload":
            return self.upload(job, scope, env["wsgi.input"], length)
        if action.startswith("asset/"):
            return self.asset(job, scope, int(action[6:]))
        if not 0 <= length <= api.MAX_JSON:
            raise Problem("INVALID_REQUEST")
        data = json.loads(env["wsgi.input"].read(length) or b"{}")
        return self.call(job, scope, action, data)

    def __call__(self, env, start):
        headers = [
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
        ]
        status = "200 OK"
        try:
            if env["PATH_INFO"].startswith("/read/"):
                return reader.serve(self, env, start, headers)
            result = self.rpc(env)
        except (Problem, ValueError, TypeError, KeyError, RecursionError) as exc:
            error = str(exc) if isinstance(exc, Problem) else "INVALID_REQUEST"
            status = "403 Forbidden" if error == "FORBIDDEN" else "400 Bad Request"
            result = dict(error=error)
        except Exception:
            result = dict(error="NODE_UNAVAILABLE")
            status = "503 Service Unavailable"
        binary = isinstance(result, bytes)
        start(
            status,
            headers
            + [
                (
                    "Content-Type",
                    "application/octet-stream" if binary else "application/json",
                )
            ],
        )
        return [result if binary else json.dumps(result, ensure_ascii=False).encode()]


def application():
    pipeline.assert_node()
    os.umask(0o077)
    return Service(
        Path(os.environ["MYLIBRARY_JOBS"]), os.environ["MYLIBRARY_NODE_TOKEN"]
    )
