"""Turn evidence into a status. Pure functions: no files, no network.

The rules are section 5 of project_documentation/ISO_CACHE_FRESHNESS_PLAN.md.
The two that matter most: missing evidence is never a positive result, and an
ETag only counts for the artifact the vendor advertises *now*.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from windows_pipeline.iso_cache import local as L

# upstream states
REACHABLE = "REACHABLE"
UNAVAILABLE = "UNAVAILABLE"
UNEXPECTED_RESPONSE = "UNEXPECTED_RESPONSE"
MANUAL_ONLY = "MANUAL_ONLY"
NOT_CHECKED = "NOT_CHECKED"

# freshness
CURRENT_VERIFIED = "CURRENT_VERIFIED"
NO_CHANGE_DETECTED = "NO_CHANGE_DETECTED"
UPDATE_AVAILABLE = "UPDATE_AVAILABLE"
UPSTREAM_CHANGED_UNCONFIRMED = "UPSTREAM_CHANGED_UNCONFIRMED"
MANUAL_CHECK_REQUIRED = "MANUAL_CHECK_REQUIRED"
UNKNOWN = "UNKNOWN"

# evidence strength, strongest first
VENDOR_HASH = "vendor-hash"
VENDOR_COPY_SAMPLED = "vendor-copy-sampled"
RECORDED_VALIDATOR = "recorded-validator"

# With any of these, the bytes on disk are not known to be what the sidecars describe.
UNTRUSTED_INTEGRITY = {L.MISMATCH, L.INVALID_FORMAT, L.CHANGED_DURING_CHECK, L.BAD_SIDECAR}


@dataclass
class Upstream:
    """What the vendor currently offers for one artifact."""

    state: str
    detail: str = ""
    landing_url: Optional[str] = None
    source_url: Optional[str] = None
    resolved_url: Optional[str] = None
    filename: Optional[str] = None
    version: Optional[tuple] = None
    release: Optional[str] = None  # marketing label, e.g. "26H2"; display only
    size: Optional[int] = None
    etag: Optional[str] = None
    last_modified: Optional[str] = None
    vendor_sha256: Optional[str] = None
    vendor_sha256_source: Optional[str] = None
    redirects: list = field(default_factory=list)
    limitations: list = field(default_factory=list)


@dataclass
class Verdict:
    freshness: str
    strength: Optional[str] = None
    evidence: list = field(default_factory=list)
    limitations: list = field(default_factory=list)


def version_text(version: Optional[tuple]) -> str:
    return ".".join(map(str, version)) if version else "unknown"


def evaluate(
    local: L.LocalFile,
    local_version: Optional[tuple],
    upstream: Upstream,
    *,
    identity_problem: Optional[str] = None,
    samples_match: Optional[bool] = None,
) -> Verdict:
    """identity_problem: the local file is not the product/edition/language expected.
    samples_match: result of comparing byte ranges with the vendor's copy, or None."""
    limits = list(upstream.limitations)

    def verdict(status, evidence, strength=None):
        return Verdict(status, strength, evidence, limits)

    if upstream.state == NOT_CHECKED:
        return verdict(NOT_CHECKED, ["upstream not checked"])
    if upstream.state == MANUAL_ONLY:
        return verdict(MANUAL_CHECK_REQUIRED, [upstream.detail])
    if upstream.state != REACHABLE:
        return verdict(UNKNOWN, [upstream.detail or "upstream check failed"])
    if local.integrity == L.MISSING:
        return verdict(UNKNOWN, ["no local file to compare"])
    if identity_problem:
        return verdict(UNKNOWN, [identity_problem])

    trusted = local.integrity not in UNTRUSTED_INTEGRITY
    same_size = None
    if local.size is not None and upstream.size is not None:
        same_size = local.size == upstream.size
    vendor = (upstream.vendor_sha256 or "").lower() or None
    local_hash = local.computed_sha256 or (local.recorded_sha256 if trusted else None)

    if vendor and local.computed_sha256 == vendor:
        return verdict(
            CURRENT_VERIFIED,
            [f"SHA-256 computed in this run equals the vendor's ({upstream.vendor_sha256_source})"],
            VENDOR_HASH,
        )
    if vendor and trusted and local_hash == vendor and same_size is not False:
        limits.append("the local file was not hashed in this run; its recorded SHA-256 was used")
        return verdict(
            NO_CHANGE_DETECTED,
            [f"recorded SHA-256 equals the vendor's ({upstream.vendor_sha256_source})"],
            VENDOR_HASH,
        )

    if local_version and upstream.version and local_version != upstream.version:
        have, offered = version_text(local_version), version_text(upstream.version)
        if upstream.version > local_version:
            return verdict(UPDATE_AVAILABLE, [f"vendor now offers {offered}; cached is {have}"])
        return verdict(
            UPSTREAM_CHANGED_UNCONFIRMED,
            [f"contradictory: vendor offers {offered}, older than the cached {have}"],
        )

    differences = []
    if vendor and local_hash and local_hash != vendor:
        differences.append("SHA-256 differs from the vendor's")
    if same_size is False:
        differences.append(f"size differs: {local.size} cached, {upstream.size} upstream")
    if samples_match is False:
        differences.append("sampled byte ranges differ from the vendor's copy")
    if differences:
        return verdict(UPSTREAM_CHANGED_UNCONFIRMED, differences)

    recorded_etag = local.meta.get("etag")
    weak = bool(upstream.etag and upstream.etag.startswith("W/"))
    etag_matches = bool(upstream.etag and not weak and upstream.etag == recorded_etag)
    if etag_matches and trusted and same_size:
        return verdict(
            NO_CHANGE_DETECTED,
            ["the currently advertised file has the ETag and size recorded at download"],
            RECORDED_VALIDATOR,
        )
    if samples_match and same_size:
        limits.append("sampled ranges show identity strongly, but do not prove every byte matches")
        evidence = ["size and all sampled byte ranges equal the vendor's copy"]
        if recorded_etag and upstream.etag and not etag_matches:
            evidence.append("the ETag changed, but the sampled content did not")
        return verdict(NO_CHANGE_DETECTED, evidence, VENDOR_COPY_SAMPLED)
    if recorded_etag and upstream.etag and not weak and not etag_matches:
        return verdict(
            UPSTREAM_CHANGED_UNCONFIRMED,
            ["the ETag changed since download, and version order cannot be established"],
        )
    return verdict(UNKNOWN, ["not enough comparable evidence (a matching name or size is not proof)"])
