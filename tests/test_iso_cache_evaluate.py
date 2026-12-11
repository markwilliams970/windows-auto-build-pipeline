import pytest

from windows_pipeline.iso_cache import evaluate as E
from windows_pipeline.iso_cache import local as L

HASH, OTHER = "a" * 64, "b" * 64


def local(integrity=L.RECORDED, size=100, recorded=HASH, computed=None, etag="E1"):
    return L.LocalFile(
        path=None, integrity=integrity, size=size, recorded_sha256=recorded,
        computed_sha256=computed, meta={"etag": etag} if etag else {},
    )


def upstream(state=E.REACHABLE, version=(1, 5), size=100, etag="E1", vendor=None, **kw):
    return E.Upstream(state, version=version, size=size, etag=etag, vendor_sha256=vendor, **kw)


def status(loc, up, version=(1, 5), **kw):
    return E.evaluate(loc, version, up, **kw).freshness


@pytest.mark.parametrize("expected, loc, up, kw", [
    # positive results
    (E.CURRENT_VERIFIED, local(L.VERIFIED, computed=HASH), upstream(vendor=HASH.upper()), {}),
    (E.NO_CHANGE_DETECTED, local(), upstream(vendor=HASH), {}),
    (E.NO_CHANGE_DETECTED, local(), upstream(), {}),
    (E.NO_CHANGE_DETECTED, local(), upstream(version=None), {}),
    (E.NO_CHANGE_DETECTED, local(etag=None), upstream(), {"samples_match": True}),
    (E.NO_CHANGE_DETECTED, local(), upstream(etag="E2"), {"samples_match": True}),
    # newer, refreshed, or different
    (E.UPDATE_AVAILABLE, local(), upstream(version=(1, 6), etag="E2", size=200), {}),
    (E.UPDATE_AVAILABLE, local(), upstream(version=(2, 0), etag="E2", vendor=OTHER), {}),
    (E.UPSTREAM_CHANGED_UNCONFIRMED, local(), upstream(etag="E2"), {}),
    (E.UPSTREAM_CHANGED_UNCONFIRMED, local(), upstream(version=None, etag="E2", size=200), {}),
    (E.UPSTREAM_CHANGED_UNCONFIRMED, local(), upstream(etag="E2"), {"samples_match": False}),
    (E.UPSTREAM_CHANGED_UNCONFIRMED, local(), upstream(vendor=OTHER), {}),
    # contradictory
    (E.UPSTREAM_CHANGED_UNCONFIRMED, local(), upstream(version=(1, 4)), {}),
    (E.UPSTREAM_CHANGED_UNCONFIRMED, local(), upstream(size=101), {}),
    # not enough to say
    (E.UNKNOWN, local(etag=None), upstream(), {}),
    (E.UNKNOWN, local(), upstream(etag=None), {}),
    (E.UNKNOWN, local(etag="W/E1"), upstream(etag="W/E1"), {}),
    (E.UNKNOWN, local(), upstream(size=None), {}),
    (E.UNKNOWN, local(), upstream(), {"identity_problem": "wrong edition"}),
    (E.UNKNOWN, local(L.MISSING), upstream(), {}),
    # not asked, or no answer: identical local evidence must not rescue these
    (E.NOT_CHECKED, local(), upstream(E.NOT_CHECKED), {}),
    (E.MANUAL_CHECK_REQUIRED, local(), upstream(E.MANUAL_ONLY, vendor=HASH), {}),
    (E.UNKNOWN, local(), upstream(E.UNAVAILABLE, vendor=HASH), {"samples_match": True}),
    (E.UNKNOWN, local(), upstream(E.UNEXPECTED_RESPONSE, vendor=HASH), {"samples_match": True}),
])
def test_rules(expected, loc, up, kw):
    assert status(loc, up, **kw) == expected


@pytest.mark.parametrize("integrity", sorted(E.UNTRUSTED_INTEGRITY))
def test_damaged_file_cannot_borrow_its_sidecars(integrity):
    """The sidecar's ETag and hash describe the original file, not a damaged one."""
    loc = local(integrity, computed=OTHER)
    assert status(loc, upstream()) == E.UNKNOWN
    assert status(loc, upstream(vendor=HASH)) == E.UPSTREAM_CHANGED_UNCONFIRMED


def test_unhashed_file_is_never_current_verified():
    verdict = E.evaluate(local(), (1, 5), upstream(vendor=HASH))
    assert verdict.freshness == E.NO_CHANGE_DETECTED
    assert any("not hashed in this run" in text for text in verdict.limitations)
