from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Literal

from photocull.db import write
from photocull.media.derivatives import Variant

LIVE_LIMIT = 512
RETRY_SECONDS = 60 * 5
JobGroup = Literal["playback", "requested", "lookahead", "background"]
LIVE_LEASE = """SELECT 1 FROM playback_leases AS l
                WHERE l.asset_id = f.asset_id AND l.variant = f.variant
                  AND l.version = f.version AND l.expires_at > ?"""
URGENT_SEGMENT = f"""f.variant LIKE '%.ts' AND ((f.transient = 0 AND f.priority = 1)
                    OR EXISTS ({LIVE_LEASE} AND l.urgent = 1))"""


@dataclass(frozen=True)
class DerivativeJob:
    asset_id: int
    path: str
    kind: str
    source_key: str
    version: str
    variant: str
    priority: int

    @property
    def key(self) -> tuple[int, str, str]:
        return self.asset_id, self.variant, self.version


def cache_status(db: sqlite3.Connection, asset_id: int, variant: str, version: str):
    return db.execute(
        """SELECT status, priority, last_access, transient FROM derivative_files
           WHERE asset_id = ? AND variant = ? AND version = ?""",
        (asset_id, variant, version),
    ).fetchone()


def request_file(
    db: sqlite3.Connection,
    asset_id: int,
    variant: Variant,
    version: str,
    now: float,
    *,
    priority: int = 1,
) -> str:
    with write(db):
        return enqueue_file(db, asset_id, variant, version, now, priority=priority)


def enqueue_file(db, asset_id, variant, version, now, *, priority, transient=False):
    """Queue work inside the caller's write transaction."""
    key = (asset_id, variant.name, version)
    if row := cache_status(db, *key):
        if row["status"] in {"running", "pending"}:
            if priority > row["priority"] or (row["transient"] and not transient):
                db.execute(
                    """UPDATE derivative_files SET priority = max(priority, ?),
                       transient = min(transient, ?), requested_at = ?
                       WHERE asset_id = ? AND variant = ? AND version = ?""",
                    (priority, transient, now, *key),
                )
            return "pending"
        if row["status"] == "error" and now - row["last_access"] < RETRY_SECONDS:
            return "error"
    queued = db.execute(
        "SELECT count(*) FROM derivative_files WHERE status = 'pending'"
    ).fetchone()[0]
    if queued >= LIVE_LIMIT:
        return "busy"
    db.execute(
        """INSERT INTO derivative_files
           (asset_id, variant, version, tier, status, priority, requested_at, last_access,
            transient)
           VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?)
           ON CONFLICT (asset_id, variant, version) DO UPDATE SET
               status = 'pending', priority = excluded.priority, transient = excluded.transient,
               requested_at = excluded.requested_at, last_access = excluded.last_access,
               byte_size = 0, attempts = 0""",
        (*key, variant.tier, priority, now, now, transient),
    )
    return "pending"


def claim_files(
    db: sqlite3.Connection, recipe: str, group: JobGroup, now: float
) -> list[DerivativeJob]:
    allowed, args = {
        "playback": (URGENT_SEGMENT, (now,)),
        "requested": (
            f"""f.variant NOT LIKE '%.ts' AND ((f.transient = 0 AND f.priority = 1)
                OR EXISTS ({LIVE_LEASE} AND l.urgent = 1))""",
            (now,),
        ),
        "lookahead": (f"f.variant LIKE '%.ts' AND EXISTS ({LIVE_LEASE} AND l.urgent = 0)", (now,)),
        "background": ("f.priority = 0 AND f.transient = 0", ()),
    }[group]
    sql = f"""
        SELECT f.asset_id, a.path, a.kind, a.source_key, f.version, f.variant, f.priority
        FROM derivative_files AS f JOIN assets AS a ON a.id = f.asset_id
        WHERE f.status = 'pending' AND a.active = 1 AND f.version = a.content_hash || '-' || ?
          AND f.requested_at <= ?
          AND ({allowed}) ORDER BY f.requested_at LIMIT 1
    """
    params = (recipe, now, *args)
    if db.execute(sql, params).fetchone() is None:
        return []
    with write(db):
        first = db.execute(sql, params).fetchone()
        if first is None:
            return []
        rows = [first]
        if not first["variant"].endswith((".mp4", ".ts")):
            rows.extend(
                db.execute(
                    """SELECT f.asset_id, a.path, a.kind, a.source_key, f.version,
                              f.variant, f.priority
                       FROM derivative_files AS f JOIN assets AS a ON a.id = f.asset_id
                       WHERE f.asset_id = ? AND f.version = ? AND f.status = 'pending'
                         AND f.variant <> ?
                         AND f.variant NOT LIKE '%.mp4' AND f.variant NOT LIKE '%.ts'
                       ORDER BY f.priority DESC, f.requested_at LIMIT 3""",
                    (first["asset_id"], first["version"], first["variant"]),
                )
            )
        jobs = [DerivativeJob(**dict(row)) for row in rows]
        db.executemany(
            """UPDATE derivative_files SET status = 'running', attempts = attempts + 1
               WHERE asset_id = ? AND variant = ? AND version = ?""",
            (job.key for job in jobs),
        )
        return jobs


