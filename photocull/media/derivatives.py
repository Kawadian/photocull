from __future__ import annotations

import math
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Literal

from photocull.config import DerivativeSettings, Settings

Tier = Literal["hot", "large"]
ENCODING_REVISION = "2"
WORKER_RECIPE_FILE = "derivative-worker-recipe"
WORKER_DISABLED = "disabled"
VERSION_PATTERN = r"^[0-9a-f]{64}-[0-9a-f]{16}$"
VIDEO_LIMITS = {
    "video-480.mp4": (854, 480, "850k", "64k"),
    "video-720.mp4": (1280, 720, "2M", "96k"),
}

SEGMENT_SECONDS = 4
MAX_SEGMENTS = 21600
STREAM_LIMITS = {
    360: (640, 360, "400k", "48k"),
    480: VIDEO_LIMITS["video-480.mp4"],
    720: VIDEO_LIMITS["video-720.mp4"],
}
STREAM_BANDWIDTH = {360: 560000, 480: 1100000, 720: 2500000}


@dataclass(frozen=True)
class Variant:
    name: str
    tier: Tier
    mime: str
    edge: int | None = None
    include_location: bool = False
    segment: int | None = None

    @property
    def extension(self) -> str:
        return self.name.rsplit(".", 1)[1]


VARIANTS = {
    f"{prefix}-{edge}.{ext}": Variant(f"{prefix}-{edge}.{ext}", tier, mime, edge)
    for prefix, tier, edges in (("grid", "hot", (256, 512)), ("fit", "large", (1280, 1920, 2560)))
    for edge in edges
    for ext, mime in (("avif", "image/avif"), ("webp", "image/webp"), ("jpg", "image/jpeg"))
}
VARIANTS["native.jpg"] = Variant("native.jpg", "large", "image/jpeg")
VARIANTS.update({name: Variant(name, "large", "video/mp4") for name in VIDEO_LIMITS})
VARIANTS["location-photo.jpg"] = Variant("location-photo.jpg", "large", "image/jpeg", 2560, True)
VARIANTS["location-video.mp4"] = Variant("location-video.mp4", "large", "video/mp4", None, True)
VIDEO_LIMITS["location-video.mp4"] = VIDEO_LIMITS["video-720.mp4"]


def segment_count(duration: float | None) -> int:
    if duration is None or not 0 < duration <= SEGMENT_SECONDS * MAX_SEGMENTS:
        return 0
    return math.ceil(duration / SEGMENT_SECONDS)


def find_variant(name: str) -> Variant | None:
    if name in VARIANTS:
        return VARIANTS[name]
    match = re.fullmatch(r"stream-(360|480|720)-(0|[1-9][0-9]{0,4})\.ts", name)
    if match and (index := int(match[2])) < MAX_SEGMENTS:
        return Variant(name, "large", "video/mp2t", edge=int(match[1]), segment=index)
    return None


def playlist(name: str, duration: float, suffix: str = "") -> str | None:
    lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-INDEPENDENT-SEGMENTS"]
    if name == "master.m3u8":
        for height, bandwidth in STREAM_BANDWIDTH.items():
            lines.extend([f"#EXT-X-STREAM-INF:BANDWIDTH={bandwidth}", f"{height}.m3u8{suffix}"])
    else:
        quality = name.removesuffix(".m3u8")
        if name != quality + ".m3u8" or quality not in {"360", "480", "720"}:
            return None
        lines.extend([f"#EXT-X-TARGETDURATION:{SEGMENT_SECONDS}", "#EXT-X-PLAYLIST-TYPE:VOD"])
        for index in range(segment_count(duration)):
            length = min(SEGMENT_SECONDS, duration - index * SEGMENT_SECONDS)
            lines.extend([f"#EXTINF:{length:.6f},", f"stream-{quality}-{index}.ts{suffix}"])
        lines.append("#EXT-X-ENDLIST")
    return "\n".join(lines) + "\n"


def recipe(config: DerivativeSettings) -> str:
    settings = (ENCODING_REVISION, config.avif_quality, config.webp_quality, config.jpeg_quality)
    return sha256(repr(settings).encode()).hexdigest()[:16]


def relative_path(library: str, asset_id: int, variant: Variant, version: str) -> Path:
    if not re.fullmatch(VERSION_PATTERN, version):
        raise ValueError("Invalid derivative version")
    return Path(library) / str(asset_id // 1000) / f"{asset_id}-{version}-{variant.name}"


def derivative_path(
    settings: Settings, library: str, asset_id: int, variant: Variant, version: str
) -> Path:
    return settings.derivative_root(variant.tier) / relative_path(
        library, asset_id, variant, version
    )
