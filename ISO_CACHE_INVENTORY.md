# `../iso_cache/` Inventory

A point-in-time record of the shared binary-media cache this project (and its sibling,
`../windows-server-vm-automation/`) depend on — see `CLAUDE.md`'s "Relationship to
`../windows-server-vm-automation/`" section for why this cache lives one level above both repos'
git trees rather than inside either one. This file exists because the cache itself is **not**
git-tracked (it's binary install media, multi-GB each) — this is the durable, version-controlled
record of what was cached, when, and from where, in case the cache directory itself is ever lost,
moved, or needs reproducing on a fresh host.

**Snapshot date: 2026-12-11.** Regenerate rather than hand-edit when the cache changes — see
"How to regenerate" at the bottom.

## Contents

| File | Size | SHA-256 | Source | ETag / checked | Consuming script(s) |
|---|---|---|---|---|---|
| `2022-SERVER_EVAL_x64FRE_en-us.iso` (build 20348.587) | 5,044,094,976 B (~4.7 GiB) | `3e4fa6d8507b554856fc9ca6079cc402df11a8b79344871669f0251535255325` | `https://go.microsoft.com/fwlink/p/?LinkID=2195280&clcid=0x409&culture=en-us&country=US` | `0xC5A0AE6FD398BA773151588CD215E1CFF7FD1C6109783EFA84680CA07C72E2EF`, checked 2026-07-22T14:08:40Z | `image-apply/lib/common.sh` (`os_win_iso server2022`) |
| `2025-26100.32230.260111-0550.lt_release_svc_refresh_SERVER_EVAL_x64FRE_en-us.iso` | 8,152,356,864 B (~7.6 GiB) | `7b052573ba7894c9924e3e87ba732ccd354d18cb75a883efa9b900ea125bfd51` | `https://go.microsoft.com/fwlink/?linkid=2345730&clcid=0x409&culture=en-us&country=us` | `0x60A8C190FBB54AF58E40BA049FF290D098101E0EAD343CE912A1DC685219BE85`, checked 2026-07-22T17:19:11Z | `image-apply/lib/common.sh` (`os_win_iso server2025`) |
| `win11ent-CLIENTENTERPRISEEVAL_x64FRE_en-us.iso` (25H2, build 26200.6584) | 7,092,807,680 B (~6.6 GiB) | `a61adeab895ef5a4db436e0a7011c92a2ff17bb0357f58b13bbc4062e535e7b9` | `https://go.microsoft.com/fwlink/?linkid=2334167&clcid=0x809&culture=en-gb&country=gb` | `0x5D39BC26BFBF0F5A916E9A770FBFD27239D9551D22F50C172A973EB16FD2258F`, checked 2026-07-22T18:04:47Z | `image-apply/lib/common.sh` (`os_win_iso windows11`), `image-apply/build-iso-noprompt.sh` |
| `2019-17763.3650.221105-1748.rs5_release_svc_refresh_SERVER_EVAL_x64FRE_en-us.iso` | 5,652,088,832 B (~5.3 GiB) | `6dae072e7f78f4ccab74a45341de0d6e2d45c39be25f1f5920a2ab4f51d7bcbb` | `https://go.microsoft.com/fwlink/p/?LinkID=2195167&clcid=0x409&culture=en-us&country=US` (Standard edition, ISO), listed on `https://www.microsoft.com/en-us/evalcenter/download-windows-server-2019` | Not recorded at acquisition: the file was downloaded by hand on 2026-09-02 through the *evaluate* page's registration form. Upstream ETag on 2026-12-11: `0xAC6B7EFD6E7E1947FA51E1D23676E38B1C3CBCE3D9F5F0EFDCAF044F92A359DA` | `image-apply/lib/common.sh` (`os_win_iso server2019`) |
| `pinned/virtio-win-0.1.285.iso` | 789,645,312 B (~753 MiB) | `e14cf2b94492c3e925f0070ba7fdfedeb2048c91eea9c5a5afb30232a3976331` | `https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/virtio-win-0.1.285-1/virtio-win-0.1.285.iso` | A fixed release, so no ETag. SHA-256 equals the one in the vendor's RPM header, checked 2026-12-11 | `image-apply/lib/common.sh` (`VIRTIO_WIN_ISO`), `image-apply/make-bootable.sh`, `image-apply/inject-virtio-spice.sh` |
| `virtio-win-0.1.302.iso` | 877,373,440 B (~837 MiB) | `303f7ae40dad495d6ae474fdc571df58958a4dbc5c37a522d80f9a203867949d` | `https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/virtio-win.iso` | checked 2026-09-05T17:09:49Z (resolved name: `virtio-win-0.1.302.iso`) | `../windows-server-vm-automation/build.sh`. Not used by this project |
| `spice-guest-tools-latest.exe` | 10,136,459 B (~9.7 MiB) | `b5be0754802bcd7f7fe0ccdb877f8a6224ba13a2af7d84eb087a89b3b0237da2` | `https://www.spice-space.org/download/windows/spice-guest-tools/spice-guest-tools-latest.exe` | downloaded 2026-08-23T07:02:06-06:00. Version 0.141: byte-identical to the official `spice-guest-tools-0.141.exe`, compared 2026-12-11 | `image-apply/inject-virtio-spice.sh` |

**Derived media** (built locally, not downloadable; belongs to the sibling project):

| File | Size | SHA-256 | Built from |
|---|---|---|---|
| `derived/2025-noprompt.iso` | 8,148,064,256 B (~7.6 GiB) | `b734d2482ee7bfc6f2b284188e7744236daa45f7e11700a9005f861ec77d0d36` | the stock Server 2025 ISO above (source SHA-256 matches), 2026-09-05T17:08:27Z, by the sibling's `build.sh` |

**Total cache size: 34G** (`du -sh ../iso_cache/`, 2026-12-11, of which `derived/` is 7.6G).

**Checksums re-verified 2026-12-11** by running `sha256sum` against every file, including derived and
pinned ones. All matched their `.sha256` sidecars. Both VirtIO ISOs also match the SHA-256 the vendor
publishes in the matching RPM's header.

## Media this project pins in `pinned/`

The sibling project's build scripts can delete top-level ISOs. For VirtIO and Windows 11 they do so whenever
the vendor's file changes. For Server 2022 and 2025 it takes something less usual, such as a missing sidecar or
a changed checksum pin. Media in `pinned/` is out of their reach, and `image-apply/lib/common.sh` reads these
from there:

| File in `pinned/` | How it is stored |
|---|---|
| `virtio-win-0.1.285.iso` | A separate file. The sibling deleted the top-level one on 2026-09-05; restored 2026-12-11 from a local copy whose SHA-256 equals the vendor's |
| `2022-SERVER_EVAL_x64FRE_en-us.iso` | Hard link to the top-level file, with its own sidecars (2026-12-11) |
| `2025-26100.32230...SERVER_EVAL_x64FRE_en-us.iso` | Hard link to the top-level file, with its own sidecars (2026-12-11) |
| `win11ent-CLIENTENTERPRISEEVAL_x64FRE_en-us.iso` | Hard link to the top-level file, with its own sidecars (2026-12-11) |

A hard link is a second name for the same data. It takes no extra space, and the data stays when the other
name is deleted. **Copy the cache with `rsync -H` or `cp -a`**, or the linked files will be stored twice.
Because the two names share one file, editing it in place would change both; neither project does that.

Not pinned: the Server 2019 ISO and the SPICE installer. The sibling has no code that deletes either.

**Changing to a newer ISO:** update its path in `image-apply/lib/common.sh`. Files extracted from the old one
(Windows images, drivers, the patched Windows 11 ISO) are replaced automatically on the next build. Nothing has to
be cleared by hand. The new media still needs its own test build.

The top-level `virtio-win-0.1.302.iso` belongs to the sibling project. It was unreadable by normal users
(owner `libvirt-qemu`, mode 0600) until its mode was changed to 0644 on 2026-12-11.

## Re-download links, verified live 2026-12-11

Each link was followed to its final URL with a real request. Nothing was downloaded except the 10 MB
SPICE installer, which was compared with the cached copy.

| File | Fetch this URL | Resolves to (2026-12-11) |
|---|---|---|
| `2019-...iso` | `https://go.microsoft.com/fwlink/p/?LinkID=2195167&clcid=0x409&culture=en-us&country=US` | `17763.3650.221105-1748.rs5_release_svc_refresh_SERVER_EVAL_x64FRE_en-us.iso`. Same name and size as the cached file, and identical in all six 64 KiB ranges sampled |
| `2022-...iso` | `https://go.microsoft.com/fwlink/p/?LinkID=2195280&clcid=0x409&culture=en-us&country=US` | `SERVER_EVAL_x64FRE_en-us.iso`. Size and ETag unchanged |
| `2025-...iso` | `https://go.microsoft.com/fwlink/?linkid=2345730&clcid=0x409&culture=en-us&country=us` | `26100.32230.260111-0550...SERVER_EVAL_x64FRE_en-us.iso`. Same build, size and ETag |
| `win11ent-...iso` | `https://go.microsoft.com/fwlink/?linkid=2334167&clcid=0x809&culture=en-gb&country=gb` | `26200.6584.250915-1905.25h2...CLIENTENTERPRISEEVAL_OEMRET_x64FRE_en-us.iso`. Same build, size and ETag. **No longer the current release, see below** |
| `virtio-win-0.1.302.iso` | `https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/virtio-win.iso` | `archive-virtio/virtio-win-0.1.302-1/virtio-win-0.1.302.iso`. Same version |
| `spice-guest-tools-latest.exe` | `https://www.spice-space.org/download/windows/spice-guest-tools/spice-guest-tools-latest.exe` | No redirect. Same file as the versioned `spice-guest-tools-0.141/spice-guest-tools-0.141.exe`; unchanged upstream since 2018-01-04 |

**Windows 11 has been superseded.** Microsoft's
[download page](https://www.microsoft.com/en-us/evalcenter/download-windows-11-enterprise) now offers
26H2 (`26300.9457.260913-1737.26h2...`) through a **different** fwlink, 2382600. The recorded link
still serves 25H2, so an unchanged ETag on it does not mean the cached ISO is current. 26H2 has not
been downloaded or tested here. Before adopting it, re-verify `os_wim_index` in
`image-apply/lib/common.sh`, since a newer build could reorder or rename editions.

**Corrections to earlier versions of this file:**

- It said the Windows 11 fwlink had already moved past the cached file. It had not. The cached ISO's
  own WIM metadata says 26200.6584, the same build that link resolves to.
- It said Server 2019 had no scriptable link. The *evaluate* page still leads to a registration form,
  but the separate *download* page now links directly to the ISO.
- It said SPICE had no versioned release. Versioned directories exist; the latest is 0.141.

## How to regenerate

```bash
cd ../iso_cache
ls -la
sha256sum *.iso *.exe derived/*.iso pinned/*.iso   # cross-check against each file's own .sha256 sidecar
for f in *.meta derived/*.meta pinned/*.meta; do echo "=== $f ==="; cat "$f"; done
du -sh .
```

Update the table above from that output, bump the snapshot date, and note anything that changed
(new file, removed file, a checksum that no longer matches its sidecar — that would itself be worth
investigating before assuming it's just a benign re-download).