def playback_waiting(db, recipe: str, now: float) -> bool:
    return (
        db.execute(
            f"""SELECT 1 FROM derivative_files AS f JOIN assets AS a ON a.id = f.asset_id
            WHERE f.status = 'pending' AND a.active = 1 AND f.version = a.content_hash || '-' || ?
              AND ({URGENT_SEGMENT}) LIMIT 1""",
            (recipe, now),
        ).fetchone()
        is not None
    )


def can_interrupt_video(db, job: DerivativeJob, now: float) -> bool:
    return (
        db.execute(
            f"""SELECT 1 FROM derivative_files AS f WHERE f.asset_id = ? AND f.variant = ?
              AND f.version = ? AND f.priority = 0
              AND NOT EXISTS ({LIVE_LEASE} AND l.urgent = 1)""",
            (*job.key, now),
        ).fetchone()
        is not None
    )


def requeue_interrupted_video(db, job: DerivativeJob, now: float) -> None:
    with write(db):
        db.execute(
            f"""UPDATE derivative_files AS f SET status = 'pending', attempts = attempts - 1,
               requested_at = CASE WHEN priority = 0 AND NOT EXISTS ({LIVE_LEASE} AND l.urgent = 1)
                                   THEN ? ELSE ? END
               WHERE asset_id = ? AND variant = ? AND version = ? AND status = 'running'""",
            (now, now + 12, now, *job.key),
        )


def recover_files(db: sqlite3.Connection) -> list[sqlite3.Row]:
    with write(db):
        interrupted = db.execute("""
            SELECT asset_id, variant, version FROM derivative_files WHERE status = 'running'
        """).fetchall()
        db.execute("""
            UPDATE derivative_files
            SET status = CASE WHEN attempts >= 3 THEN 'error' ELSE 'pending' END
            WHERE status = 'running'
        """)
    return interrupted


def discard_stale_requests(db: sqlite3.Connection, recipe: str) -> None:
    with write(db):
        db.execute(
            """DELETE FROM derivative_files
               WHERE status = 'pending' AND NOT EXISTS (
                   SELECT 1 FROM assets
                   WHERE id = asset_id AND active = 1 AND version = content_hash || '-' || ?
               )""",
            (recipe,),
        )


def finish_files(
    db: sqlite3.Connection,
    jobs: list[DerivativeJob],
    sizes: dict[str, int],
    blurhash: str | None,
    now: float,
) -> None:
    with write(db):
        db.executemany(
            """UPDATE derivative_files SET status = ?, byte_size = ?, last_access = ?
               WHERE asset_id = ? AND variant = ? AND version = ? AND status = 'running'""",
            (
                (
                    "ready" if job.variant in sizes else "error",
                    sizes.get(job.variant, 0),
                    now,
                    *job.key,
                )
                for job in jobs
            ),
        )
        if blurhash:
            db.execute(
                """INSERT INTO derivative_placeholders(asset_id, version, blurhash)
                   VALUES (?, ?, ?) ON CONFLICT (asset_id) DO UPDATE SET
                       version = excluded.version, blurhash = excluded.blurhash""",
                (jobs[0].asset_id, jobs[0].version, blurhash),
            )


def touch_files(db: sqlite3.Connection, hits: list[tuple[float, int, str, str]]) -> None:
    with write(db):
        db.executemany(
            """UPDATE derivative_files SET last_access = max(last_access, ?), hits = hits + 1
               WHERE asset_id = ? AND variant = ? AND version = ? AND status = 'ready'""",
            hits,
        )
