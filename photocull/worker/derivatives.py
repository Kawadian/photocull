from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager, suppress
from functools import partial
from pathlib import Path
from threading import Event

from photocull.config import Settings
from photocull.db import derivatives as queue
from photocull.db import write
from photocull.db.playback import expire_playback
from photocull.media.artifacts import (
    open_artifact,
    open_regular,
    prune_artifacts,
    stage_artifact,
    unlink_artifact,
)
from photocull.media.derivatives import (
    STREAM_LIMITS,
    VARIANTS,
    VIDEO_LIMITS,
    WORKER_DISABLED,
    WORKER_RECIPE_FILE,
    derivative_path,
    find_variant,
    recipe,
)
from photocull.media.walk import MediaJail, SourceChanged, open_directory, source_key
from photocull.worker.video_capacity import MAX_CONVERSIONS, video_capacity

LOG = logging.getLogger(__name__)
MIB = 1024 * 1024
FILE_BUDGET_DIVISOR = 8


def encode_image(pixels, variant, settings, file, *, coordinates=None) -> None:
    from PIL import Image

    from photocull.media.color import SRGB
    from photocull.worker.location import jpeg_exif

    ext = variant.extension
    format_name, options = {
        "jpg": ("JPEG", {"quality": settings.jpeg_quality, "progressive": True, "optimize": True}),
        "avif": ("AVIF", {"quality": settings.avif_quality, "speed": 8, "max_threads": 1}),
        "webp": ("WEBP", {"quality": settings.webp_quality, "method": 4}),
    }[ext]
    if variant.include_location and coordinates is not None:
        options["exif"] = jpeg_exif(coordinates)
    # Construct clean pixels explicitly. Pillow plugins can otherwise inherit source metadata.
    with pixels.copy() as image:
        image.info.clear()
        if variant.edge:
            image.thumbnail((variant.edge, variant.edge), Image.Resampling.LANCZOS)
        image.save(file, format=format_name, icc_profile=SRGB, **options)


def image_blurhash(image) -> str:
    import blurhash
    from PIL import Image

    with (
        image.resize((24, 24), Image.Resampling.BILINEAR) as resized,
        resized.convert("RGB") as sample,
    ):
        pixels = sample.tobytes()
    rgb = list(zip(pixels[::3], pixels[1::3], pixels[2::3], strict=True))
    return blurhash.encode([rgb[i : i + 24] for i in range(0, len(rgb), 24)], 4, 3)


@contextmanager
def staged_image(target: Path, pixels, variant, settings, *, coordinates=None):
    with stage_artifact(target, ".derivative-") as file:
        encode_image(pixels, variant, settings, file, coordinates=coordinates)
        file.close()
        yield Path(file.name)


def _generate(settings: Settings, library: str, jobs: list[queue.DerivativeJob], pulse: Callable):
    from PIL import Image

    from photocull.media.cache import cache_path
    from photocull.media.decode import decode_source
    from photocull.worker.insights.video import proxy
    from photocull.worker.location import read_coordinates

    first = jobs[0]
    config = settings.derivatives
    jail = MediaJail(settings.libraries[library], settings.state_dir, validate=False)
    sizes = {}
    blurhash = None

    def verify(fd):
        if source_key(os.fstat(fd)) != first.source_key:
            raise SourceChanged("Media changed since scan")

    with jail.open_media(first.path) as (fd, _), ExitStack() as stack:
        verify(fd)
        video = first.variant in VIDEO_LIMITS or first.variant.endswith(".ts")
        if not video:
            digest = first.version.split("-", 1)[0]
            legacy = cache_path(settings.library_state(library), "previews", first.asset_id, digest)
            pixels = None
            if first.kind == "video":
                with suppress(OSError):
                    poster, _ = stack.enter_context(open_artifact(legacy))
                    handle = stack.enter_context(os.fdopen(poster, "rb", closefd=False))
                    pixels = stack.enter_context(Image.open(handle))
            if pixels is None:
                pixels, _ = decode_source(fd, first.kind, color_managed=True)
                stack.enter_context(pixels)
            blurhash = image_blurhash(pixels)
        for job in jobs:
            try:
                pulse()
                variant = find_variant(job.variant)
                if variant is None:
                    raise ValueError("Unknown derivative")
                target = derivative_path(settings, library, job.asset_id, variant, job.version)
                tier_mib = config.hot_mib if variant.tier == "hot" else config.large_mib
                budget = tier_mib * MIB // FILE_BUDGET_DIVISOR
                coordinates = (
                    read_coordinates(settings, fd, pulse) if variant.include_location else None
                )
                output = (
                    proxy(
                        f"/proc/self/fd/{fd}",
                        fd,
                        1,
                        target,
                        pulse,
                        limits=STREAM_LIMITS[variant.edge]
                        if variant.segment is not None
                        else VIDEO_LIMITS[job.variant],
                        segment=variant.segment,
                        max_bytes=budget,
                        coordinates=coordinates,
                    )
                    if video
                    else staged_image(target, pixels, variant, config, coordinates=coordinates)
                )
                with output as staged:
                    with jail.open_media(first.path) as (current, _):
                        verify(current)
                    with open_regular(None, str(staged)) as (staged_fd, info):
                        size = info.st_size
                        if not 0 < size <= budget:
                            raise ValueError("File exceeds the derivative cache limit")
                        os.fchmod(staged_fd, 0o600 if variant.include_location else 0o644)
                    staged.replace(staged.with_name(target.name))
                    sizes[job.variant] = size
            except InterruptedError:
                break
            except Exception as error:
                LOG.warning(
                    "Derivative %s/%s %s failed: %s", library, job.asset_id, job.variant, error
                )
    return sizes, blurhash


