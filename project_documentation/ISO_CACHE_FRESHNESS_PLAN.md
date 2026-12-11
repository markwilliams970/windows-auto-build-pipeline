# ISO Cache Freshness Checking — Research and Design Plan

Status: **Implemented and validated live, 2026-12-11.** Design approved the same day: Option C and the
four-field status model, without any comparison to Windows cumulative updates. Sections 1–11 are the
design as approved and have not been rewritten; section 12 is the VirtIO problem in detail and section
13 is the implementation record. User documentation is in `README.md`. The engineering log entry is at
the end of `PHASE5_ENGINEERING_LOG.md`.

All upstream observations were made on 2026-12-11 with bounded, read-only requests. No ISO was
downloaded, and no file in the cache or in the sibling repository was changed.

---

## 1. Summary

**Recommendation:** add a deterministic `windows-pipeline check-iso-cache` subcommand (Option C).
Python stdlib only, read-only, no LLM involved. Leave a Claude Skill as an optional later addition.

**The finding that shapes the design: an unchanged ETag on the recorded fwlink does not mean the
cached ISO is current.** The Windows 11 fwlink recorded in our `.meta` still resolves, and still
returns the exact ETag recorded in July. Microsoft has nevertheless released 26H2 Evaluation media,
under a *different* fwlink. The existing ETag convention would report "current" indefinitely. The
thing that moves is the Evaluation Center **landing page**, so discovery has to start there.

### State of the cache on 2026-12-11

Worked out by hand, using the rules proposed in section 5.

| Artifact | Local identity | Upstream | Conclusion |
|---|---|---|---|
| Server 2019 | 17763.3650 | same filename and size; 6 of 6 sampled 64 KiB ranges identical | `NO_CHANGE_DETECTED` |
| Server 2022 | 20348.587 | ETag equals recorded; fwlink still on the landing page | `NO_CHANGE_DETECTED` |
| Server 2025 | 26100.32230 | ETag equals recorded; fwlink still on the landing page | `NO_CHANGE_DETECTED` |
| Windows 11 Ent. Eval | 26200.6584 (25H2) | **26300.9457 (26H2)**, published 2026-09-17 | **`UPDATE_AVAILABLE`** |
| VirtIO stable | 0.1.302 | 0.1.302; vendor SHA-256 equals our *sidecar* | `NO_CHANGE_DETECTED` (file itself unreadable, see P2) |
| SPICE guest tools | 0.141 | byte-identical to the official 0.141 release | `CURRENT_VERIFIED` |

Fresh SHA-256 runs matched the sidecars for every file except VirtIO, which could not be read.

### Existing problems found along the way (not fixed; outside this project's approved scope)

- **P1 — Default builds are currently broken for all four OSes.** `image-apply/lib/common.sh:26` pins
  `virtio-win-0.1.285.iso`, which no longer exists. The sibling's `build.sh` (`download_virtio_iso`,
  line 341) deletes `virtio-win-*.iso` from the shared cache when a newer stable release appears, and
  did so on 2026-09-05. `make-bootable.sh` and `inject-virtio-spice.sh` both exit when the file is
  missing. Established by resolving the path and reading the scripts, not by running a build.
- **P2 — `virtio-win-0.1.302.iso` is `libvirt-qemu:kvm`, mode 0600**, so the normal user cannot read
  it. Repointing the P1 pin alone will therefore probably not be enough. Libvirt's dynamic file
  ownership is the likely cause, not confirmed.
- **P3 — The sibling's Server ISO path has the same delete-and-replace behaviour**
  (`build.sh:165`), so a sibling build can also remove an ISO this project pins by filename.
  *Overstated; see the correction at the end of section 12.*
