#!/usr/bin/env python3
"""Return success when Bun's cache and ~/src can share CoW blocks."""

# /// script
# requires-python = ">=3.11"
# ///

from __future__ import annotations

import os
import platform
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Mount:
    mount_id: int
    device: str
    mountpoint: Path
    filesystem: str
    source: str


def unescape_mount_field(field: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), field)


def read_mounts() -> list[Mount]:
    mounts: list[Mount] = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        before, separator, after = line.partition(" - ")
        if not separator:
            continue
        left = before.split()
        right = after.split()
        if len(left) < 5 or len(right) < 2:
            continue
        mounts.append(
            Mount(
                mount_id=int(left[0]),
                device=left[2],
                mountpoint=Path(unescape_mount_field(left[4])),
                filesystem=right[0],
                source=unescape_mount_field(right[1]),
            )
        )
    return mounts


def mount_for(path: Path, mounts: list[Mount]) -> Mount | None:
    resolved = path.expanduser().resolve(strict=False)
    matches = [mount for mount in mounts if resolved.is_relative_to(mount.mountpoint)]
    return max(matches, key=lambda mount: len(mount.mountpoint.parts), default=None)


def zfs_pool(mount: Mount) -> str | None:
    source = mount.source.split("[", maxsplit=1)[0].rstrip("/")
    if not source or source.startswith("/"):
        return None
    return source.split("/", maxsplit=1)[0]


def kernel_at_least(major: int, minor: int) -> bool:
    match = re.match(r"^(\d+)\.(\d+)", platform.release())
    if match is None:
        return False
    return (int(match.group(1)), int(match.group(2))) >= (major, minor)


def supports_cow_copy(source: Path, destination: Path) -> bool:
    if not source.is_dir():
        return False

    mounts = read_mounts()
    source_mount = mount_for(source, mounts)
    destination_mount = mount_for(destination, mounts)
    if source_mount is None or destination_mount is None:
        return False

    if source_mount.filesystem == destination_mount.filesystem == "zfs":
        source_pool = zfs_pool(source_mount)
        return source_pool is not None and source_pool == zfs_pool(destination_mount)

    if source_mount.filesystem == destination_mount.filesystem == "btrfs":
        if source_mount.device != destination_mount.device:
            return False
        return source_mount.mount_id == destination_mount.mount_id or kernel_at_least(5, 18)

    return False


def global_config_path() -> Path:
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME")
    if xdg_config_home and Path(xdg_config_home).is_absolute():
        return Path(xdg_config_home) / ".bunfig.toml"
    return Path.home() / ".bunfig.toml"


def cache_path() -> Path | None:
    env_cache = os.environ.get("BUN_INSTALL_CACHE_DIR")
    if env_cache:
        path = Path(env_cache).expanduser()
        return path if path.is_absolute() else None

    config_path = global_config_path()
    if config_path.exists():
        try:
            config = tomllib.loads(config_path.read_text())
        except (OSError, tomllib.TOMLDecodeError):
            config = {}
        install = config.get("install", {})
        if isinstance(install, dict):
            cache = install.get("cache", {})
            configured = cache.get("dir") if isinstance(cache, dict) else cache
            if isinstance(configured, str):
                path = Path(configured).expanduser()
                return path if path.is_absolute() else config_path.parent / path

    bun_install = Path(os.environ.get("BUN_INSTALL", "~/.bun")).expanduser()
    return bun_install / "install" / "cache" if bun_install.is_absolute() else None


def main() -> int:
    if sys.argv[1:] not in ([], ["--check"]):
        print(f"usage: {Path(sys.argv[0]).name} [--check]", file=sys.stderr)
        return 2
    try:
        cache = cache_path()
        enabled = cache is not None and supports_cow_copy(Path.home() / "src", cache)
    except OSError:
        enabled = False
    return 0 if enabled else 1


if __name__ == "__main__":
    raise SystemExit(main())
