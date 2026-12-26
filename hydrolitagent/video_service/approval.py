"""One-use grants. All operations run inside the caller's SQLite transaction."""

import secrets
import time

from .contract import identifier
from .errors import VideoError

TTL = 3600

# Job identity, client, source and kind are immutable. The token identifies one
# such row, a video processing attempt and no other operation.
SCHEMA = """
CREATE TABLE IF NOT EXISTS grants (
    token TEXT PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(job),
    client TEXT NOT NULL, source TEXT NOT NULL, attempt INTEGER NOT NULL,
    expires REAL NOT NULL, via TEXT, event TEXT, authorized INTEGER DEFAULT 0,
    UNIQUE(client, event)
);
CREATE INDEX IF NOT EXISTS grants_job ON grants(job, attempt);
"""


def challenge(db, row):
    if row["kind"] != "video" or row["status"] not in ("needs_consent", "failed"):
        return {}
    binding = row["job"], row["client"], row["source"], row["attempt"]
    grant = db.execute(
        """SELECT * FROM grants WHERE job=? AND client=? AND source=? AND attempt=?
           AND authorized=0 AND expires>?""",
        (*binding, time.time()),
    ).fetchone()
    if not grant:
        # Keep receipts for replay detection even after their grant expires.
        db.execute("DELETE FROM grants WHERE job=? AND event IS NULL", (row["job"],))
        token = secrets.token_hex(24)
        db.execute(
            """INSERT INTO grants(token,job,client,source,attempt,expires)
               VALUES(?,?,?,?,?,?)""",
            (token, *binding, time.time() + TTL),
        )
        grant = db.execute("SELECT * FROM grants WHERE token=?", (token,)).fetchone()
    return {
        "confirmation": grant["token"],
        "approved": grant["event"] is not None,
        "expires_at": grant["expires"],
    }


def approve(db, row, token, event, via):
    identifier(event)
    identifier(token)
    if via not in ("local", "relay"):
        raise VideoError("INVALID_REQUEST")
    prior = db.execute(
        "SELECT * FROM grants WHERE client=? AND event=?", (row["client"], event)
    ).fetchone()
    if prior:
        if (prior["job"], prior["token"], prior["via"]) != (row["job"], token, via):
            raise VideoError("EVENT_CONFLICT")
        return
    current = challenge(db, row)
    if current.get("confirmation") != token:
        raise VideoError("INVALID_CONFIRMATION")
    if current["approved"]:
        raise VideoError("ALREADY_APPROVED")
    db.execute(
        "UPDATE grants SET event=?, via=?, expires=? WHERE token=?",
        (event, via, time.time() + TTL, token),
    )


def authorize(db, row, token):
    identifier(token)
    receipt = db.execute(
        """SELECT authorized FROM grants WHERE token=? AND client=? AND job=?
           AND source=?""",
        (token, row["client"], row["job"], row["source"]),
    ).fetchone()
    if receipt and receipt["authorized"]:
        return
    current = challenge(db, row)
    if current.get("confirmation") != token:
        raise VideoError("INVALID_CONFIRMATION")
    if not current["approved"]:
        raise VideoError("APPROVAL_REQUIRED")
    db.execute("UPDATE grants SET authorized=1 WHERE token=?", (token,))
    db.execute(
        """UPDATE jobs SET status='queued', stage='queued', progress=0,
           error=NULL, queued_at=? WHERE job=?""",
        (time.time(), row["job"]),
    )


def valid(db, row):
    return (
        row["kind"] == "download"
        or db.execute(
            """SELECT 1 FROM grants WHERE job=? AND client=? AND source=? AND attempt=?
           AND authorized=1 AND event IS NOT NULL AND expires>?""",
            (row["job"], row["client"], row["source"], row["attempt"], time.time()),
        ).fetchone()
        is not None
    )
