import os
from pathlib import Path

import pytest

from tests.conftest import boot_wim, make_iso, make_wim, put
from windows_pipeline.commands.check_iso_cache import resolve_cache_dir
from windows_pipeline.iso_cache import local as L

REPO = Path(__file__).resolve().parents[1]
NAME = "2022-SERVER_EVAL_x64FRE_en-us.iso"


def test_default_cache_dir_ignores_working_directory(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert resolve_cache_dir(REPO, None) == REPO.parent / "iso_cache"


def test_cache_dir_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("ISO_CACHE_DIR", str(tmp_path / "env"))
    assert resolve_cache_dir(REPO, None) == tmp_path / "env"
    assert resolve_cache_dir(REPO, str(tmp_path / "flag")) == tmp_path / "flag"


def test_identity_comes_from_the_install_wim_not_boot_wim(tmp_path):
    path = put(tmp_path, NAME, make_iso(boot_wim(), make_wim(20348, 587)))
    found = L.inspect(path, read_wim=True)
    assert (found.version, found.arch, found.language) == ((20348, 587), "x64", "en-US")
    assert found.editions == ["ServerStandardEval"]
    assert found.integrity == L.RECORDED and found.computed_sha256 is None


def test_hash_match_and_mismatch(tmp_path):
    iso = make_iso(make_wim())
    assert L.inspect(put(tmp_path, "a.iso", iso), verify_hash=True).integrity == L.VERIFIED
    bad = put(tmp_path, "b.iso", iso, sha="0" * 64)
    assert L.inspect(bad, verify_hash=True).integrity == L.MISMATCH
    assert L.inspect(bad).integrity == L.RECORDED  # not hashed, and reported as such


@pytest.mark.parametrize("text", ["", "nonsense", "abc  x.iso", "0" * 64 + "  other.iso"])
def test_malformed_sidecar(tmp_path, text):
    path = put(tmp_path, "x.iso", make_iso())
    (tmp_path / "x.iso.sha256").write_text(text)
    assert L.inspect(path, verify_hash=True).integrity == L.BAD_SIDECAR


def test_missing_sidecar(tmp_path):
    path = put(tmp_path, "x.iso", make_iso())
    (tmp_path / "x.iso.sha256").unlink()
    assert L.inspect(path, verify_hash=True).integrity == L.NO_SIDECAR


def test_empty_corrupt_and_truncated_isos(tmp_path):
    iso = make_iso(make_wim())
    for name, content in {"e.iso": b"", "c.iso": b"x" * 50000, "t.iso": iso[:-4096]}.items():
        found = L.inspect(put(tmp_path, name, content), verify_hash=True, read_wim=True)
        assert found.integrity == L.INVALID_FORMAT, name


def test_malformed_wim_is_not_an_identity(tmp_path):
    wim = bytearray(make_wim())
    wim[72:80] = b"\xff" * 8  # absurd XML size
    found = L.inspect(put(tmp_path, NAME, make_iso(bytes(wim))), read_wim=True)
    assert found.version is None and "no Windows install image" in found.notes[0]


def test_malformed_meta_is_ignored(tmp_path):
    path = put(tmp_path, "x.iso", make_iso(), meta="free text\n  more = text\netag=0xAB\n\x00=1\n")
    assert L.read_meta(path) == {"etag": "0xAB"}


def test_file_replaced_while_hashing(tmp_path, monkeypatch):
    path = put(tmp_path, "x.iso", make_iso())

    def hash_then_touch(p):
        os.utime(p, (1, 1))
        return "0" * 64

    monkeypatch.setattr(L, "sha256_file", hash_then_touch)
    found = L.inspect(path, verify_hash=True)
    assert found.integrity == L.CHANGED_DURING_CHECK and found.computed_sha256 is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_unreadable_file(tmp_path):
    path = put(tmp_path, "x.iso", make_iso())
    path.chmod(0)
    assert L.inspect(path, verify_hash=True).integrity == L.UNREADABLE


def test_discovery_skips_sidecars_and_partial_downloads(tmp_path):
    put(tmp_path, "x.iso", make_iso())
    (tmp_path / "x.iso.Ab12.part").write_bytes(b"partial")
    (tmp_path / "derived").mkdir()
    put(tmp_path / "derived", "y.iso", make_iso())
    assert [p.name for p in L.discover(tmp_path)] == ["y.iso", "x.iso"]
