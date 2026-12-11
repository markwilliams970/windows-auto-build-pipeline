"""`destroy` against throwaway files, with libvirt replaced by a stand-in."""
from types import SimpleNamespace

import pytest

from windows_pipeline.commands import destroy
from windows_pipeline.state import HostRecord, StateStore

HOST = "win2022prod-x"


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A server build as `create` leaves it: the final disk is inside Packer's output directory."""
    output = tmp_path / "packer" / "output" / HOST
    output.mkdir(parents=True)
    disk = output / f"{HOST}.qcow2"
    disk.touch()
    builds = tmp_path / "image-apply" / "output" / "builds"
    builds.mkdir(parents=True)
    (builds / f"{HOST}.qcow2").touch()
    other = tmp_path / "packer" / "output" / "other-vm"
    other.mkdir()
    (other / "other-vm.qcow2").touch()

    store = StateStore(tmp_path / "state")
    for host, path in ((HOST, disk), ("other-vm", other / "other-vm.qcow2")):
        store.save(HostRecord(id=host, os="server2022", guest_computer_name="X",
                              created_at="2026-01-01", state="built", qcow2_path=str(path)))

    domains = {HOST}

    def virsh(*args, **_):
        if args[0] == "undefine":
            domains.discard(HOST)
        return SimpleNamespace(stdout="", returncode=0)

    monkeypatch.setattr(destroy, "ensure_libvirt_reachable", lambda: None)
    monkeypatch.setattr(destroy, "domain_exists", lambda host: host in domains)
    monkeypatch.setattr(destroy, "domain_state", lambda host: "shut off")
    monkeypatch.setattr(destroy, "virsh", virsh)

    def run(purge=True, force=True):
        args = SimpleNamespace(host_id=HOST, purge_disk=purge, force=force, timeout=1)
        return destroy.cmd_destroy(args, SimpleNamespace(repo_root=tmp_path, store=store))

    return SimpleNamespace(run=run, store=store, output=output, disk=disk, builds=builds,
                           other=other, domains=domains)


def assert_other_vm_untouched(lab):
    assert lab.store.exists("other-vm") and (lab.other / "other-vm.qcow2").exists()


def test_purge_removes_files_and_record(lab):
    assert lab.run() == 0
    assert not lab.output.exists() and not list(lab.builds.iterdir())
    assert not lab.store.exists(HOST) and not lab.domains
    assert_other_vm_untouched(lab)


def test_leftover_record_can_be_cleared(lab):
    lab.run()
    lab.store.save(HostRecord(id=HOST, os="server2022", guest_computer_name="X", created_at="2026-01-01",
                              state="running", qcow2_path=str(lab.disk)))
    assert lab.run() == 0 and not lab.store.exists(HOST)
    assert_other_vm_untouched(lab)


def test_record_is_kept_while_an_unregistered_disk_remains(lab, capsys):
    lab.domains.clear()
    assert lab.run(purge=False) == 1
    assert lab.store.exists(HOST) and lab.disk.exists()
    assert "--purge-disk" in capsys.readouterr().err
    assert lab.run(purge=True) == 0 and not lab.disk.exists()


def test_disk_is_kept_by_default(lab):
    assert lab.run(purge=False) == 0
    assert lab.disk.exists() and not lab.domains


def test_declining_the_prompt_changes_nothing(lab, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "n")
    assert lab.run(force=False) == 1
    assert lab.disk.exists() and lab.store.exists(HOST) and lab.domains == {HOST}
