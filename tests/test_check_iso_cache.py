"""End to end: a fake cache, a fake internet, and the real command."""

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import make_iso, make_rpm, make_wim, put
from tests.test_iso_cache_sources import BASE, DL, EN, W11_25H2, W11_26H2, anchor, landing, offer
from windows_pipeline.cli.main import build_parser
from windows_pipeline.commands import check_iso_cache as C
from windows_pipeline.iso_cache import evaluate as E
from windows_pipeline.iso_cache import local as L
from windows_pipeline.iso_cache import sources as S

REPO = Path(__file__).resolve().parents[1]
WIN11 = "win11ent-CLIENTENTERPRISEEVAL_x64FRE_en-us.iso"
SERVER = "2022-SERVER_EVAL_x64FRE_en-us.iso"
VIRTIO_DIR = f"{BASE}/archive-virtio"


@pytest.fixture(autouse=True)
def small_files_allowed(monkeypatch):
    """Synthetic media is tiny; drop the plausibility floor for end-to-end tests."""
    for key, artifact in list(S.ARTIFACTS.items()):
        monkeypatch.setitem(S.ARTIFACTS, key, replace(artifact, min_size=1))


def run(cache, internet=None, only=(), **kwargs):
    return C.build_report(REPO, cache, only=only, client=internet.client() if internet else None, **kwargs)


def first(report):
    return report["artifacts"][0]


def win11_iso(build=26200, revision=6584, **kw):
    return make_iso(make_wim(build, revision, ("EnterpriseEval",), **kw))


def serve(internet, link, filename, content, etag):
    offer(internet, link, filename, etag=etag)
    internet.routes[(DL, f"/d/{filename}")] = {
        "body": content, "headers": {"ETag": f'"{etag}"', "Content-Type": "application/octet-stream"}}


def test_unchanged_etag_on_the_recorded_link_does_not_hide_a_new_release(tmp_path, internet):
    """The finding this command exists for. The old fwlink still works and still
    returns the recorded ETag, but the download page has moved to a new one."""
    iso = win11_iso()
    put(pinned_dir(tmp_path), WIN11, iso, meta="source_url=https://go.microsoft.com/fwlink/?linkid=111\netag=OLD\n")
    serve(internet, 111, W11_25H2, iso, "OLD")
    landing(internet, "windows-11-enterprise", anchor(222, EN))
    serve(internet, 222, W11_26H2, win11_iso(26300, 9457), "NEW")
    report = run(tmp_path, internet, ["windows11"])
    assert first(report)["freshness"] == E.UPDATE_AVAILABLE
    assert any("111" in text and "222" in text for text in first(report)["evidence"])
    assert report["exit_code"] == C.EXIT_UPDATE


def pinned_dir(cache):
    """Where common.sh expects the Server 2022 and Windows 11 ISOs."""
    folder = cache / "pinned"
    folder.mkdir(exist_ok=True)
    return folder


def server_setup(tmp_path, internet, upstream_iso=None, etag="E1", recorded="E1"):
    iso = make_iso(make_wim())
    meta = "source_url=https://go.microsoft.com/fwlink/?linkid=1\n" + (f"etag={recorded}\n" if recorded else "")
    put(pinned_dir(tmp_path), SERVER, iso, meta=meta)
    landing(internet, "windows-server-2022", anchor(1, "Download Windows Server 2022 ISO 64-bit (en-US)"))
    serve(internet, 1, "SERVER_EVAL_x64FRE_en-us.iso", upstream_iso or iso, etag)


def test_matching_etag(tmp_path, internet):
    server_setup(tmp_path, internet)
    report = run(tmp_path, internet, ["server2022"])
    assert first(report)["freshness"] == E.NO_CHANGE_DETECTED and report["exit_code"] == C.EXIT_OK
    assert not any("Range" in r[3] for r in internet.requests)  # cheap evidence was enough


@pytest.mark.parametrize("recorded", ["E0", None])
def test_sampling_settles_a_changed_or_missing_etag(tmp_path, internet, recorded):
    server_setup(tmp_path, internet, recorded=recorded)
    entry = first(run(tmp_path, internet, ["server2022"]))
    assert (entry["freshness"], entry["evidence_strength"]) == (E.NO_CHANGE_DETECTED, E.VENDOR_COPY_SAMPLED)


def test_changed_content_without_a_version(tmp_path, internet):
    server_setup(tmp_path, internet, upstream_iso=make_iso(make_wim(), filler=b"\x01"), etag="E2")
    report = run(tmp_path, internet, ["server2022"])
    assert first(report)["freshness"] == E.UPSTREAM_CHANGED_UNCONFIRMED
    assert report["exit_code"] == C.EXIT_UPDATE