class Derivatives:
    def __init__(self, settings: Settings, workers, stack: ExitStack, stop):
        self.settings = settings
        self.catalogs = {worker.state.name: worker.db for worker in workers}
        self.enabled = settings.derivatives.enabled and bool(self.catalogs)
        self.recipe = recipe(settings.derivatives)
        self.pending: dict[Future, tuple[str, list[queue.DerivativeJob], Event]] = {}
        self.capacity = 1
        self.next_capacity_check = 0.0
        self.next_maintenance = 0.0
        self.next_warmup = 0.0
        self.cursor = 0
        self.warm_cursor = 0
        advertised = self.recipe if self.enabled else WORKER_DISABLED
        for name in self.catalogs:
            target = settings.library_state(name) / WORKER_RECIPE_FILE
            with stage_artifact(target, ".recipe-") as file:
                file.write(f"{os.getpid()} {advertised}\n".encode("ascii"))
                file.close()
                staged = Path(file.name)
                staged.replace(staged.with_name(target.name))
        LOG.info("Derivative worker recipe: %s", advertised)
        if self.enabled:
            self.pool = stack.enter_context(
                ThreadPoolExecutor(max_workers=MAX_CONVERSIONS, initializer=os.nice, initargs=(8,))
            )
            for name, db in self.catalogs.items():
                for entry in queue.recover_files(db):
                    if variant := find_variant(entry["variant"]):
                        with suppress(OSError, ValueError):
                            unlink_artifact(
                                derivative_path(
                                    settings, name, entry["asset_id"], variant, entry["version"]
                                )
                            )
            for tier in ("hot", "large"):
                root = settings.derivative_root(tier)
                for name in self.catalogs:
                    directory = (root / name).absolute()
                    with (
                        suppress(FileNotFoundError, NotADirectoryError),
                        open_directory(directory) as parent,
                    ):
                        for shard in os.listdir(parent):
                            if shard.isascii() and shard.isdecimal():
                                prune_artifacts(directory / shard, ".derivative-*")
                                prune_artifacts(directory / shard, ".video-*")
        self.stop = stop

    def _pulse(self, interrupt: Event) -> None:
        if self.stop.is_set() or interrupt.is_set():
            raise InterruptedError("Derivative interrupted")

    def _maintain(self, now: float) -> None:
        for db in self.catalogs.values():
            expire_playback(db, now)
            queue.discard_stale_requests(db, self.recipe)
        self._trim()

    def _trim(self) -> None:
        config = self.settings.derivatives
        for tier, budget in (("hot", config.hot_mib * MIB), ("large", config.large_mib * MIB)):
            usage = self._usage(tier)
            while usage > budget:
                candidates = []
                for name, db in self.catalogs.items():
                    row = db.execute(
                        """SELECT asset_id, variant, version, byte_size, last_access
                           FROM derivative_files WHERE tier = ? AND status = 'ready'
                           ORDER BY last_access LIMIT 1""",
                        (tier,),
                    ).fetchone()
                    if row:
                        candidates.append((row["last_access"], name, row))
                if not candidates:
                    break
                _, name, oldest = min(candidates)
                variant = find_variant(oldest["variant"])
                key = (oldest["asset_id"], oldest["variant"], oldest["version"])
                if variant:
                    try:
                        unlink_artifact(
                            derivative_path(self.settings, name, key[0], variant, key[2])
                        )
                    except OSError as error:
                        LOG.warning("Could not evict derivative %s/%s: %s", name, key[0], error)
                        break
                with write(self.catalogs[name]):
                    self.catalogs[name].execute(
                        """DELETE FROM derivative_files
                           WHERE asset_id = ? AND variant = ? AND version = ?
                             AND status = 'ready'""",
                        key,
                    )
                usage -= oldest["byte_size"]

    def _usage(self, tier: str) -> int:
        return sum(
            db.execute("SELECT byte_size FROM derivative_usage WHERE tier = ?", (tier,)).fetchone()[
                0
            ]
            for db in self.catalogs.values()
        )

    def _prewarm(self, names: tuple[str, ...], now: float) -> bool:
        limit = self.settings.derivatives.prewarm
        if (
            not limit
            or now < self.next_warmup
            or self._usage("hot") > self.settings.derivatives.hot_mib * MIB * 0.8
        ):
            return False
        for offset in range(len(names)):
            index = (self.warm_cursor + offset) % len(names)
            name = names[index]
            db = self.catalogs[name]
            row = db.execute(
                """WITH recent_access AS (
                       SELECT asset_id FROM derivative_files
                       WHERE tier = 'hot' AND status = 'ready' AND hits > 0 AND last_access >= ?
                       ORDER BY last_access DESC LIMIT 160
                   ), viewed_day AS (
                       SELECT a.day FROM recent_access AS d JOIN assets AS a ON a.id = d.asset_id
                       GROUP BY a.day ORDER BY count(*) DESC, a.day DESC LIMIT 1
                   ), newest AS (
                       SELECT a.id, a.content_hash FROM assets AS a
                       JOIN jobs AS p ON p.asset_id = a.id AND p.stage = 'preview'
                       WHERE a.active = 1 AND p.status = 'done'
                       ORDER BY a.day DESC, a.timeline_time DESC, a.id DESC LIMIT ?
                   ), viewed AS (
                       SELECT a.id, a.content_hash FROM assets AS a
                       JOIN jobs AS p ON p.asset_id = a.id AND p.stage = 'preview'
                       WHERE a.active = 1 AND p.status = 'done'
                         AND a.day = (SELECT day FROM viewed_day)
                       ORDER BY a.timeline_time DESC, a.id DESC LIMIT ?
                   ), candidates AS (
                       SELECT * FROM newest UNION ALL SELECT * FROM viewed
                   )
                   SELECT c.id, c.content_hash || '-' || ? AS version FROM candidates AS c
                   WHERE length(c.content_hash) = 64 AND NOT EXISTS (
                       SELECT 1 FROM derivative_files AS d
                       WHERE d.asset_id = c.id AND d.variant = 'grid-256.avif'
                         AND d.version = c.content_hash || '-' || ?
                   ) LIMIT 1""",
                (now - 604800, limit, limit, self.recipe, self.recipe),
            ).fetchone()
            if row:
                self.warm_cursor = (index + 1) % len(names)
                return (
                    queue.request_file(
                        db, row["id"], VARIANTS["grid-256.avif"], row["version"], now, priority=0
                    )
                    == "pending"
                )
        self.next_warmup = now + 15
        return False

    def step(self, *, available: bool, idle: bool, playback_only: bool = False) -> bool:
        if not self.enabled:
            return False
        now = time.time()
        finished = False
        for future in tuple(self.pending):
            if not future.done():
                continue
            name, jobs, interrupt = self.pending.pop(future)
            try:
                sizes, blurhash = future.result()
            except Exception as error:
                LOG.warning(
                    "Derivative generation failed for %s/%s: %s", name, jobs[0].asset_id, error
                )
                sizes, blurhash = {}, None
            if interrupt.is_set() and not sizes:
                queue.requeue_interrupted_video(self.catalogs[name], jobs[0], now)
            else:
                queue.finish_files(self.catalogs[name], jobs, sizes, blurhash, now)
            finished = True
        if finished:
            self._trim()
        if not available:
            return False
        if now >= self.next_maintenance:
            self._maintain(now)
            self.next_maintenance = now + 30
        if now >= self.next_capacity_check:
            self.capacity = video_capacity()
            self.next_capacity_check = now + 5
        capacity = self.capacity if idle else 1
        if len(self.pending) >= capacity:
            for name, jobs, interrupt in self.pending.values():
                job = jobs[0]
                if (
                    job.variant.endswith(".mp4")
                    and not interrupt.is_set()
                    and queue.can_interrupt_video(self.catalogs[name], job, now)
                    and any(
                        queue.playback_waiting(db, self.recipe, now)
                        for db in self.catalogs.values()
                    )
                ):
                    interrupt.set()
                    break
            return False
        names = tuple(self.catalogs)
        choices: list[queue.JobGroup] = ["playback"]
        if not playback_only:
            choices.append("requested")
        if idle and not playback_only:
            choices.extend(("lookahead", "background"))
        for group in choices:
            for offset in range(len(names)):
                if len(self.pending) >= (capacity if group == "playback" else 1):
                    break
                index = (self.cursor + offset) % len(names)
                name = names[index]
                if jobs := queue.claim_files(self.catalogs[name], self.recipe, group, now):
                    self.cursor = (index + 1) % len(names)
                    interrupt = Event()
                    future = self.pool.submit(
                        _generate, self.settings, name, jobs, partial(self._pulse, interrupt)
                    )
                    self.pending[future] = (name, jobs, interrupt)
                    return True
        return idle and not playback_only and not self.pending and self._prewarm(names, now)