- **P4 — `ISO_CACHE_INVENTORY.md` is out of date or wrong in five places:**
  1. It lists VirtIO 0.1.285; the cache holds 0.1.302. `derived/2025-noprompt.iso` is not listed.
  2. It says the Windows 11 fwlink "has already moved on". It had not: the cached WIM is
     26200.6584, the same build as the filename that fwlink resolves to, with the same ETag and size.
  3. It says Server 2019 has no scriptable link. It does now (section 3.1).
  4. It says SPICE offers no versioned release. `spice-guest-tools-0.141/` exists.
  5. It says `common.sh` has no `server2019` case. It does.

---

## 2. Prior art

### 2.1 In these two repositories

This repo has no freshness code. The sibling's `build.sh` and `build-windows11.sh` compare the ETag
(Windows) or redirect filename (VirtIO) with the `.meta` sidecar. The comparison is worth reusing.
The surrounding behaviour is not: it treats a network failure as "use the cache", it deletes and
replaces files, and it only ever looks at the recorded fwlink.

### 2.2 External tools

Repository status checked through the GitHub API on 2026-12-11.

| Tool | Licence / last push | Finding | Verdict |
|---|---|---|---|
| [Mido](https://github.com/ElliotKillick/Mido) | MIT / 2024-05 | Discovers eval ISOs by parsing the Evaluation Center *download* page. Right idea. Its link regex matches today's 2019 and 2022 pages but finds **nothing** on the 2025 and Windows 11 pages. | Adopt the technique, not the code |
| [quickemu `quickget`](https://github.com/quickemu-project/quickemu) | MIT / active | Server path adapted from Mido, same regex family. A downloader with no cache comparison. | Same |
| [Fido](https://github.com/pbatard/Fido) | GPL-3.0 / active | By its own description targets consumer/retail downloads, not Evaluation media. Not tested. | Not applicable |
| [nvchecker](https://github.com/lilydjwg/nvchecker) | MIT / active | General version checker. Could cover VirtIO by regex. No notion of local integrity, ISO identity or evidence strength, so the hard parts would still be ours. | Rejected |
| [urlwatch](https://github.com/thp/urlwatch), [changedetection.io](https://github.com/dgtlmoon/changedetection.io) | active | Report that a page changed, not whether our file is superseded. Evaluation Center pages carry per-request content. | Rejected |
| [Renovate](https://github.com/renovatebot/renovate) | AGPL-3.0 / active | Updates version pins in repos; no data source for this media. | Rejected |
| [rgl/windows-vagrant](https://github.com/rgl/windows-vagrant), [StefanScherer/packer-windows](https://github.com/StefanScherer/packer-windows) | MIT | Carry ISO URLs and checksums in templates. Useful hints only; not vendor-controlled. Not examined in depth. | Not a source of truth |

No existing tool covers the problem. What remains to build is a thin comparison layer.

---

## 3. Upstream sources

### 3.1 Microsoft Evaluation Center

**Discovery.** `https://www.microsoft.com/en-us/evalcenter/download-<product>` is plain HTML
(about 150 KB), needs no JavaScript, and lists fwlinks with `aria-label` text.

| Product | fwlink now on the page | Resolves to | Recorded fwlink still listed? |
|---|---|---|---|
| Server 2019 | 2195167 | `17763.3650.221105-1748…SERVER_EVAL_x64FRE_en-us.iso`, 5,652,088,832 B | none was recorded |
| Server 2022 | 2195280 | `SERVER_EVAL_x64FRE_en-us.iso`, 5,044,094,976 B | yes |
| Server 2025 | 2345730 | `26100.32230.260111-0550…SERVER_EVAL_x64FRE_en-us.iso`, 8,152,356,864 B | yes |
| Windows 11 Ent. | **2382600** | `26300.9457.260913-1737.26h2…CLIENTENTERPRISEEVAL_OEMRET_x64FRE_en-us.iso`, 8,225,329,152 B | **no** (2334167, pinned to 25H2 through `aka.ms/Win11E-ISO-25H2-en-us`) |

**Server 2019 no longer needs the form for a freshness check.** The *evaluate* page the project traced
in September still leads to the registration form. The separate, publicly served *download* page links
directly to the ISO host. Nothing is submitted or bypassed by reading it. The manual procedure
(section 8) stays as the fallback in case Microsoft changes this.

**Page labels cannot be trusted alone.** The 2025 page labels released media "Preview", and the 2022
page labels its Russian link "ko-KR". Labels may select a candidate, but the **resolved filename**
must confirm edition, architecture and language.

**HTTP behaviour** (`software-static.download.prss.microsoft.com`):

| Question | Observed |
|---|---|
| HEAD supported, consistent with ranged GET? | Yes; same ETag and Last-Modified |
| Conditional requests? | `If-None-Match` gives 304 on match, 200 on mismatch |
| Range honoured? | Yes, 206 with correct `Content-Range` |
| ETag stable? | Unchanged from July to December for 2022, 2025 and the 25H2 ISO, across two serving regions |
| ETag a file hash? | **No.** It has the shape of a SHA-256 but does not equal the file's. Treat as opaque |
| Varies with user agent or language? | No, in one test on the 2022 ISO |
| Links expire? | No expiry or signature parameters seen |
| Wrong file path | HTTP 400 |
| **Unknown fwlink** | **Redirects to bing.com, HTTP 200, HTML.** "200" proves nothing; host, type, size and filename must all be validated |

**Published hashes**

- Windows 11: `https://aka.ms/VerifyWindowsISO` lists SHA-256 per language for **26H2 only** (KB 5130867).
- 25H2 (ours): not found at any Microsoft source. A search result claimed our exact hash was
  Microsoft-published, but the cited pull request no longer exists. **Unverified, not relied on.**
  A [Microsoft PDF](https://download.microsoft.com/download/b/4/e/b4ed1354-307c-4a5a-8805-9403c42fc66d/Windows11EnterpriseHashValues.pdf)
  from January 2025 covers an earlier release and does not contain it.
- Server 2019/2022/2025: none found.

Because Microsoft appears to replace its hash page at each release, the published hash should be
captured at acquisition time. That is a recommendation for any future acquisition workflow.

### 3.2 VirtIO

`stable-virtio/virtio-win.iso` redirects to `archive-virtio/virtio-win-0.1.302-1/virtio-win-0.1.302.iso`.
`latest-virtio` points to the same release today; only the stable pointer will be consulted.

- **The redirects downgrade to plain `http://`.** `curl -I -L` follows them silently, as the
  sibling's code does. The same paths work over HTTPS, so the checker rewrites to HTTPS and never
  requests plain HTTP.
- **The published `CHECKSUM` file has MD5s for the RPMs only**, nothing for the ISO.
- **The vendor's SHA-256 for the ISO is nonetheless available**, inside the header of the RPM that
  ships it. One range request for the first 512 KiB of the 283 MB RPM is enough (headers were
  426–437 KB). It matched our sidecar for 0.1.302, and matched the hash recorded independently in
  `ISO_CACHE_INVENTORY.md` for 0.1.285. The structure also parsed for 0.1.271.
  Limitation: these RPMs carry no GPG signature, so trust rests on HTTPS to `fedorapeople.org`.

### 3.3 SPICE

`spice-guest-tools-latest.exe` has the same size, ETag and Last-Modified (2018-01-04) as
`spice-guest-tools-0.141/spice-guest-tools-0.141.exe`. The 10 MB file was fetched and hashed in
memory (never executed): **identical to the cached copy**. The executable has no version resource, so
the versioned directory is what identifies it. A detached GPG signature exists, but checking it needs
a trusted copy of the signing key, which is out of scope.

It fits the same model and should be included. At 10 MB, a full comparison is cheap enough to be its
standard `--verify-hashes` check.

### 3.4 Servicing builds

Microsoft's release-health pages are parseable. First-listed builds on 2026-12-11: 17763.9625,
20348.6019, 26100.34034 (Server), 26200.10251 (25H2), 26300.10251 (26H2). Every eval ISO is well
behind its servicing build while three of the four are still the newest media offered. This confirms
that servicing currency must stay a separate field that never affects the freshness status.

---

## 4. Identifying local files

**Windows ISOs.** The install WIM is stored contiguously, so its header can be found by scanning for
the `MSWIM` signature on 2 KiB boundaries, and its XML read in place. A prototype took **under 1 second per
ISO**, with no extraction, mount, sudo or external tool needed for the scan. (The usual method
extracts a 4–7 GB WIM.)

| ISO | Build | Images | Edition used by the pipeline |
|---|---|---|---|
| 2019 | 17763.3650 | 4 | index 2, ServerStandardEval, x64, en-US |
| 2022 | 20348.587 | 4 | index 2, ServerStandardEval, x64, en-US |
| 2025 | 26100.32230 | 4 | index 2, ServerStandardEval, x64, en-US |
| Windows 11 | 26200.6584 | 1 | index 1, EnterpriseEval, x64, en-US |

These agree with the filenames where a filename carries a build. For 2022 they also agree with the
earlier `wimlib` reading and an installed disk's registry UBR (Phase 3 log, 2026-08-24). The registry
cross-check was done only for 2022. `os_wim_index` is still correct for all four cached ISOs.

**Derived ISOs** are recognised by their location (`derived/`) and `source_iso_sha256` in `.meta`.
They are listed as derived, with a note if the source hash no longer matches a cached stock ISO.

**Hashing cost.** 26 GB took 25 s at under 4 MB of memory, plus 8 s for the derived ISO. Some of that
may have come from the page cache, so a cold run could be slower. This is cheap enough that **no hash
cache is needed**, which avoids a whole class of stale-result problems.

---

## 5. Evidence and status model

Each artifact gets **four independent fields**. None can mask another.

| Field | Values |
|---|---|
| `integrity` | `VERIFIED` (hashed this run), `RECORDED` (sidecar present, not hashed this run), `MISMATCH`, `UNREADABLE`, `NO_SIDECAR`, `BAD_SIDECAR`, `CHANGED_DURING_CHECK`, `MISSING` |
| `upstream` | `REACHABLE`, `UNAVAILABLE`, `UNEXPECTED_RESPONSE`, `NOT_CHECKED` |
| `freshness` | see below |
| `pipeline_ref` | `OK`, `MISSING`, `NOT_READABLE`, `NONE`: does the path `common.sh` actually uses exist? |

`pipeline_ref` was not in the request. It is included because P1 is exactly the failure a cache
check should catch, and nothing else catches it before a build fails.

### Freshness values, first matching rule wins

| Status | Requires |
|---|---|
| `NOT_CHECKED` | offline mode |
| `MANUAL_CHECK_REQUIRED` | source leads to a registration page, or the landing page no longer yields a usable link |
| `UNKNOWN` | source unavailable, response failed validation, or the local file cannot be identified |
| `UPDATE_AVAILABLE` | validated upstream artifact, same product/edition/arch/language/channel, **and** strictly higher version |
| `UPSTREAM_CHANGED_UNCONFIRMED` | evidence of a different artifact but no provable ordering; also used for contradictory evidence, such as upstream appearing older |
| `CURRENT_VERIFIED` | a vendor hash (or full vendor copy) equals a SHA-256 computed **in this run** |
| `NO_CHANGE_DETECTED` | currently advertised artifact matches on ETag recorded at acquisition, or vendor hash equals the recorded sidecar, or filename + size + all sampled ranges match |
| `UNKNOWN` | anything else |

`LOCAL_MISSING`, `INTEGRITY_FAILURE` and `SOURCE_UNAVAILABLE` from the request become values of the
other fields. Files nobody recognises are listed as `UNMANAGED`, and derived ones as `DERIVED`.

**Evidence strength** is reported as a named class, never a percentage:
`vendor-hash` > `vendor-copy-sampled` > `recorded-validator` > `name-and-size`.
`name-and-size` alone never yields a positive result.

**Range sampling** compares six 64 KiB ranges (start, WIM header, 25/50/75 %, end) with the cached
file. It covers the case where no ETag was recorded (Server 2019), or where an ETag changed but the
content may not have. Cost is 384 KiB. It found the cached and 26H2 ISOs different in both ranges
tried. It is strong evidence of identity, not proof of full equality, and is labelled that way.

**Hard rules**

1. A failed or invalid request never produces `CURRENT_VERIFIED` or `NO_CHANGE_DETECTED`.
2. An ETag match counts only if the artifact is the one the landing page advertises **now**.
3. `integrity` problems always appear in the summary and the exit code, whatever the freshness.
4. Servicing builds never influence `freshness`.

---

## 6. Alternatives considered

| | A: Skill only | B: Standalone script | **C: CLI subcommand** | D: CLI + Skill | E: Existing tool |
|---|---|---|---|---|---|
| Deterministic, testable | no | yes | **yes** | yes (CLI part) | partly |
| cron / systemd | poor | yes | **yes** | yes | yes |
| Cost per run | tokens | none | **none** | none unless Skill used | none |
| Fits repo conventions | new | second entry point, against Phase 5 | **yes** | yes | new dependency |
| Copes with upstream redesign | best | code change | **code change** | best | config change |
| Sharing with sibling | by copy | easy | **`--cache-dir`, JSON** | same | easy |

**C is recommended.** Every routine case proved scriptable, so an LLM would add cost and variation
without adding accuracy. Phase 5 deliberately reduced the project to one CLI, which argues against B.

**On the Skill (D):** its real use is diagnosis after a provider reports `UNEXPECTED_RESPONSE`, for
example when Microsoft redesigns a page. That has not happened yet. Suggest deciding after live
validation. If added, it would be a short `.claude/skills/check-iso-cache/SKILL.md` that runs the CLI
and labels its own research separately.

---

## 7. Design

```
 common.sh (existing) ──► paths the pipeline uses ───────┐
 cache directory ──► local.py: inventory, sidecars, WIM ─┤
                                                         ├─► evaluate.py ─► table / JSON + exit code
 sources.py: one entry per artifact                      │   (pure function, no I/O)
   evalcenter / virtio / spice ──► http.py (bounded) ────┘
```

| File | Purpose |
|---|---|
| `src/windows_pipeline/commands/check_iso_cache.py` | arguments, rendering, exit code |
| `src/windows_pipeline/iso_cache/local.py` | discovery, sidecars, hashing, WIM identity |
| `src/windows_pipeline/iso_cache/http.py` | the only module that touches the network |
| `src/windows_pipeline/iso_cache/sources.py` | artifact table and three resolvers |
| `src/windows_pipeline/iso_cache/evaluate.py` | section 5 rules |
| `src/windows_pipeline/cli/main.py` | register the subcommand (only existing code file changed) |
| `tests/` | new; `pyproject.toml` already points pytest here, but the directory does not exist |

**No new runtime dependencies and no state file.** `pytest` is already declared as the `dev` extra.

**Sources of truth.** ISO paths continue to come from `common.sh`, read the way `common_sh.py` already
does. Acquisition facts stay in `.sha256`/`.meta`. `sources.py` adds only what is recorded nowhere
else: landing pages, allowed hosts and filename patterns. The inventory document stays a human
snapshot, and the checker neither reads nor writes it.

### CLI

```
windows-pipeline check-iso-cache [ARTIFACT ...]   # server2019 server2022 server2025 windows11 virtio spice
    --verify-hashes     full SHA-256 of local files (~35 s here)
    --offline           local checks only, no network
    --cache-dir PATH    overrides ISO_CACHE_DIR
    --format table|json
    --verbose           evidence, redirect chains, limitations
```

The default run checks structure, sidecars and upstream metadata, and says plainly that files were not
hashed. JSON carries a `schema_version`, all four fields, evidence, limitations, URLs, HTTP metadata,
UTC timestamp and suggested next action per artifact. Progress goes to stderr, so stdout stays clean.

| Exit | Meaning (highest severity wins: 5, 3, 4, 0) |
|---|---|
| 0 | nothing needs attention |
| 1 | internal error |
| 2 | usage error |
| 3 | update available, or upstream changed |
| 4 | one or more artifacts could not be determined |
| 5 | local problem: mismatch, missing, unreadable, or broken pipeline reference |

Today's cache would exit **5** (P1 and P2), with Windows 11's update also in the report.

### Network safeguards

- HTTPS only, with certificate verification; `http://` redirects rewritten to HTTPS, never requested.
- Redirects followed manually, at most 8, each hop checked against a per-source host allowlist.
- 10 s connect and 30 s read timeouts. At most 2 retries, on 429/5xx/connection errors only,
  honouring `Retry-After` up to a cap.
- Every body read is capped (pages 5 MB, RPM header 512 KiB, samples 64 KiB, SPICE 20 MB). The
  connection is closed at the cap, so a server that ignores `Range` cannot send a whole ISO.
- A binary must pass host, content type, plausible size and filename pattern checks.
- Remote content is parsed as data only: nothing executed, no forms submitted, no credentials.
- One source failing never stops the others.

### Compatibility

The check is never called by `create`, so builds keep working offline and unchanged. An optional
`create` preflight warning is possible later, opt-in and non-blocking. It is not in this scope.

---

## 8. Failure modes, risks and manual procedure

| Risk | Handling |
|---|---|
| Microsoft redesigns the landing page | no valid link gives `MANUAL_CHECK_REQUIRED`, never "current". **Most likely long-term breakage** |
| Server 2019 direct link withdrawn | detected as a registration page; manual procedure printed |
| Next feature release uses a new filename style | filename fails validation, giving `UNKNOWN`; needs a pattern update |
| RPM header unavailable | falls back to stable version + size + sampling |
| Microsoft changes ETags without changing content | sampling separates the two cases |
| WIM scan finds `boot.wim` first | entries without a real edition ID are skipped |
| Cache replaced mid-check by a sibling build | size/mtime compared before and after hashing |

**Manual check, for any Microsoft artifact:** open the `download-` page in a browser, start the en-US
64-bit ISO download, note the filename, cancel, and compare the build number with the one the checker
prints for the local file. If a form appears, it is for you to complete; the tool never will.

---

## 9. Testing

Tests run with no internet and no real ISOs, using synthetic files with a minimal WIM header, trimmed
captured pages, and a local `http.server` for redirects, ignored ranges, 403/404/405/429/5xx and
timeouts. A fixture blocks non-loopback connections, so accidental network use fails the test.

- `evaluate.py` is pure, so every rule and every section 15 semantic case becomes a table-driven test.
- **Regression test for this plan's main finding:** recorded fwlink with an unchanged ETag, while the
  landing page advertises a newer release, must give `UPDATE_AVAILABLE`.
- **Negative tests:** every network failure type, HTML with HTTP 200, the bing.com redirect, wrong
  edition/language/architecture, LTSC instead of Enterprise, and a newer `latest-virtio` with stable
  unchanged. None may give a positive freshness result.
- **Read-only test:** names, sizes, mtimes and contents of the cache compared before and after a run.
- The command's existing siblings are covered by `--help` and `list` smoke tests.

Live validation then runs against the real cache, twice, recording time and bytes transferred.

---

## 10. Implementation phases

Each stops if its gate fails.

| Phase | Work | Gate |
|---|---|---|
| 3a | `local.py`, `--offline`, `--verify-hashes`, `pipeline_ref`, rendering, tests | reports P1 and P2; identities match section 4 |
| 3b | `http.py` and its tests | all failure-mode tests pass |
| 3c | `evaluate.py`, then Microsoft, VirtIO and SPICE sources | reproduces the section 1 table |
| 4–5 | complete the test matrix; live validation, repeated | results consistent, cache unchanged |
| 6 | README section, engineering log, example systemd timer (documented, **not installed**) | final review |

Rough size: 500–700 lines of code, plus tests.

Deliberately left out: downloading or replacing media, a Skill, a build preflight, servicing-build
lookup, and SPICE signature checking.

---

## 11. Decisions needed

1. **Approve Option C and the four-field status model?**
2. **Servicing builds:** recommended to report only the build *inside* each ISO, and leave out the
   comparison with the latest cumulative update. It adds another page to maintain and would show
   every ISO as behind, permanently.
3. **P1/P2 (broken VirtIO pin):** fix separately, before or after this work? Moving to 0.1.302 changes
   drivers in every build, so it needs a real build to validate. Restoring 0.1.285 is the lower-risk
   option, but the sibling's next VirtIO refresh would delete it again unless one of the projects changes.
4. **P4 (inventory corrections):** include in the Phase 6 documentation update?

### Assumptions and limits

- English (en-US), x64, Evaluation media only, matching what is cached.
- Upstream behaviour was observed from one host on one day, apart from ETags, which were also compared
  with values recorded in July.
- The 26H2 ISO was not downloaded. Its build comes from Microsoft's filename, and whether this pipeline
  can build from it is unknown.

---

## 12. VirtIO problem in detail

**Timeline**

| When | What |
|---|---|
| 2026-08-27 | virtio-win 0.1.302 released; the stable link moves to it |
| 2026-09-05 11:09 | The sibling's `build.sh` sees the new release, downloads it, then deletes every `virtio-win-*.iso` in the cache, including the 0.1.285 this project pins |
| 2026-10-05 10:28 | The 0.1.302 file's ownership changes (its ctime), leaving it `libvirt-qemu`, mode 0600 |

**Two separate faults**

1. *Missing file.* `make-bootable.sh:38` and `inject-virtio-spice.sh:104` stop when `VIRTIO_WIN_ISO`
   does not exist. The first serves the three Server builds and the second serves all four OSes.
2. *Unreadable file.* The sibling downloads through `mktemp`, which creates files as 0600, and keeps
   that mode. The owner change is most likely libvirt taking ownership when a VM had the ISO attached.
   That part is inferred: the libvirt logs need root, and no current VM definition references the file.

**Changing the pin to 0.1.302 has a hidden trap.** `make-bootable.sh` keeps extracted drivers in
`image-apply/output/virtio-drivers/`, and skips extraction if they are there. All 32 cached files match
0.1.285 by hash. After a pin change, Server builds would get viostor and netkvm from **0.1.285** and
vioscsi from **0.1.302**, with no warning. That directory has to be cleared as part of any upgrade.

**What differs between the releases** (from per-file hashes in the two RPM headers, no ISO needed): for
every OS we build, the viostor, vioscsi and NetKVM `.sys`, `.inf` and `.cat` files all changed. qxldod
(checked in its `2k19` folder) did not. **Corrected 2026-12-11:** this section first
called the INF changes the main risk. Comparing their contents showed that viostor's and vioscsi's INFs differ
only in copyright and version lines, and that netkvm's changes touch nothing `tools/gen-viostor-ddb-reg.py`
hardcodes. The driver binaries did change, so an upgrade still needs test builds.

**Options**

| | Work | Risk |
|---|---|---|
| **A. Restore 0.1.285 (recommended)** | A verified copy is in `~/Downloads`; its SHA-256 equals the vendor's. Put it in a subdirectory such as `iso_cache/pinned/` and point `common.sh` there | Low: same drivers as every confirmed build. The sibling only deletes from the top level, so it would survive |
| B. Move to 0.1.302 | Fix permissions (needs sudo), clear the driver cache, re-check the INF values, then build and verify all four OSes | Real: new boot-critical drivers |
| C. Stop the sibling deleting files | Change its `build.sh` | Fixes the cause, but is a change to the other project |

A now, with B later as its own tested change, is the suggested order.

**Resolved 2026-12-11 with option A.** The verified copy is now `iso_cache/pinned/virtio-win-0.1.285.iso`
(mode 0644, with sidecars), and `common.sh` points there. Checked afterwards: SHA-256 matches, the
expected drivers are present for all four OSes, and each `viostor.sys` is identical to the one already in
the driver cache. **No build has been run since.** The 0.1.302 file was made readable
(0644) later the same day and now verifies against the vendor's hash.

**Server 2022, Server 2025 and Windows 11 pinned as well, 2026-12-11.** These had the same exposure. P3
named only the Server ISOs and missed Windows 11 (`build-windows11.sh:97`). All three are now hard
links in `pinned/`, and `common.sh` reads them there. The sibling still needs its top-level names, so
moving the files would have made it download about 20 GB again. The 2025 file was mode 0600 and is now 0644, so
that libvirt taking ownership could not make it unreadable, as happened to VirtIO 0.1.302. The checker now
reports hard-linked names as one file.

**Corrected 2026-12-11:** "the same exposure" is right for Windows 11 but overstated for the Server ISOs. Running
the sibling's own functions against throwaway files showed that a changed Server 2022 ISO is rejected by a
pinned checksum *before* anything is deleted, and that Server 2025 is never checked upstream. Line 165 still
deletes either one in narrower cases, such as a missing sidecar, so the pins stay. Details and a proposed fix are
in the sibling's `HANDOFF_ISO_CACHE_SAFETY.md`.

---

## 13. Implementation record

**Delivered:** `commands/check_iso_cache.py`, the `iso_cache/` package (`local`, `http`, `sources`,
`evaluate`), `media_path()` in `common_sh.py`, the CLI entry, and the repository's first `tests/`.
No new runtime dependency.

**Changes from the approved design, all small**

- Added the integrity value `INVALID_FORMAT`. An ISO records its own volume size, so truncation and
  damage are detected without hashing.
- "Registration form" and "page layout changed" are reported as upstream state `MANUAL_ONLY`.
- Microsoft's hash for the Windows 11 release on offer is read and reported, so a future 26H2 download
  can reach `CURRENT_VERIFIED`.

**Found while building**

- The first WIM scan used `mmap`. It was fast but showed 695 MB of resident memory (reclaimable file
  pages). Replaced with a chunked search: 44 MB, and 1.6 s instead of 0.4 s for all ISOs.
- The report first suggested one action per artifact, which hid the second VirtIO fault. It now lists
  every local fault.

**Tests:** 118 passed in about 2 s, offline, with synthetic media. To check the tests themselves, eight
key rules were broken one at a time (for example trusting damaged files, ignoring a newer version, or
reading the body when a range is ignored). Each break made at least one test fail.

**Live validation against the real cache**

| | Result |
|---|---|
| Statuses | Same as the table worked out by hand in section 1 |
| Repeatability | Two consecutive runs gave identical conclusions |
| Normal run | 19–22 s, 1.9 MB received |
| With `--verify-hashes` | 42 s, 11.7 MB received (10 MB of it the SPICE installer) |
| Cache before and after | Identical size, mtime, ctime, mode and owner for every file |
| Exit code | 5, correctly, because of the VirtIO problem |

**Not exercised live:** `MANUAL_CHECK_REQUIRED`, `UPSTREAM_CHANGED_UNCONFIRMED` and the failure paths
did not occur against the real sources; they are covered by tests only.

**Known limits:** proxies set through `HTTPS_PROXY` are not used. Only en-US x64 media is recognised.
Microsoft publishes no hash for the Server ISOs that we could find, so they cannot reach
`CURRENT_VERIFIED`.

**Possible later work, not started:** record the ETag and published hash when media is next downloaded;
an opt-in warning from `create`; a Claude Skill for diagnosing a source that changes shape.
