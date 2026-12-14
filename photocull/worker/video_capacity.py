from __future__ import annotations

import os
from pathlib import Path

MAX_CONVERSIONS = 4


def video_capacity(
    cgroup_root: Path = Path("/sys/fs/cgroup"), membership: Path = Path("/proc/self/cgroup")
) -> int:
    cpus = float(len(os.sched_getaffinity(0)))
    group = cgroup_root
    try:
        for line in membership.read_text().splitlines():
            if line.startswith("0::/"):
                group = cgroup_root / line.removeprefix("0::/")
                break
    except OSError:
        pass

    # A quota on any visible parent also limits the worker's FFmpeg children.
    while group.is_relative_to(cgroup_root):
        try:
            quota, period = (group / "cpu.max").read_text().split()
            if quota != "max":
                cpus = min(cpus, int(quota) / int(period))
        except (OSError, ValueError, ZeroDivisionError):
            pass
        group = group.parent

    # Leave capacity for catalog work and limit parallel reads from the media disk.
    return max(1, min(MAX_CONVERSIONS, int(cpus / 2)))
