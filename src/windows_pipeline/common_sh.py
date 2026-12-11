"""Bridge to image-apply/lib/common.sh's per-OS lookup functions.

common.sh's OS table (WIM index, driver subfolder, disk size, ComputerName)
is independently-verified, per-OS data (see that file's own header) - it is
not duplicated here as a second Python table, which would be exactly the
kind of silent-drift risk CLAUDE.md's "Version-sensitivity and brittleness"
standard warns about (two sources of truth for the same fact, only one of
which gets updated when an OS's values change). Instead this shells out to
the real common.sh, so there is only ever one table.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path


class UnknownOSError(ValueError):
    pass


def _common_sh(repo_root: Path) -> Path:
    return repo_root / "image-apply" / "lib" / "common.sh"


def _call(repo_root: Path, func: str, os_name: str) -> str:
    result = subprocess.run(
        ["bash", "-c", f'source "$1"; {func} "$2"', "_", str(_common_sh(repo_root)), os_name],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise UnknownOSError(result.stderr.strip() or f"{func} failed for OS '{os_name}'")
    return result.stdout.strip()


def validate_os(repo_root: Path, os_name: str) -> None:
    _call(repo_root, "validate_os", os_name)


def os_computer_name(repo_root: Path, os_name: str) -> str:
    return _call(repo_root, "os_computer_name", os_name)


def os_disk_size_gb(repo_root: Path, os_name: str) -> int:
    return int(_call(repo_root, "os_disk_size_gb", os_name))


def media_path(repo_root: Path, artifact: str, cache_dir: Path) -> Path:
    """The cached file a real build would use for an artifact, as common.sh resolves it.

    cache_dir is passed through as ISO_CACHE_DIR, so `check-iso-cache --cache-dir`
    reports on the same directory a build given that setting would read.
    """
    snippet = (
        'printf %s "$VIRTIO_WIN_ISO"' if artifact == "virtio" else 'os_win_iso "$2"'
    )
    result = subprocess.run(
        ["bash", "-c", f'source "$1"; {snippet}', "_", str(_common_sh(repo_root)), artifact],
        capture_output=True,
        text=True,
        env={**os.environ, "ISO_CACHE_DIR": str(cache_dir)},
    )
    if result.returncode != 0:
        raise UnknownOSError(result.stderr.strip() or f"no media path for '{artifact}'")
    return Path(result.stdout.strip())
