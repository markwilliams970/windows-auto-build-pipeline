"""Local side of the check: inventory, sidecars, hashing and media identity.

Strictly read-only and unprivileged. Windows builds are read from the install
WIM's own XML, found by scanning for its header inside the ISO. The WIM is
stored contiguously on sector boundaries, so this takes about a second and
avoids extracting a 4-7 GB file just to read a few KB of it.
"""

from __future__ import annotations

import hashlib
import os
import re
import struct
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

SECTOR = 2048
PVD_OFFSET = 16 * SECTOR
WIM_MAGIC = b"MSWIM\0\0\0"
WIM_HEADER_SIZE = 208
MAX_WIM_XML = 16 * 1024 * 1024
SIDECAR_SUFFIXES = (".sha256", ".meta")
MEDIA_SUFFIXES = (".iso", ".exe")
WIM_ARCH = {"0": "x86", "9": "x64", "12": "arm64"}

# integrity values
VERIFIED = "VERIFIED"
RECORDED = "RECORDED"
MISMATCH = "MISMATCH"
INVALID_FORMAT = "INVALID_FORMAT"
UNREADABLE = "UNREADABLE"
NO_SIDECAR = "NO_SIDECAR"
BAD_SIDECAR = "BAD_SIDECAR"
CHANGED_DURING_CHECK = "CHANGED_DURING_CHECK"
MISSING = "MISSING"


@dataclass
class LocalFile:
    path: Optional[Path]
    integrity: str
    size: Optional[int] = None
    recorded_sha256: Optional[str] = None
    computed_sha256: Optional[str] = None  # only ever set by a hash run in this process
    meta: dict = field(default_factory=dict)
    version: Optional[tuple] = None
    editions: list = field(default_factory=list)
    arch: Optional[str] = None
    language: Optional[str] = None
    wim_offset: Optional[int] = None
    volume_id: Optional[str] = None
    notes: list = field(default_factory=list)


def discover(cache_dir: Path) -> list[Path]:
    """Media files in the cache and its immediate subdirectories (derived/ today)."""
    found = []
    for pattern in ("*", "*/*"):
        for path in cache_dir.glob(pattern):
            if path.suffix.lower() in MEDIA_SUFFIXES and path.is_file():
                found.append(path)
    return sorted(found)


def is_derived(path: Path, meta: dict) -> bool:
    return path.parent.name == "derived" or "source_iso_sha256" in meta


def read_meta(path: Path) -> dict:
    """Parse key=value sidecar lines. Anything else is ignored: these files are
    partly free-form text, and a malformed one must not stop the check."""
    try:
        text = Path(f"{path}.meta").read_text(errors="replace")
    except OSError:
        return {}
    pairs = (re.match(r"([A-Za-z0-9_]+)=(.*)$", line) for line in text.splitlines())
    return {m.group(1): m.group(2).strip() for m in pairs if m}


def read_recorded_sha256(path: Path) -> tuple[Optional[str], Optional[str]]:
    """Return (hash, problem). Exactly one of them is set."""
    try:
        text = Path(f"{path}.sha256").read_text(errors="replace")
    except FileNotFoundError:
        return None, NO_SIDECAR
    except OSError:
        return None, BAD_SIDECAR
    match = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](.+)", text.strip())
    if not match or match.group(2) != path.name:
        return None, BAD_SIDECAR
    return match.group(1).lower(), None


