"""`verify`'s VirtIO/SPICE checks, parsed from canned PowerShell output."""
import subprocess

from windows_pipeline.commands import verify


def checks(monkeypatch, stdout):
    monkeypatch.setattr(verify, "run_ps", lambda session, script: subprocess.CompletedProcess([], 1, stdout.encode(), b""))
    return {c.name: c for c in verify._check_virtio(None)}


def test_healthy(monkeypatch):
    c = checks(monkeypatch, "Online|Up|OK|OK|True\r\n")
    assert all(r.passed for r in c.values())
    assert set(c) == {"disk_online", "nic_up", "qxl_ok", "virtio_serial_ok", "spice_agent_running"}


def test_missing_serial_driver_fails_even_if_service_looks_running(monkeypatch):
    # The fault seen on every build before the fix: device in error, no agent process.
    c = checks(monkeypatch, "Online|Up|OK|Error|False")
    assert not c["virtio_serial_ok"].passed and not c["spice_agent_running"].passed
    assert c["virtio_serial_ok"].detail == "virtio-serial device -> Error"


def test_one_working_serial_device_is_enough(monkeypatch):
    assert checks(monkeypatch, "Online|Up|OK|Error,OK|True")["virtio_serial_ok"].passed


def test_no_serial_device(monkeypatch):
    assert checks(monkeypatch, "Online|Up|OK||False")["virtio_serial_ok"].detail == "virtio-serial device -> none"