def test_server_ignoring_ranges_does_not_give_a_positive_result(tmp_path, internet):
    server_setup(tmp_path, internet, recorded=None)
    internet.routes[(DL, "/d/SERVER_EVAL_x64FRE_en-us.iso")]["honour_range"] = False
    report = run(tmp_path, internet, ["server2022"])
    assert first(report)["freshness"] == E.UNKNOWN and report["exit_code"] == C.EXIT_UNDETERMINED
    assert report["network_bytes_received"] < 1000


def test_integrity_failure_is_not_hidden_by_matching_upstream(tmp_path, internet):
    server_setup(tmp_path, internet)
    (pinned_dir(tmp_path) / f"{SERVER}.sha256").write_text(f"{'0' * 64}  {SERVER}\n")
    report = run(tmp_path, internet, ["server2022"], verify_hashes=True)
    assert first(report)["integrity"] == L.MISMATCH and report["exit_code"] == C.EXIT_LOCAL_PROBLEM


@pytest.mark.parametrize("wim", [
    {"editions": ("ServerStandard",)}, {"language": "de-DE"}, {"arch": 12}, {"build": 26100}])
def test_mislabelled_local_media(tmp_path, internet, wim):
    server_setup(tmp_path, internet)
    put(pinned_dir(tmp_path), SERVER, make_iso(make_wim(**wim)), meta="etag=E1\n")
    assert first(run(tmp_path, internet, ["server2022"]))["freshness"] == E.UNKNOWN


def virtio_setup(cache, internet, version, stable, digest=None):
    name, iso = f"virtio-win-{version}.iso", make_iso(volume_id=f"virtio-win-{version}")
    put(cache, name, iso)
    folder = f"{VIRTIO_DIR}/virtio-win-{stable}-1"
    internet.redirect("fedorapeople.org", f"{BASE}/stable-virtio/virtio-win.iso",
                      f"http://fedorapeople.org{folder}/virtio-win-{stable}.iso")
    internet.routes[("fedorapeople.org", f"{folder}/virtio-win-{stable}.iso")] = {"body": iso}
    internet.routes[("fedorapeople.org", f"{folder}/virtio-win-{stable}-1.noarch.rpm")] = {
        "body": make_rpm({f"virtio-win-{stable}.iso": digest or hashlib.sha256(iso).hexdigest()})}


def test_virtio_verified_against_vendor_hash(tmp_path, internet, monkeypatch):
    virtio_setup(tmp_path, internet, "0.1.302", "0.1.302")
    monkeypatch.setenv("VIRTIO_WIN_ISO", str(tmp_path / "virtio-win-0.1.302.iso"))
    report = run(tmp_path, internet, ["virtio"], verify_hashes=True)
    assert first(report)["freshness"] == E.CURRENT_VERIFIED and report["exit_code"] == C.EXIT_OK
    assert first(report)["used_by_pipeline"]


def test_several_cached_versions_are_judged_separately(tmp_path, internet):
    virtio_setup(tmp_path, internet, "0.1.285", "0.1.302")
    virtio_setup(tmp_path, internet, "0.1.302", "0.1.302")
    found = {e["local"]["version"]: e["freshness"] for e in run(tmp_path, internet, ["virtio"])["artifacts"]}
    assert found == {"0.1.285": E.UPDATE_AVAILABLE, "0.1.302": E.NO_CHANGE_DETECTED}


def test_broken_pipeline_pin_is_reported(tmp_path):
    """The September 2026 fault: the cache holds one version, common.sh pins another."""
    put(tmp_path, "virtio-win-9.9.999.iso", make_iso(volume_id="virtio-win-9.9.999"))
    report = run(tmp_path, only=["virtio"])
    assert first(report)["pipeline_ref"]["status"] == "MISSING"
    assert report["exit_code"] == C.EXIT_LOCAL_PROBLEM and "Builds expect" in first(report)["next_action"]


def test_media_in_pinned_subdirectory_is_found_and_used(tmp_path):
    """pinned/ keeps this project's VirtIO ISO out of reach of the sibling's cleanup."""
    (tmp_path / "pinned").mkdir()
    put(tmp_path / "pinned", "virtio-win-0.1.285.iso", make_iso(volume_id="virtio-win-0.1.285"))
    put(tmp_path, "virtio-win-9.9.999.iso", make_iso(volume_id="virtio-win-9.9.999"))
    found = {e["local"]["version"]: e for e in run(tmp_path, only=["virtio"])["artifacts"]}
    assert found["0.1.285"]["used_by_pipeline"] and not found["9.9.999"]["used_by_pipeline"]
    assert found["0.1.285"]["pipeline_ref"]["status"] == "OK"


