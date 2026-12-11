"""The image-apply scripts must never reuse files extracted from a different ISO, or a partial
extraction. Runs the real scripts in a throwaway copy of the repo layout, with stand-ins for
7z, xorriso, isoinfo and sudo. No VM, block device or real ISO is involved."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent

STUBS = {
    # An "ISO" here is a text file; everything extracted from it contains the ISO's own text.
    "7z": r"""
for a in "$@"; do case "$a" in -o*) out="${a#-o}";; *.iso) iso="$a";; esac; done
echo "$1" >> "$CALLS"; mkdir -p "$out"
[[ -n "${STOP_7Z:-}" ]] && { echo partial > "$out/install.wim"; exit 2; }
if [[ "$1" == x ]]; then
  mkdir -p "$out/efi/microsoft/boot" "$out/boot" "$out/sources"
  cp "$iso" "$out/sources/install.wim"; echo x > "$out/boot/etfsboot.com"
  for f in efisys efisys_noprompt; do echo $f > "$out/efi/microsoft/boot/$f.bin"; done
  for f in cdboot cdboot_noprompt; do echo $f > "$out/efi/microsoft/boot/$f.efi"; done
else
  for a in "$@"; do case "$a" in */*.iso|-*) ;; */*) [[ "$a" == *"${OMIT:-none}" ]] || cp "$iso" "$out/$(basename "$a")";; esac; done
fi; exit 0""",
    "xorriso": r"""
[[ -n "${STOP_XORRISO:-}" ]] && exit 1
src="${@: -1}"; while [[ "$1" != -o ]]; do shift; done; cat "$src/sources/install.wim" > "$2" """,
    "isoinfo": '[[ "$1" == -d ]] && echo "Volume id: WINSETUP" || echo efisys_noprompt',
    "sudo": '[[ "$1" == wimlib-imagex ]] && echo "APPLIED: $(cat "$3")"; exit 0',
}


@pytest.fixture
def sandbox(tmp_path):
    repo = tmp_path / "repo"
    (repo / "image-apply" / "lib").mkdir(parents=True)
    for name in ("apply-image.sh", "build-iso-noprompt.sh", "make-bootable.sh", "lib/common.sh"):
        shutil.copy(REPO / "image-apply" / name, repo / "image-apply" / name)
    (tmp_path / "bin").mkdir()
    for name, body in STUBS.items():
        stub = tmp_path / "bin" / name
        stub.write_text("#!/usr/bin/env bash\n" + body + "\n")
        stub.chmod(0o755)
    (tmp_path / "target.qcow2").touch()
    (tmp_path / "cache" / "pinned").mkdir(parents=True)
    return Sandbox(tmp_path, repo)


class Sandbox:
    def __init__(self, tmp, repo):
        self.tmp, self.repo, self.calls = tmp, repo, tmp / "calls"
        self.output = repo / "image-apply" / "output"

    def media(self, text):
        listing = self.bash('for o in server2022 windows11; do os_win_iso $o; done; echo "$VIRTIO_WIN_ISO"').stdout
        for path in listing.split("\n")[:3]:
            Path(path).write_text(text + "\n")

    def run(self, argv, **env):
        self.calls.write_text("")
        full = {**os.environ, "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
                "ISO_CACHE_DIR": str(self.tmp / "cache"), "CALLS": str(self.calls), **env}
        full.pop("VIRTIO_WIN_ISO", None)
        return subprocess.run(argv, env=full, capture_output=True, text=True)

    def bash(self, code, **env):
        return self.run(["bash", "-c", f'source "{self.repo}/image-apply/lib/common.sh"\n{code}'], **env)

    def extractions(self):
        return len(self.calls.read_text().split())

    def apply(self, **env):
        return self.run(["bash", str(self.repo / "image-apply/apply-image.sh"), "server2022",
                         str(self.tmp / "target.qcow2")], **env)

    def noprompt(self, **env):
        return self.run(["bash", str(self.repo / "image-apply/build-iso-noprompt.sh")], **env)

    def drivers(self, **env):
        """make-bootable.sh's own driver block; the rest of that script needs a VM."""
        text = (self.repo / "image-apply/make-bootable.sh").read_text()
        block = re.search(r'^DRIVER_CACHE_DIR=.*?^extract_cached [^\n]*\n', text, re.S | re.M).group(0)
        return self.bash(f"DRIVER_SUBFOLDER=2k22\n{block}", **env)

    @property
    def win11_iso(self):
        return (self.output / "iso-noprompt/win11-noprompt.iso").read_text().strip()


def test_windows_image_follows_the_iso(sandbox):
    sandbox.media("old")
    assert "APPLIED: old" in sandbox.apply().stdout and sandbox.extractions() == 1
    assert "APPLIED: old" in sandbox.apply().stdout and sandbox.extractions() == 0
    sandbox.media("new")
    assert "APPLIED: new" in sandbox.apply().stdout and sandbox.extractions() == 1


def test_interrupted_extraction_is_not_reused(sandbox):
    sandbox.media("iso")
    failed = sandbox.apply(STOP_7Z="1")
    assert failed.returncode != 0 and "APPLIED" not in failed.stdout
    assert "APPLIED: iso" in sandbox.apply().stdout


def test_failed_refresh_keeps_the_previous_files_but_does_not_use_them(sandbox):
    sandbox.media("old")
    sandbox.apply()
    sandbox.media("new")
    failed = sandbox.apply(STOP_7Z="1")
    assert failed.returncode != 0 and "APPLIED" not in failed.stdout
    assert (sandbox.output / "wim-cache/server2022/install.wim").read_text() == "old\n"


def test_files_from_before_this_check_are_extracted_again(sandbox):
    sandbox.media("current")
    old = sandbox.output / "wim-cache/server2022"
    old.mkdir(parents=True)
    (old / "install.wim").write_text("unknown origin")
    assert "APPLIED: current" in sandbox.apply().stdout


def test_drivers_follow_the_iso(sandbox):
    cached = sandbox.output / "virtio-drivers/2k22"
    for release in ("old", "new"):
        sandbox.media(release)
        assert sandbox.drivers().returncode == 0
        files = [p for p in cached.rglob("*") if p.is_file() and p.name != ".source-sha256"]
        assert len(files) == 8 and {p.read_text().strip() for p in files} == {release}
    sandbox.drivers()
    assert sandbox.extractions() == 0


def test_driver_missing_from_the_iso_stops_the_build(sandbox):
    sandbox.media("iso")
    result = sandbox.drivers(OMIT="netkvmp.exe")
    assert result.returncode != 0 and "netkvmp.exe" in result.stderr
    assert not (sandbox.output / "virtio-drivers/2k22").exists()


def test_patched_windows11_iso_follows_its_source(sandbox):
    sandbox.media("old")
    assert sandbox.noprompt().returncode == 0 and sandbox.win11_iso == "old"
    assert "Reusing verified" in sandbox.noprompt().stdout + sandbox.noprompt().stderr
    sandbox.media("new")
    assert sandbox.noprompt(STOP_XORRISO="1").returncode != 0
    assert sandbox.noprompt().returncode == 0 and sandbox.win11_iso == "new"


def test_windows11_build_refreshes_the_patched_iso():
    """create windows11 used to check only that some patched ISO existed."""
    text = (REPO / "image-apply/windows11-setup-install.sh").read_text()
    assert '"${SCRIPT_DIR}/build-iso-noprompt.sh" "$NOPROMPT_ISO"' in text
