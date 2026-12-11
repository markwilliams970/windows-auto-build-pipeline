"""`windows-pipeline check-iso-cache` - is the shared install media still current?

Read-only: reports, never downloads, replaces or renames anything, and is never
called by `create`, so builds keep working offline. See
project_documentation/ISO_CACHE_FRESHNESS_PLAN.md for the design.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Optional

from windows_pipeline.common_sh import UnknownOSError, media_path
from windows_pipeline.iso_cache import evaluate as E
from windows_pipeline.iso_cache import local as L
from windows_pipeline.iso_cache import sources as S
from windows_pipeline.iso_cache.http import HttpClient, SourceUnavailable, UnexpectedResponse
from windows_pipeline.util import now_iso

SCHEMA_VERSION = 1

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_UPDATE = 3
EXIT_UNDETERMINED = 4
EXIT_LOCAL_PROBLEM = 5

GOOD_INTEGRITY = {L.VERIFIED, L.RECORDED}


def resolve_cache_dir(repo_root: Path, override: Optional[str]) -> Path:
    """--cache-dir, then ISO_CACHE_DIR, then ../iso_cache beside the checkout.

    Only an explicitly given relative path depends on the working directory."""
    value = override or os.environ.get("ISO_CACHE_DIR")
    return Path(value).expanduser().resolve() if value else (repo_root / ".." / "iso_cache").resolve()


def _merge_hard_links(paths: list, preferred: Optional[str]) -> list:
    """[(path, other names)], one per file on disk. pinned/ holds hard links to some
    top-level media, and reporting or hashing the same data twice would be misleading.
    The name the build scripts use is the one kept."""
    groups = {}
    for path in paths:
        st = path.stat()
        groups.setdefault((st.st_dev, st.st_ino), []).append(path)
    merged = []
    for names in groups.values():
        names.sort(key=lambda p: str(p) != preferred)
        merged.append((names[0], names[1:]))
    return merged


def _pipeline_reference(repo_root: Path, artifact: S.Artifact, cache_dir: Path) -> dict:
    if artifact.id == "spice":
        path = cache_dir / "spice-guest-tools-latest.exe"  # image-apply/inject-virtio-spice.sh
    else:
        try:
            path = media_path(repo_root, artifact.id, cache_dir)
        except UnknownOSError as exc:
            return {"status": "MISSING", "path": None, "detail": str(exc)}
    if not path.is_file():
        status = "MISSING"
    else:
        status = "OK" if os.access(path, os.R_OK) else "NOT_READABLE"
    return {"status": status, "path": os.path.normpath(path)}


def _judge(artifact, local, upstream, client) -> E.Verdict:
    """Evaluate, then gather costlier evidence only if the cheap kind did not settle it."""
    version = S.local_version(artifact, local)
    problem = S.identity_problem(artifact, local) if local.integrity not in (
        L.MISSING, L.UNREADABLE) else None
    limits = []
    if upstream.state == E.REACHABLE and artifact.id == "spice" and local.computed_sha256:
        # Small enough to fetch whole. Held in memory only: never written, never run.
        try:
            body = client.get(upstream.resolved_url, artifact.hosts, S.SMALL_FILE_BYTES).body
            upstream.vendor_sha256 = hashlib.sha256(body).hexdigest()
            upstream.vendor_sha256_source = f"hash of the file at {upstream.resolved_url}"
        except (SourceUnavailable, UnexpectedResponse) as exc:
            limits.append(f"full comparison failed: {exc}")

    verdict = E.evaluate(local, version, upstream, identity_problem=problem)
    worth_sampling = (
        client is not None
        and upstream.state == E.REACHABLE
        and verdict.freshness in (E.UNKNOWN, E.UPSTREAM_CHANGED_UNCONFIRMED)
        and not problem
        and local.integrity not in (L.MISSING, L.UNREADABLE)
        and local.size
        and local.size == upstream.size
    )
    if worth_sampling:
        try:
            same = S.compare_samples(client, upstream, local, artifact.hosts)
            verdict = E.evaluate(
                local, version, upstream, identity_problem=problem, samples_match=same
            )
        except (SourceUnavailable, UnexpectedResponse, OSError) as exc:
            limits.append(f"byte-range comparison failed: {exc}")
    verdict.limitations.extend(limits)

    recorded_link = S.link_id(local.meta.get("source_url", ""))
    current_link = S.link_id(upstream.source_url or "")
    if recorded_link and current_link and recorded_link != current_link:
        verdict.evidence.append(
            f"the download page now uses link {current_link}; the one recorded at download, "
            f"{recorded_link}, is no longer current"
        )
    return verdict


def _next_action(entry: dict) -> str:
    """Local faults first, since they can break a build today; then currency."""
    steps = []
    reference = entry["pipeline_ref"]
    if reference["status"] == "MISSING":
        steps.append(f"Builds expect {reference['path']}: restore it, or update the pinned path.")
    elif reference["status"] == "NOT_READABLE":
        steps.append(f"Make {reference['path']} readable by the user who runs builds.")
    steps.append(
        {
            L.MISSING: "Acquire the media; see ISO_CACHE_INVENTORY.md.",
            L.MISMATCH: "Do not build from this file. Find out why it changed, or download it again.",
            L.INVALID_FORMAT: "Do not build from this file. It is damaged or incomplete.",
            L.CHANGED_DURING_CHECK: "Something is writing to the cache. Check again when it finishes.",
            L.UNREADABLE: "Fix the cached file's permissions.",
            L.NO_SIDECAR: "Recreate the .sha256 sidecar once the file's origin is confirmed.",
            L.BAD_SIDECAR: "Recreate the .sha256 sidecar once the file's origin is confirmed.",
        }.get(entry["integrity"], "")
    )
    if entry["integrity"] != L.MISSING:
        steps.append(
            {
                E.UPDATE_AVAILABLE: "Test the new media in a separate build before replacing this file.",
                E.UPSTREAM_CHANGED_UNCONFIRMED: "Compare the cached and offered media by hand.",
                E.MANUAL_CHECK_REQUIRED: f"Check {entry['landing_url']} in a browser.",
                E.UNKNOWN: "Run again later; if it persists, check the source by hand.",
            }.get(entry["freshness"], "")
        )
    return " ".join(s for s in steps if s) or "None."


def _entry(artifact, local, upstream, verdict, reference, checked_at) -> dict:
    path = local.path
    version = S.local_version(artifact, local)
    entry = {
        "artifact": artifact.id,
        "title": artifact.title,
        "kind": "MANAGED",
        "file": str(path) if path else None,
        "used_by_pipeline": bool(path) and str(path) == reference["path"],
        "freshness": verdict.freshness,
        "evidence_strength": verdict.strength,
        "evidence": verdict.evidence,
        "limitations": verdict.limitations,
        "integrity": local.integrity,
        "upstream_state": upstream.state,
        "pipeline_ref": reference,
        "local": {
            "size": local.size,
            "version": E.version_text(version) if version else None,
            "editions": local.editions,
            "arch": local.arch,
            "language": local.language,
            "recorded_sha256": local.recorded_sha256,
            "computed_sha256": local.computed_sha256,
            "recorded_etag": local.meta.get("etag"),
            "recorded_source_url": local.meta.get("source_url"),
            "notes": local.notes,
        },
        "upstream": {
            "detail": upstream.detail,
            "filename": upstream.filename,
            "version": E.version_text(upstream.version) if upstream.version else None,
            "release": upstream.release,
            "size": upstream.size,
            "etag": upstream.etag,
            "last_modified": upstream.last_modified,
            "source_url": upstream.source_url,
            "resolved_url": upstream.resolved_url,
            "redirects": upstream.redirects,
            "vendor_sha256": upstream.vendor_sha256,
            "vendor_sha256_source": upstream.vendor_sha256_source,
        },
        "landing_url": artifact.landing_url,
        "checked_at": checked_at,
    }
    entry["next_action"] = _next_action(entry)
    return entry


def _other_entry(path: Path, local: L.LocalFile, stock_hashes: set, checked_at: str) -> dict:
    """Files that have no upstream of their own: derived media, or anything unrecognised."""
    derived = L.is_derived(path, local.meta)
    evidence = []
    if derived:
        source = local.meta.get("source_iso_sha256", "").lower()
        if not source:
            evidence.append("built locally; its source ISO was not recorded")
        elif source in stock_hashes:
            evidence.append("built locally from a stock ISO that is still in the cache")
        else:
            evidence.append("built locally from a stock ISO that is no longer in the cache")
    else:
        evidence.append("not recognised as media this project uses")
    return {
        "artifact": None,
        "kind": "DERIVED" if derived else "UNMANAGED",
        "file": str(path),
        "integrity": local.integrity,
        "evidence": evidence,
        "local": {
            "size": local.size,
            "recorded_sha256": local.recorded_sha256,
            "computed_sha256": local.computed_sha256,
            "notes": local.notes,
        },
        "checked_at": checked_at,
    }


def build_report(repo_root, cache_dir, *, only=(), verify_hashes=False, client=None,
                 progress=lambda message: None) -> dict:
    """client=None means offline."""
    if not cache_dir.is_dir():
        raise FileNotFoundError(f"cache directory not found: {cache_dir}")
    started = now_iso()
    wanted = [S.ARTIFACTS[a] for a in (only or S.ARTIFACTS)]
    by_artifact = {a.id: [] for a in S.ARTIFACTS.values()}
    others = []
    for path in L.discover(cache_dir):
        owner = None
        if not L.is_derived(path, L.read_meta(path)):
            owner = next((a for a in S.ARTIFACTS.values() if a.matches(path.name)), None)
        by_artifact[owner.id].append(path) if owner else others.append(path)

    entries = []
    for artifact in wanted:
        reference = _pipeline_reference(repo_root, artifact, cache_dir)
        if client is None:
            upstream = E.Upstream(E.NOT_CHECKED)
        else:
            progress(f"checking {artifact.title}")
            upstream = S.resolve(artifact, client)
        found = _merge_hard_links(by_artifact[artifact.id], reference["path"])
        for path, other_names in found or [(None, [])]:
            if path is None:
                local = L.LocalFile(path=None, integrity=L.MISSING)
            else:
                if verify_hashes:
                    progress(f"hashing {path.name}")
                local = L.inspect(path, verify_hash=verify_hashes, read_wim=artifact.is_windows)
                local.notes += [f"same file as {p.relative_to(cache_dir)}" for p in other_names]
            verdict = _judge(artifact, local, upstream, client)
            entries.append(_entry(artifact, local, upstream, verdict, reference, now_iso()))

    other_entries = []
    if not only:
        stock = {h for p in sum(by_artifact.values(), [])
                 if (h := L.read_recorded_sha256(p)[0])}
        for path in others:
            if verify_hashes:
                progress(f"hashing {path.name}")
            local = L.inspect(path, verify_hash=verify_hashes)
            other_entries.append(_other_entry(path, local, stock, now_iso()))

    report = {
        "schema_version": SCHEMA_VERSION,
        "cache_dir": str(cache_dir),
        "started_at": started,
        "offline": client is None,
        "hashes_verified": verify_hashes,
        "network_bytes_received": client.bytes_received if client else 0,
        "artifacts": entries,
        "other_files": other_entries,
    }
    report["exit_code"] = exit_code(report)
    return report


def exit_code(report: dict) -> int:
    managed = report["artifacts"]
    derived = [e for e in report["other_files"] if e["kind"] == "DERIVED"]
    if any(e["integrity"] not in GOOD_INTEGRITY for e in managed + derived) or any(
        e["pipeline_ref"]["status"] != "OK" for e in managed
    ):
        return EXIT_LOCAL_PROBLEM
    found = {e["freshness"] for e in managed}
    if found & {E.UPDATE_AVAILABLE, E.UPSTREAM_CHANGED_UNCONFIRMED}:
        return EXIT_UPDATE
    if found & {E.UNKNOWN, E.MANUAL_CHECK_REQUIRED}:
        return EXIT_UNDETERMINED
    return EXIT_OK


def _print_table(report: dict, verbose: bool) -> None:
    print("ISO cache freshness report")
    print(f"Cache: {report['cache_dir']}")
    print(f"Checked: {report['started_at']}")
    if report["offline"]:
        print("Offline: upstream sources were not checked.")
    if not report["hashes_verified"]:
        print("Files were not hashed. Use --verify-hashes to check their contents.")
    print()

    columns = ["ARTIFACT", "CACHED", "UPSTREAM", "FRESHNESS", "INTEGRITY", "PIPELINE FILE"]
    rows = []
    for e in report["artifacts"]:
        offered = e["upstream"]["version"] or "-"
        if e["upstream"]["release"]:
            offered += f" ({e['upstream']['release']})"
        rows.append([e["artifact"], e["local"]["version"] or "-", offered, e["freshness"],
                     e["integrity"], e["pipeline_ref"]["status"]])
    widths = [max(len(c), *(len(r[i]) for r in rows)) for i, c in enumerate(columns)]
    for row in [columns, ["-" * w for w in widths], *rows]:
        print("  ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip())

    for e in report["artifacts"]:
        if not verbose and e["next_action"] == "None.":
            continue
        print(f"\n{e['artifact']}: {Path(e['file']).name if e['file'] else 'no cached file'}")
        for line in e["evidence"] + e["local"]["notes"]:
            print(f"  - {line}")
        if e["pipeline_ref"]["status"] != "OK":
            print(f"  - builds use {e['pipeline_ref']['path']}: {e['pipeline_ref']['status']}")
        if verbose:
            for line in e["limitations"]:
                print(f"  - limitation: {line}")
            up = e["upstream"]
            for label, value in (
                ("source", up["source_url"]), ("resolved", up["resolved_url"]),
                ("size", up["size"]), ("ETag", up["etag"]),
                ("last modified", up["last_modified"]), ("vendor SHA-256", up["vendor_sha256"]),
                ("evidence strength", e["evidence_strength"]),
            ):
                if value is not None:
                    print(f"    {label}: {value}")
        print(f"  Next: {e['next_action']}")

    for e in report["other_files"]:
        print(f"\n{e['kind'].lower()}: {Path(e['file']).name}  [{e['integrity']}]")
        for line in e["evidence"] + e["local"]["notes"]:
            print(f"  - {line}")


def cmd_check_iso_cache(args, ctx) -> int:
    cache_dir = resolve_cache_dir(ctx.repo_root, args.cache_dir)
    try:
        report = build_report(
            ctx.repo_root,
            cache_dir,
            only=args.artifact,
            verify_hashes=args.verify_hashes,
            client=None if args.offline else HttpClient(),
            progress=lambda message: print(f"==> {message}", file=sys.stderr, flush=True),
        )
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return EXIT_LOCAL_PROBLEM
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        _print_table(report, args.verbose)
    return report["exit_code"]