def test_hard_links_are_one_file_and_survive_the_siblings_cleanup(tmp_path):
    top = put(tmp_path, SERVER, make_iso(make_wim()))
    (tmp_path / "pinned").mkdir()
    pinned = tmp_path / "pinned" / SERVER
    pinned.hardlink_to(top)
    (tmp_path / "pinned" / f"{SERVER}.sha256").write_text((tmp_path / f"{SERVER}.sha256").read_text())

    entries = run(tmp_path, only=["server2022"], verify_hashes=True)["artifacts"]
    assert [e["file"] for e in entries] == [str(pinned)]
    assert entries[0]["used_by_pipeline"] and f"same file as {SERVER}" in entries[0]["local"]["notes"]

    for path in tmp_path.glob("2022-*"):  # what the sibling's build.sh does
        path.unlink()
    report = run(tmp_path, only=["server2022"], verify_hashes=True)
    assert first(report)["integrity"] == L.VERIFIED and report["exit_code"] == C.EXIT_OK


def test_spice_full_comparison(tmp_path, internet):
    content = b"MZ" + bytes(range(256)) * 2000
    put(tmp_path, "spice-guest-tools-latest.exe", content)
    root = "/download/windows/spice-guest-tools/"
    internet.routes[("www.spice-space.org", root)] = {"body": b""}
    internet.routes[("www.spice-space.org", root + "spice-guest-tools-latest.exe")] = {"body": content}
    assert first(run(tmp_path, internet, ["spice"]))["evidence_strength"] == E.VENDOR_COPY_SAMPLED
    assert first(run(tmp_path, internet, ["spice"], verify_hashes=True))["freshness"] == E.CURRENT_VERIFIED


def test_one_source_failing_does_not_stop_the_others(tmp_path, internet):
    server_setup(tmp_path, internet)
    found = {e["artifact"]: e for e in run(tmp_path, internet)["artifacts"]}
    assert set(found) == set(S.ARTIFACTS)
    assert found["server2022"]["freshness"] == E.NO_CHANGE_DETECTED
    assert found["server2025"]["upstream_state"] == E.UNAVAILABLE
    assert found["server2025"]["integrity"] == L.MISSING


def test_derived_and_unmanaged_files(tmp_path):
    stock = put(tmp_path, SERVER, make_iso(make_wim()))
    digest = hashlib.sha256(stock.read_bytes()).hexdigest()
    (tmp_path / "derived").mkdir()
    put(tmp_path / "derived", "a.iso", make_iso(), meta=f"source_iso_sha256={digest}\n")
    put(tmp_path / "derived", "b.iso", make_iso(), meta=f"source_iso_sha256={'0' * 64}\n")
    put(tmp_path, "ubuntu.iso", make_iso())
    found = {Path(e["file"]).name: e for e in run(tmp_path)["other_files"]}
    assert "still in the cache" in found["a.iso"]["evidence"][0]
    assert "no longer in the cache" in found["b.iso"]["evidence"][0]
    assert found["ubuntu.iso"]["kind"] == "UNMANAGED"


def snapshot(root):
    return {str(p): (p.stat().st_size, p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in [root, *root.rglob("*")]}


def test_cache_is_never_modified(tmp_path, internet):
    server_setup(tmp_path, internet)
    virtio_setup(tmp_path, internet, "0.1.285", "0.1.302")
    before = snapshot(tmp_path)
    run(tmp_path, internet, verify_hashes=True)
    assert snapshot(tmp_path) == before


def cli(argv, capsys):
    args = build_parser().parse_args(["check-iso-cache", *argv])
    code = args.func(args, SimpleNamespace(repo_root=REPO))
    return code, capsys.readouterr()


def test_offline_json_is_clean_and_needs_no_network(tmp_path, capsys, monkeypatch):
    put(pinned_dir(tmp_path), SERVER, make_iso(make_wim()))
    monkeypatch.chdir("/")
    code, out = cli(["server2022", "--offline", "--format", "json", "--cache-dir", str(tmp_path)], capsys)
    report = json.loads(out.out)
    assert code == report["exit_code"] == C.EXIT_OK and report["schema_version"] == 1
    assert first(report)["freshness"] == E.NOT_CHECKED


def test_table_says_files_were_not_hashed(tmp_path, capsys):
    put(pinned_dir(tmp_path), SERVER, make_iso(make_wim()))
    _, out = cli(["server2022", "--offline", "--verbose", "--cache-dir", str(tmp_path)], capsys)
    assert "Files were not hashed" in out.out and "20348.587" in out.out


def test_missing_cache_dir(tmp_path, capsys):
    code, out = cli(["--offline", "--cache-dir", str(tmp_path / "nope")], capsys)
    assert code == C.EXIT_LOCAL_PROBLEM and "not found" in out.err


def test_unknown_artifact_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as stop:
        build_parser().parse_args(["check-iso-cache", "server2016"])
    assert stop.value.code == 2


@pytest.mark.parametrize("command", [
    ["list"], ["create", "server2022"], ["verify", "x"], ["destroy", "x"], ["start", "x"]])
def test_existing_commands_still_parse(command):
    assert callable(build_parser().parse_args(command).func)
