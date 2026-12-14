from __future__ import annotations

from dataclasses import dataclass

from photocull.db import write
from photocull.db.derivatives import LIVE_LEASE, cache_status, enqueue_file
from photocull.media.derivatives import Variant

REQUEST_TTL = 40
LOOKAHEAD_TTL = 12
SESSION_TTL = 120


@dataclass(frozen=True)
class Playback:
    session: str
    generation: int

    @classmethod
    def parse(cls, token: str) -> Playback:
        session, generation = token.split(".")
        return cls(session, int(generation))


def _discard_unused(db, now):
    db.execute(
        f"""DELETE FROM derivative_files AS f WHERE f.status = 'pending' AND f.transient = 1
            AND NOT EXISTS ({LIVE_LEASE})""",
        (now,),
    )


def _set_session(db, playback: Playback, now: float, *, active: bool) -> bool:
    previous = db.execute(
        "SELECT generation, active FROM playback_sessions WHERE id = ?", (playback.session,)
    ).fetchone()
    if previous and (
        previous["generation"] > playback.generation
        or (previous["generation"] == playback.generation and not previous["active"])
    ):
        return False
    db.execute(
        """INSERT INTO playback_sessions(id, generation, active, updated_at) VALUES (?, ?, ?, ?)
           ON CONFLICT (id) DO UPDATE SET generation = excluded.generation,
               active = excluded.active, updated_at = excluded.updated_at""",
        (playback.session, playback.generation, active, now),
    )
    if previous and (previous["generation"] != playback.generation or not active):
        db.execute("DELETE FROM playback_leases WHERE session_id = ?", (playback.session,))
        _discard_unused(db, now)
    return True


def _lease(db, playback, waiter, asset_id, variant, version, now, *, urgent):
    status = enqueue_file(db, asset_id, variant, version, now, priority=0, transient=True)
    if status == "pending":
        if urgent:
            db.execute(
                """UPDATE derivative_files SET requested_at = ? WHERE asset_id = ? AND variant = ?
                   AND version = ? AND status = 'pending' AND requested_at > ?""",
                (now, asset_id, variant.name, version, now),
            )
        db.execute(
            """INSERT INTO playback_leases
               (session_id, waiter, asset_id, variant, version, urgent, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (session_id, waiter) DO UPDATE SET asset_id = excluded.asset_id,
                   variant = excluded.variant, version = excluded.version,
                   expires_at = excluded.expires_at""",
            (
                playback.session,
                waiter,
                asset_id,
                variant.name,
                version,
                urgent,
                now + (REQUEST_TTL if urgent else LOOKAHEAD_TTL),
            ),
        )
    return status


def request_playback(
    db,
    playback: Playback,
    waiter: str,
    asset_id: int,
    version: str,
    now: float,
    *,
    variant: Variant | None,
    next_variant: Variant | None,
) -> str:
    with write(db):
        if not _set_session(db, playback, now, active=True):
            return "closed"
        status = "ready"
        if variant is not None:
            status = _lease(db, playback, waiter, asset_id, variant, version, now, urgent=True)
        if status in {"ready", "pending"} and (next_variant is not None or waiter != "file"):
            removed = db.execute(
                "DELETE FROM playback_leases WHERE session_id = ? AND urgent = 0",
                (playback.session,),
            ).rowcount
            if removed:
                _discard_unused(db, now)
            if next_variant is not None:
                cached = cache_status(db, asset_id, next_variant.name, version)
                if not cached or cached["status"] != "ready":
                    _lease(db, playback, "next", asset_id, next_variant, version, now, urgent=False)
        return status


def is_current(db, playback: Playback) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM playback_sessions WHERE id = ? AND generation = ? AND active = 1",
            (playback.session, playback.generation),
        ).fetchone()
        is not None
    )


def release_playback(db, playback: Playback, waiter: str, now: float) -> None:
    with write(db):
        removed = db.execute(
            "DELETE FROM playback_leases WHERE session_id = ? AND waiter = ?",
            (playback.session, waiter),
        ).rowcount
        if removed:
            _discard_unused(db, now)


def end_playback(db, playback: Playback, now: float) -> None:
    with write(db):
        _set_session(db, playback, now, active=False)


def expire_playback(db, now: float) -> None:
    with write(db):
        db.execute("DELETE FROM playback_sessions WHERE updated_at <= ?", (now - SESSION_TTL,))
        db.execute("DELETE FROM playback_leases WHERE expires_at <= ?", (now,))
        _discard_unused(db, now)