def _fingerprint(path: Path) -> tuple:
    st = path.stat()
    return (st.st_ino, st.st_size, st.st_mtime_ns)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(4 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def read_volume(path: Path) -> Optional[tuple[str, int]]:
    """(volume id, volume size in bytes) from the ISO 9660 descriptor, or None."""
    with open(path, "rb") as fh:
        fh.seek(PVD_OFFSET)
        pvd = fh.read(SECTOR)
    if len(pvd) < SECTOR or pvd[1:6] != b"CD001":
        return None
    blocks = struct.unpack("<I", pvd[80:84])[0]
    return pvd[40:72].decode("ascii", "replace").strip(), blocks * SECTOR


def _parse_wim_xml(raw: bytes) -> Optional[dict]:
    try:
        root = ET.fromstring(raw.decode("utf-16"))
    except (UnicodeError, ET.ParseError):
        return None
    images = []
    for image in root.findall("IMAGE"):
        win = image.find("WINDOWS")
        if win is None:
            continue
        images.append(
            {
                "index": image.get("INDEX"),
                "edition": win.findtext("EDITIONID"),
                "arch": WIM_ARCH.get(win.findtext("ARCH") or "", win.findtext("ARCH")),
                "language": win.findtext("LANGUAGES/LANGUAGE"),
                "build": win.findtext("VERSION/BUILD"),
                "revision": win.findtext("VERSION/SPBUILD"),
            }
        )
    # boot.wim holds only WindowsPE images; install media is what identifies an ISO.
    images = [i for i in images if i["edition"] and i["edition"] != "WindowsPE"]
    return {"images": images} if images else None


def _find_wim_headers(fh):
    """Yield offsets of WIM signatures on sector boundaries, reading in chunks."""
    chunk_size = 2048 * SECTOR
    base = 0
    while chunk := fh.read(chunk_size):
        position = chunk.find(WIM_MAGIC)
        while position != -1:
            if position % SECTOR == 0:
                yield base + position
                fh.seek(base + len(chunk))  # the caller may have moved the file position
            position = chunk.find(WIM_MAGIC, position + 1)
        base += len(chunk)


def read_install_wim(path: Path) -> Optional[dict]:
    """Find the install WIM inside an ISO and return its offset and image list."""
    size = path.stat().st_size
    with open(path, "rb") as fh:
        for offset in _find_wim_headers(fh):
            fh.seek(offset)
            header = fh.read(WIM_HEADER_SIZE)
            if len(header) < WIM_HEADER_SIZE:
                continue
            xml_size, xml_offset = struct.unpack_from("<QQ", header, 72)
            xml_size &= (1 << 56) - 1  # top byte holds flags
            start = offset + xml_offset
            if not 0 < xml_size <= MAX_WIM_XML or start + xml_size > size:
                continue
            fh.seek(start)
            parsed = _parse_wim_xml(fh.read(xml_size))
            if parsed:
                return {"offset": offset, **parsed}
    return None


def _identify_iso(path: Path, local: LocalFile, read_wim: bool) -> None:
    volume = read_volume(path)
    if volume is None:
        local.integrity = INVALID_FORMAT
        local.notes.append("not a readable ISO 9660 image")
        return
    local.volume_id, volume_size = volume
    if local.size < volume_size:
        local.integrity = INVALID_FORMAT
        local.notes.append(f"truncated: {local.size} bytes, but the volume is {volume_size} bytes")
        return
    if not read_wim:
        return
    wim = read_install_wim(path)
    if wim is None:
        local.notes.append("no Windows install image found inside the ISO")
        return
    images = wim["images"]
    local.wim_offset = wim["offset"]
    local.editions = sorted({i["edition"] for i in images})

    def single(key: str) -> Optional[str]:
        values = {i[key] for i in images}
        return values.pop() if len(values) == 1 else None

    local.arch, local.language = single("arch"), single("language")
    build, revision = single("build"), single("revision")
    if build and revision and build.isdigit() and revision.isdigit():
        local.version = (int(build), int(revision))


def inspect(path: Path, *, verify_hash: bool = False, read_wim: bool = False) -> LocalFile:
    """Examine one cached file without changing it."""
    recorded, sidecar_problem = read_recorded_sha256(path)
    local = LocalFile(
        path=path,
        integrity=sidecar_problem or RECORDED,
        recorded_sha256=recorded,
        meta=read_meta(path),
    )
    try:
        before = _fingerprint(path)
        local.size = before[1]
        if path.suffix.lower() == ".iso":
            _identify_iso(path, local, read_wim)
        elif local.size == 0:
            local.integrity = INVALID_FORMAT
            local.notes.append("file is empty")
        if verify_hash:
            computed = sha256_file(path)
            if _fingerprint(path) != before:
                local.integrity = CHANGED_DURING_CHECK
                return local
            local.computed_sha256 = computed
            if recorded and computed != recorded:
                local.integrity = MISMATCH
            elif recorded and local.integrity == RECORDED:
                local.integrity = VERIFIED
    except FileNotFoundError:
        local.integrity = MISSING
    except PermissionError:
        local.integrity = UNREADABLE
        local.notes.append("the current user cannot read this file")
    except (OSError, ValueError) as exc:
        local.integrity = UNREADABLE
        local.notes.append(f"read failed: {exc}")
    return local
