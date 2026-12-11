# Phase 5 Engineering Log: Lifecycle Automation - the `windows-pipeline` CLI

Status as of this writing: **Phase 5 is done.** What started as CLAUDE.md's own three-line Phase 5
scope ("build workflow, verification workflow, destroy workflow") became something larger by
explicit user direction partway through: consolidating `build.sh`, `register-vm.sh`, and two
genuinely new workflows (`verify`, `destroy`) into one installable Python CLI, `windows-pipeline`,
with real state tracking and a host/guest identity split that didn't exist before. `build.sh` and
`register-vm.sh` are retired - see this log's own E5 section for why that was safe, and git history
for the scripts themselves. See `../CLAUDE.md`'s own Phase 5 section for the current, rolled-up
status; treat this file as the chronological record behind that summary, matching every other
phase's own log in this project.

This log follows the same convention as `PHASE2_ENGINEERING_LOG.md`/`PHASE3_ENGINEERING_LOG.md`:
symptom, diagnosis, root cause, fix, in the order things actually happened, dead ends included.

---

## Reframing: from "add two scripts" to "one CLI" (design discussion)

The original ask was narrow: add `verify` and `destroy` alongside the existing `build.sh`/
`register-vm.sh`. The user redirected this before any code was written, for a concrete reason: the
NetBIOS computer name baked into each OS (`WIN2022PROD`, fixed per OS in `image-apply/lib/common.sh`)
works fine as a *guest-side* identity, but is a bad *host-side* identity — every rebuild of the same
OS produces the identical name, so `register-vm.sh` could only ever have one `win2022prod` domain
registered at a time, forcing an undefine-and-redefine dance on every re-registration and making
`virsh list --all` useless for telling builds apart. The fix: decouple them. A new, host-side-unique
identifier (`<netbios-lowercase>-<timestamp>-<uuid8>`, e.g. `win2022prod-20260904-1314-a1b2c3d4`) is
generated once at `create` time and reused everywhere on the host side (qcow2 basename, Packer
`build_id`, NVRAM filename, and eventually the libvirt domain name itself) — this is really just
finishing something `build.sh` had already half-built (its own `BUILD_ID`, `<os>-<timestamp>`, existed
purely to stop concurrent builds of the same OS from colliding on a shared path). The guest's own
`ComputerName` is untouched by any of this.

This, in turn, needed somewhere to actually track the mapping between a host ID and everything that
belongs to it (its qcow2 path, its OS, whether it's been registered, etc.) — state that didn't exist
anywhere before. `../windows11-lab` was named explicitly as a reference for the *mechanics* of
building this (argparse subcommands, a pip-installable console script, atomic JSON state writes via
temp-file-then-`os.replace`) — **not** for its own `ImageGraph`/`NodeManifest` data model, which
tracks an immutable qcow2 layer lineage because that project supports cloning from golden images.
This project deliberately never does that (`../CLAUDE.md`'s "Ephemeral Infrastructure, Still"
principle — every build applies the WIM fresh), so the state design here is flat by construction:
one JSON record per host ID, holding only its *current* state, overwritten in place as it moves
through its lifecycle. No history, no graph. Confirmed explicitly with the user mid-design
("Please understand that I was pointing to windows11-lab for the command syntax and structure, not
the graph theory") after a first design pass had already gotten this right.

## Research: prior art for "destroy" and "verify"

Consistent with this project's own research-first standard, both new workflows were researched
before any design was committed to:

- **Libvirt "destroy" conventions**: `vagrant-libvirt`'s actual `destroy_domain.rb` source (read
  directly, not summarized) gave a proven sequence — delete snapshots, remove managed-save state,
  undefine the domain (with an explicit `--nvram`/`--keep-nvram` flag), then delete backing storage.
  `terraform-provider-libvirt`'s own issue tracker confirmed two of these steps aren't optional
  niceties but hard libvirt failure modes: `virsh undefine` on a UEFI/NVRAM domain fails outright
  without an explicit nvram flag, and fails outright if the domain still has snapshots. A third
  finding — libvirt does not release a domain's dynamic DHCP lease on undefine, and current `virsh`
  has no command to force one either (`net-dhcp-leases` is list-only, checked directly against this
  host's own libvirt 10.0.0, not assumed from documentation) — was accepted as a known, deliberate
  gap rather than a reason to request broader sudo access for what's ultimately a cosmetic issue (the
  lease expires on its own).
- **Verification frameworks**: Goss, Testinfra, and Chef InSpec were all evaluated and explicitly
  **not** adopted. All three turned out to be DSL wrappers over the same WinRM+PowerShell/WMI checks
  this project's own scripts already perform by hand — adopting one would add a real runtime
  dependency for no functional gain, exactly the "hidden dependency" trap this project's own
  standards warn against. What was adopted from the research instead was *convention*, not tooling: a
  consistent per-check result shape (name/passed/detail) so results aggregate the way a framework's
  own report would, without needing the framework.
- **Disk/artifact retention conventions**: a genuine negative result — no established "keep N most
  recent" pattern exists for qcow2/libvirt pipelines specifically, and Packer's own artifact handling
  is per-build, not cross-build retention. Left as bespoke, consistent with this project's existing
  manual, confirm-before-delete disk-hygiene discipline (`../CLAUDE.md`'s Engineering Standards).
- **A close full-lifecycle analog**: none found. No GitHub project combining offline WIM application
  with a libvirt destroy/lifecycle workflow turned up — consistent with this project's own established
  pattern of finding strong prior art for individual *primitives* (`bcdboot`, `hivex` driver
  injection, BCD-SYS) but never for the whole pipeline shape at once. Phase 5's actual lifecycle
  commands are original engineering, informed by the primitives above, not adapted from an existing
  tool.

## Design

- **Identity**: `<netbios-lowercase>-<timestamp>-<uuid8>`, generated once by `create`, reused as the
  qcow2 basename, Packer `build_id`, NVRAM filename, and libvirt domain name.
- **State store**: one JSON file per host ID (`HostRecord`/`StateStore`), atomic writes modeled on
  `windows11-lab`'s own `ManifestStore` mechanics, deliberately without any of its graph/layer
  concepts — see the reframing section above.
- **Command surface**: `create`, `list`, `register-vm`, `start`, `stop`, `verify`, `destroy`.
- **Package**: Python + `argparse`, `src/windows_pipeline/`, a `pyproject.toml` console-script entry
  point — structured like `windows11-lab` mechanically, not its graph model (see above). The package's
  own code stays a thin orchestration layer: every actual heavy-lifting operation (partitioning,
  `wimlib` apply, `bcdboot`, Packer, driver injection, tool install) is invoked as a subprocess against
  the existing, already-proven `image-apply/*.sh` scripts, never reimplemented in Python.
- **Locked decisions from discussion, before implementation started**: `destroy` defaults to keeping
  the disk (`--purge-disk` opts in, since a real build can take 15-50+ minutes to reproduce);
  `create` and `register-vm` stay separate commands (building a disk doesn't have to mean
  immediately committing it to a persistent, host-visible domain); `build.sh`/`register-vm.sh` are
  retired outright once the CLI is proven equivalent, not kept around as deprecated wrappers.

---

## E1: `create`, `list`, the state store

Ports `build.sh`'s body unchanged underneath — every actual script invocation
(`partition-disk.sh`/`apply-image.sh`/`make-bootable.sh`/`apply-unattend.sh`/Packer/
`inject-virtio-spice.sh`/`install-tools.sh`/`windows11-setup-install.sh`) is identical to what
`build.sh` already ran. The only new logic is host-ID generation up front and a state record
tracking `creating -> built|failed`.

### Real bug: `pywinrm` silently unresolvable under an activated venv

**Symptom.** Three consecutive `windows-pipeline create server2022` runs (invoked the natural way,
`source .venv/bin/activate && windows-pipeline create server2022`) failed identically at
`inject-virtio-spice.sh`'s Stage 1 WinRM wait — always timing out, first at the script's default
600s, then again at an experimentally-raised 1800s. Manual, direct invocations of the *exact same
script* against the *exact same disk* that had just timed out succeeded within seconds, every time.

**Diagnostic trail, including the wrong turns (kept here honestly, per this project's own "document
dead ends too" convention).** Several real hypotheses were formed, tested with real evidence, and
disproven in turn before the actual cause was found:

- *First-time PnP hardware enumeration is slow.* Disproven directly: a disk whose Stage 1 verify-boot
  hardware topology was genuinely new (never before booted) came up in 30 seconds via the real CLI on
  a later attempt — a true "first encounter" that was fast, not slow.
- *NLA/network-profile classification lag.* A real, plausible-looking lead — `Microsoft-Windows-WinRM`
  Event 10149 ("service is not listening for WS-Management requests") recurred across the whole
  stuck window. Disproven directly by reading the guest's own `NetworkProfile/Operational` event log:
  the network was already classified `Private` within 18 seconds of boot, many minutes before the
  10149 events stopped recurring.
- *Windows Defender's first-run scan.* Disproven directly: `Get-MpComputerStatus` showed
  `QuickScanAge`/`FullScanAge` both at their "never run" sentinel value.

Real evidence was gathered throughout via QMP screenshots (confirming the guest was fully booted to
a live, interactive Server Manager desktop the *entire* stuck window, never hung) and direct guest-side
Event Log/Task Scheduler archaeology over WinRM once a diagnostic boot happened to succeed — a
genuinely useful investigative technique that, this time, was aimed at the wrong layer.

**Actual root cause**, found by comparing the script's own `winrm_ps()` call against an ad hoc
equivalent, live, side by side: `source .venv/bin/activate` prepends `.venv/bin` to `PATH` for the
*entire process tree*, including every subprocess `create.py` spawns via `subprocess.run()`.
`inject-virtio-spice.sh`'s own `winrm_ps()` function calls a bare `python3` for its WinRM-readiness
checks — under the activated `windows-pipeline` venv, that resolved to `.venv/bin/python3`, which had
no `pywinrm` installed (the new package's `pyproject.toml` originally declared zero dependencies, on
the reasoning that it only orchestrates existing scripts and needs nothing itself). Every retry
crashed instantly on `import winrm`, and the wait loop's own `winrm_ps 'hostname' >/dev/null 2>&1`
redirect silently swallowed the traceback — indistinguishable, from the log, from a genuinely slow or
hung WinRM/Windows problem, for the entire investigation above.

**First fix attempt, reverted.** Stripped the active venv's `bin` directory back out of `PATH` before
invoking any subprocess, routing calls to the system `python3` instead. Rejected by the user on sight:
this silently reintroduces exactly the kind of implicit, undeclared dependency this project's own
standards warn against (the venv should be self-contained, not routed around), and a change to how
subprocess environments are constructed isn't a call to make unilaterally.

**Real fix**: declared `pywinrm` as a proper dependency of the `windows-pipeline` package itself
(`pyproject.toml`'s `dependencies`), so an activated venv's own `python3` has it installed directly —
no PATH manipulation, no routing around anything. Verified two ways: `.venv/bin/python3 -c "import
winrm"` succeeds under activation, and the literal code path each script uses (`Session.run_cmd`/
`run_ps`) was exercised under activation and confirmed to reach the real network layer
(`ConnectionError` against an unreachable address) rather than failing on import.

**Full dependency audit**, performed afterward at explicit user request ("I don't want to run into a
6 reboot failure again. Triple check."): every `python3` invocation across every script `create`
shells out to, every `tools/*.py` script, and `windows_pipeline`'s own package code, checked
import-by-import. Confirmed the *only* third-party import anywhere in the whole invoked surface is
`winrm` itself, and confirmed `pywinrm`'s own transitive dependency tree (`requests`,
`requests-ntlm`, `xmltodict`, plus their own further deps) is fully present and resolves correctly.

**Validated** end-to-end with a full, clean `windows-pipeline create server2022` run, venv activated
(matching real-world usage): offline apply → Packer/IIS → `inject-virtio-spice.sh` Stage 1/2 (both
confirmed instantly, matching every previously-proven-good manual run) → `install-tools.sh` (all six
tools installed with real, live-resolved versions, Datadog Agent included via a dummy API key for
testing purposes).

## E2: `register-vm`, `start`, `stop`

Ports `register-vm.sh`'s device model and precondition check unchanged. One real simplification
falls out directly of E1's identity redesign: host ID *is* the libvirt domain name now — no separate
`vm_name` argument, no "guess the most recently modified build" resolution logic, since the state
store already knows exactly which disk belongs to which host ID.

The `inject-virtio-spice.sh` completion-marker check (a real qemu-nbd + ntfs-3g offline read, not a
trust-the-caller's-metadata shortcut) was extracted into its own script,
`image-apply/check-virtio-spice-marker.sh`, so both `register-vm.sh` (while it still existed) and the
new `register_vm.py` could share one implementation rather than re-implementing the
attach/mount/detach dance in Python — this project's "reuse the pattern, don't rewrite bash that
already works" standard, applied to its own prior work this time.

**Validated** end-to-end against a real disk (the E1 build above): `register-vm`'s marker check
passed against a genuine on-disk marker; `start` produced a real boot, confirmed both visually
(`virsh screenshot` — a genuine Windows lock screen) and over real, authenticated WinRM (`hostname` →
`WIN2022PROD`, over the libvirt `default` NAT network's own DHCP-leased IP, not a hostfwd tunnel);
`stop` gracefully shut it down within its timeout. Also confirmed live: the host/guest naming split
works exactly as designed — the libvirt domain name and the DHCP lease's own reported hostname are
visibly different, non-colliding identifiers throughout.

## E3: `destroy`

Sequence adopted directly from `vagrant-libvirt`'s own proven order (see Research above): stop if
running → delete snapshots → remove managed-save → undefine (`--nvram`, confirmed not optional) →
delete disk artifacts only if `--purge-disk` (kept by default).

### Real bug: `--purge-disk` didn't know about most of a build's own footprint

The first live `destroy --purge-disk` run correctly undefined the domain and deleted the one qcow2
path known to the state record — and, at the user's own prompting to verify rather than trust the
reported success, a direct `find` sweep for that host ID across the whole repo turned up real
leftovers: Packer's own scratch pre-build efivars file, Packer's entire per-build output directory
(with its own leftover `efivars.fd` inside), `inject-virtio-spice.sh`'s own per-run work directory,
and `install-tools.sh`'s own per-run work directory. Building this list also surfaced a second,
pre-existing gap: `create`'s own pre-Packer qcow2 copy
(`image-apply/output/builds/<host_id>.qcow2`) is never cleaned up even on a fully successful build —
`build.sh` had the identical gap before it, not something Phase 5 introduced, but genuinely part of a
build's real disk footprint and something a thorough `--purge-disk` should cover regardless of origin.

**Fix**: `destroy` now enumerates every known per-host-ID location across the pipeline's real output
directories up front, lists every one it actually finds before asking for confirmation (matching this
project's own disk-hygiene standard — state what's proposed for deletion, and why, before deleting
it), and removes all of them. Re-validated live: a second `destroy` run against the same
now-partially-cleaned host ID correctly found and removed all five remaining artifacts, confirmed
gone by a repeat `find` sweep.

One design choice made, then reversed, at explicit user request: `destroy` originally left a `state:
destroyed` tombstone record behind so `list` could show recently-destroyed VMs. The user didn't want
this ("I don't need a tombstone reminder") — changed to a full `ctx.store.delete(host_id)`, no history
kept, which is really just the state store's own "one state per VM, not history" principle applied
consistently through to the terminal state too.

DHCP lease cleanup remains the known, deliberate non-goal identified during research — documented
directly in `destroy.py`'s own module docstring rather than silently omitted.

## E4: `verify`

Four check groups, all requested together up front: connectivity/OS-identity baseline, role detection
(AD DS/IIS/SQL Server), VirtIO/SPICE device health, and Tools/Datadog Agent health. Each is a small,
self-contained PowerShell snippet sent over WinRM — the same shape every `image-apply/*.sh` script
already uses, not a framework (see Research above). Role/VirtIO/tool success criteria are copied
directly from this project's own already-proven evidentiary bar, not reinvented: NTDS/DNS/ADWS plus a
real `Get-ADDomain` call for AD DS; `W3SVC` plus a real HTTP 200 for IIS; `MSSQLSERVER` plus a real SA
login and `SELECT 1` for SQL Server (this project's own distinct SA password, never the OS
Administrator password); the identical `Get-Disk`/`Get-NetAdapter`/`Get-PnpDevice`/`vdservice` checks
`inject-virtio-spice.sh`'s own Stage 2 already performs; the identical registry `DetectPattern` regex
scan `install-tools.ps1`'s own `Get-ToolStatus` uses (re-invoking `install-tools.ps1` itself directly
wasn't an option — it's only ever staged onto a transient delivery ISO during
`install-tools.sh`'s own build-time session, never left on the guest afterward).

### Real bugs, found testing against a live VM

**Test methodology.** Rather than spend another full ~15-20 minute build cycle for a fresh test VM,
`verify` was pointed at an already-running VM from the *sibling* project
(`../windows-server-vm-automation`'s `win2022-dc`) via a manually-constructed, temporary state
record — a deliberate control expected to legitimately fail some checks, since that VM never went
through this project's own `inject-virtio-spice.sh`/`install-tools.sh`.

- **Bug 1**: an uncaught `InvalidCredentialsError` (the sibling project uses a different admin
  password, `ChangeMe-Lab123!`, than this project's own `TestP@ssw0rd123`) crashed with a raw Python
  traceback instead of reporting a clean check failure. Fixed in `winrm_util.py`'s `run_ps()`: it
  never raises now — any transport/auth/timeout exception is reported the same way a non-zero
  PowerShell exit would be, so every check function's existing `returncode != 0` handling covers it
  without each of the four needing its own `try`/`except`.
- **Bug 2** (found once `roles` could actually run, with the right password): the check reported a
  hard failure whose only visible "error" was harmless CLIXML progress-stream noise, discarding real,
  valid data. Direct re-testing of the identical command showed `pywinrm`'s `status_code` coming back
  non-zero even though `stdout` held fully valid JSON — `-ErrorAction SilentlyContinue` on service
  names that don't exist (`Get-Service NTDS,DNS,ADWS,W3SVC,MSSQLSERVER`) appears to still influence
  `pywinrm`'s own exit-code determination, with no real error present anywhere in the output. Fixed
  by trusting successfully-parsed JSON `stdout` regardless of `returncode`, falling back to
  `returncode`/`stderr` only when `stdout` is genuinely empty. The identical fix was applied
  proactively to the `virtio` check's own `Get-Service vdservice -ErrorAction SilentlyContinue` call,
  which has the exact same shape and would have hit the same bug the first time that service was ever
  actually absent from a guest.
- **Bug 3**, found in the same direct-debug pass: `ConvertTo-Json` serializes a
  `ServiceControllerStatus` enum as its underlying integer (`4`, not `"Running"`) under Windows
  PowerShell 5.1 — there's no `-EnumsAsStrings` switch before PowerShell 7, and every Server SKU here
  runs Windows PowerShell 5.1 by default. String-comparing the result to `"Running"` would have always
  silently evaluated `False`. Fixed by explicitly stringifying `Status` in the PowerShell script
  itself (`@{N='Status';E={$_.Status.ToString()}}`) before it ever reaches `ConvertTo-Json`, not
  after.

**Re-validated**, per explicit direction, against a genuine build from this project (`win2025app`, a
real Server 2025 IIS/SQL-Server build from 2026-08-26) rather than the sibling project's VM: all four
groups produced correct, differentiated results. `iis`/`sql-server` both passed with real functional
verification (an actual HTTP 200, an actual `SELECT 1` returning `1`); all four `virtio` checks
passed, including `vdservice: Running` this time (this VM did go through this project's own SPICE
injection, unlike the sibling project's); `datadog-agent: not installed` was correctly reported as a
genuine, expected absence — this VM predates Phase 4's tools installer entirely (built 2026-08-26,
shipped 2026-09-03), not a bug in the check.

## E5: packaging, shell completion, retiring `build.sh`/`register-vm.sh`

Shell completion via `argcomplete`, wired as a true optional extra
(`pip install "windows-pipeline[completion]"`) — `cli/main.py` only imports it defensively
(`try`/`except ImportError`), so the CLI behaves identically whether or not it's installed. A
dedicated `_complete_host_id()` completer reads the live state store directly, so tab-completing any
`host_id` argument (`register-vm`/`start`/`stop`/`destroy`/`verify`) offers actually-tracked VM IDs,
not just flag names — verified with a real completion request (`COMP_LINE`/`_ARGCOMPLETE`
simulation against a real state-store entry), not just import-success.

Considered and explicitly rejected: mirroring `../windows11-lab`'s own `install.sh`, which installs
into an isolated `~/.local/share/` location so the original repo clone becomes disposable afterward.
That model doesn't transfer here — `windows-pipeline` is an orchestration layer over
`image-apply/*.sh` and `packer/*.hcl`, which have to live in a specific repo checkout and can't be
relocated the way that tool's own image store can. A plain `pip install -e .` from within the
checkout is the honest install story, documented in `README.md` rather than automated by a script
that would be misleading about what it actually does.

**Retirement.** A full repo-wide reference search (`build.sh`/`register-vm.sh` as literal strings,
every tracked file, `.git` excluded) confirmed zero functional/executable dependents anywhere —
every hit outside the two scripts themselves was a comment, a historical engineering-log entry, or
`README.md`'s own user-facing usage instructions. `build.sh` and `register-vm.sh` were removed
(`git rm`); `README.md`'s usage sections were rewritten for `windows-pipeline` rather than left
pointing at deleted files (see `README.md`'s own "Using windows-pipeline" section). `CLAUDE.md` and
every file under `project_documentation/` were deliberately left with their historical references to
the old scripts unedited — they're a chronological record of what actually happened at the time, not
living documentation, and this project has never rewritten its own history after the fact (see any
prior phase's own log for the same convention).

---

## Status: Phase 5 is done

All seven commands (`create`, `list`, `register-vm`, `start`, `stop`, `destroy`, `verify`) are
implemented and validated against real builds, real libvirt domains, and real WinRM connections — not
dry runs. Three real, non-obvious bugs were found and fixed along the way (the `pywinrm`/venv
resolution failure in E1, `destroy`'s incomplete artifact enumeration in E3, and the two `verify`
bugs — non-zero-exit-despite-valid-output and enum-serialized-as-int — in E4), each root-caused with
direct evidence rather than patched around, consistent with this project's own standing engineering
discipline. `build.sh` and `register-vm.sh` are retired with a confirmed-empty dependent surface.
`windows-pipeline` is now the project's single entry point for its full lifecycle: apply an image,
boot it, register it, start/stop it, verify it's healthy, and tear it down completely.

---

# Post-Phase-5 addition: `check-iso-cache` and pinned install media (2026-12-11)

Commits `774cb91`, `6338b8f`, `01c1942`. Design, source-by-source research and options considered are in
`ISO_CACHE_FRESHNESS_PLAN.md`; usage, status meanings and exit codes are in `README.md`. This entry records
what was found, what was changed and why, and what is still unproven.

## Summary

- Added an eighth command, `windows-pipeline check-iso-cache`: a read-only report on whether cached
  install media is intact, still what the vendor offers, and present where the build scripts look.
- Working out its first report by hand exposed a real fault: the VirtIO ISO that `common.sh` pins had been
  gone from the shared cache since 2026-09-05. Every default `create` would have failed, for all four OSes.
- Moved the media this project depends on out of reach of what deleted it.
- **No build has been run against the new paths.** See "Not verified" below.

## Problem 1: the recorded download link cannot show that media is current

**Assumption going in:** follow each cached ISO's recorded `fwlink` and compare the ETag. Unchanged means
current. The sibling project's `build.sh` works this way.

**What the evidence showed:** the link recorded for Windows 11 (`2334167`) still returns the cached 25H2 file
with an unchanged ETag, yet Microsoft has released 26H2. It did so under a *new* link (`2382600`) and left the
old one in place. An ETag check on the recorded link would report "unchanged" indefinitely.

**Root cause:** for this media the link identifies one release, not "the latest". What moves is the Evaluation
Center download page. `README.md` and `ISO_CACHE_INVENTORY.md` had this backwards, saying the Windows 11 link
had moved on; both are corrected.

**Design consequence:** the checker starts from the download page, finds the link offered now, and compares
that with the cached file. Related traps, each covered by a test:

| Trap | Handling |
|---|---|
| An unknown `fwlink` ID returns HTTP 200 and a Bing page | The final host, content type and filename must all match the expected product |
| Microsoft's ETag looks like a SHA-256 but is not the file's hash | Only ever compared with another ETag |
| The virtio-win redirect downgrades to `http://` | Upgraded to HTTPS |
| A server may ignore a range request and send a whole ISO | Response bodies are capped |

## Problem 2: one status could hide another

VirtIO had two unrelated faults at once (below) while its upstream state was fine. A single
"current/outdated" answer would have lost at least one. The report therefore keeps four independent fields:
`integrity`, `upstream_state`, `freshness` and `pipeline_ref`. Missing evidence gives `UNKNOWN`, never
"current", and `CURRENT_VERIFIED` requires a hash computed in that run to equal the vendor's.

The first implementation repeated the mistake at a smaller scale: its "Next" line suggested one action per
artifact and so showed only one of the two VirtIO faults. It now lists every local fault.

## Problem 3: the pinned VirtIO ISO was missing

**Symptom:** `common.sh` pinned `virtio-win-0.1.285.iso`; the cache held only `virtio-win-0.1.302.iso`, which a
normal user could not read.

**Impact:** `make-bootable.sh` (the three Server builds) and `inject-virtio-spice.sh` (all four OSes) both exit
if the file is missing. This was established by reading the scripts and resolving the path, not from a failed
build. No disk image or state record dated after 2026-09-05 points to a build having hit it.

**Root cause, missing file:** the sibling's `build.sh` (`download_virtio_iso`) runs
`rm -f virtio-win-*.iso*` on the cache's top level after downloading a newer stable release. The 0.1.302 file
was created on 2026-09-05 at 11:09, so that run removed 0.1.285. Each project is reasonable alone. The fault is
in sharing: one treats the cache as "latest only" and the other pins an exact version in it.

**Root cause, unreadable file:** the sibling downloads through `mktemp`, which creates files as mode 0600, and
`mv` keeps that mode. The owner later became `libvirt-qemu`, most likely because libvirt took ownership when a
VM had the ISO attached. That last step is inferred, not confirmed: the libvirt logs need root.

**Options:** restore 0.1.285; move to 0.1.302; or change the sibling's cleanup. Restoring was chosen because it
uses the same drivers as every confirmed build. Moving to 0.1.302 changes boot-critical drivers and needs its
own test builds. The sibling repository was out of scope.

**Fix (`6338b8f`):** a local copy of 0.1.285, whose SHA-256 equals the one in the vendor's RPM header, was
placed in `iso_cache/pinned/` with sidecars, and `VIRTIO_WIN_ISO` now points there. The sibling's patterns match
only the top level. 0.1.302 stays where it is for the sibling, and is now mode 0644.

## Problem 4: the Windows ISOs could be deleted too

The sibling has the same `rm -f` for Windows ISOs: `build.sh:165` for Server 2022 and 2025, and
`build-windows11.sh:97` for Windows 11. Nothing had been lost yet. How easily each is reached differs:

| ISO | When Microsoft changes the file | Other ways to reach the delete |
|---|---|---|
| Windows 11 | Old ISO deleted | A missing sidecar |
| Server 2022 | Download rejected by the pinned checksum first; old ISO kept | A missing sidecar, or a changed checksum pin |
| Server 2025 | Nothing: its checksum is `none`, so upstream is never checked | A missing sidecar |

**Correction:** this entry first said all three were deleted "the same way" as VirtIO. That came from reading the
`rm` lines without the checks that guard them. Running the sibling's own functions in a scratch directory, with a
fake upstream, showed the difference. The pins remain worthwhile. The sibling-side faults found on the way, with
a tested patch, are in its `HANDOFF_ISO_CACHE_SAFETY.md`.

**Fix (`01c1942`):** all three are now read from `pinned/`, as **hard links** to the top-level files.

| Alternative | Why not |
|---|---|
| Move the files | The sibling would no longer find them and would download about 20 GB again |
| Copy the files | Uses about 20 GB more disk for identical data |
| Symbolic links | Would dangle as soon as the sibling deleted the target |

Hard links are safe here because the sibling *replaces* files (`rm`, then `mv`) and never edits them in place;
an in-place edit would change both names. They need both names on one filesystem, and a cache copied without
`rsync -H` or `cp -a` stores the data twice. The Server 2025 and Windows 11 files were also set to 0644, so a
change of owner cannot make them unreadable. Server 2019 and the SPICE installer are not pinned, because no
sibling code deletes them.

Two names for one file would have been listed and hashed twice, so the checker now groups files by device and
inode and reports the name the build scripts use.

## Hazard for a future virtio-win upgrade

`make-bootable.sh` reuses drivers already extracted to `image-apply/output/virtio-drivers/`. All 32 files there
are from 0.1.285. Changing only the pin would produce Server builds with viostor and netkvm from the old
release and vioscsi from the new one, with no error. At the time, the advice was to clear that directory by hand.
**Resolved the same day: see "Follow-up: extracted files are tied to their source ISO" below.**

Comparing the INFs of both releases for `2k19`, `2k22`, `2k25` and `w11`, ignoring copyright and `DriverVer` lines:

| INF | Difference | Effect on `tools/gen-viostor-ddb-reg.py` |
|---|---|---|
| `viostor.inf`, `vioscsi.inf` | None | None |
| `netkvm.inf` | A new `MergeableBuffers` adapter option; the service's `TextModeFlags` registry value is dropped; the RSS and RSC settings only move within the file | None: hardware IDs, start type and load-order group are the same, and the script never writes `TextModeFlags` |

**Correction:** the plan first said the INF changes were the main upgrade risk, because that script hardcodes
values taken from them. That was inferred from the files' hashes differing, before their contents were compared.
It was wrong, and the plan is corrected. The driver binaries did change, so test builds are still required.

## Verification

| Check | Result |
|---|---|
| Automated tests, offline with synthetic media (the repository's first) | 120 passed |
| Eight key rules deliberately broken, one at a time (at `774cb91`) | Each made at least one test fail |
| Two consecutive live runs (at `774cb91`) | Same conclusions; about 20 s and 1.9 MB each |
| Cache before and after the checker ran | Same size, times, mode and owner for every file |
| SHA-256 of all four files in `pinned/` | All match their sidecars |
| Each OS's `viostor.sys` in the pinned ISO | Identical to the copy in the driver cache |
| The sibling's delete step, run on a scratch set of links (Server 2022 and 2025) | Both pinned ISOs still found and readable |
| Paths `common.sh` resolves for all four OSes and VirtIO | All exist and are readable |
| Live report after the changes | Exit 3: updates available, no local faults |

The first WIM scan used `mmap` and showed 695 MB of resident memory. A chunked read replaced it: 44 MB, at the
cost of 1.6 s rather than 0.4 s for all ISOs.

## Not verified

- **No `create` has been run since these changes.** The evidence covers paths, hashes and driver files, not a
  booted VM. The next build of each OS is the real test.
- The failure paths and the `MANUAL_CHECK_REQUIRED` and `UPSTREAM_CHANGED_UNCONFIRMED` results have not
  occurred against live sources. Tests cover them.
- Windows 11 26H2 and virtio-win 0.1.302 are reported as available. Neither has been tried with this pipeline.

## Lessons

- **"Unchanged" and "current" are different claims.** A validator proves the first only.
- **A pinned version needs storage that honours the pin.** A filename in a shared "latest only" cache does not.
- **A differing hash shows that a file changed, not that the change matters.** Compare contents before
  calling something a risk.
- **When one path is exposed, search for the whole pattern.** The first analysis named the Server ISOs and
  missed Windows 11, because that cleanup is in a different sibling script.
- **Finding a destructive line does not show when it runs.** Trace its guards, or run it in a sandbox, before
  describing the risk.

---

# Follow-up: extracted files are tied to their source ISO (2026-12-11)

## Origin

A design review of the sibling's cache handling (its `HANDOFF_ISO_CACHE_SAFETY.md`) raised five findings. Each was
checked against this project:

| Finding | Here |
|---|---|
| A checksum pin is bypassed for cached media | Not applicable: there is no checksum pin. Paths are fixed |
| Media is chosen by file date | Not applicable: paths are fixed |
| Shared media is overwritten by a same-named download | Not applicable: builds never write to the shared cache |
| Derived files have fixed names and do not track their source | **Applies** to files extracted from the ISOs |
| Incomplete files are accepted as complete | **Applies** to the same files |

## Problem

Three places reused extracted files only because they existed:

| Script | Reused | Effect of changing the ISO |
|---|---|---|
| `apply-image.sh` | `wim-cache/<os>/install.wim` | The old Windows image was applied |
| `make-bootable.sh` | `virtio-drivers/<os>/` | Old viostor and netkvm, with vioscsi from the new release |
| `build-iso-noprompt.sh` | `extracted/` and `win11-noprompt.iso` | The old Windows 11 image was installed |

Windows 11 had a further gap: `create windows11` never ran `build-iso-noprompt.sh`, only checked that its output
existed. Changing the pin would have had no effect even if that script had been correct.

A sandbox run also showed that an `install.wim` left by an interrupted extraction was used by the next build.

**No build is known to have been affected.** The cached image for all four OSes, the image inside the patched
Windows 11 ISO, and all 32 driver files were identical to the contents of the current ISOs.

**Correction:** this log and earlier advice treated "run a build" as the test of the pinned ISOs. Because of this
reuse, a Server build would not have read the pinned Windows ISO at all.

## Fix

`extract_cached` in `lib/common.sh` is now used by all three scripts:

- It hashes the source ISO and compares that with the hash stored beside the extracted files. Hashing takes 0.5 to 5
  seconds per ISO on this host, so names, sizes and dates are not used as substitutes.
- It extracts into a `.partial` directory, stamps it, and then renames it. A directory with a matching stamp is
  therefore complete.
- `require_files` checks that each expected file arrived, because `7z` exits 0 when a requested file is not in the
  archive.

`build-iso-noprompt.sh` gives its output ISO the same treatment, and `windows11-setup-install.sh` now runs it on every
build. `inject-virtio-spice.sh` also reused a small per-build ISO if it existed. It is now always rebuilt.

Files extracted before this change have no stamp, so **each is extracted once more on its next use**. That was preferred
to adopting them by hand, and makes the next build a real test of the pinned media.

## Verification

| Check | Result |
|---|---|
| New tests, with stand-ins for `7z`, `xorriso` and `sudo` | 8 pass; all 8 fail against the previous scripts |
| Full suite | 128 passed |
| Real ISOs and tools, in a scratch copy: Server 2022 image and all four driver sets | Identical to the existing files |
| The same: patched Windows 11 ISO | Same size, file list and boot entries as the existing one; 22 s to build, 4 s to reuse |
| Shared ISO cache | Unchanged |

**Full build:** `windows-pipeline create server2022` then completed in about 22 minutes
(`win2022prod-20261211-1019-ea300c54`). It re-extracted the Windows image and drivers, and both stamps match the
pinned ISOs. The VM was registered and started, and `windows-pipeline verify` passed for WinRM, OS, hostname, IIS
(HTTP 200), disk, NIC, display and the five tools installed. This is also the first build to read media from
`pinned/`. Two checks failed, neither caused by this change:

- `datadog-agent`: left out on purpose, because no `DD_API_KEY` was set.
- `vdservice_running`: an older fault, recorded in the next section.

## Not verified

- No Server 2019, Server 2025 or Windows 11 build has been run since this change. The Servers share the code tested
  above. Windows 11 uses `build-iso-noprompt.sh`, which was run with real media but not followed by an install.
- `image-apply/experiments/build-iso-noprompt-server2025.sh` has the old reuse pattern and was left alone. It is not
  part of any build.

---

# Bug fix: `destroy --purge-disk` left the VM in the list (2026-12-11)

**Symptom:** destroying a Server 2022 test VM removed the VM and all its files, but it stayed in
`windows-pipeline list`.

**Root cause:** the list of files to delete held both `packer/output/<host_id>/` and the final qcow2 inside it. The
directory was deleted first, then deleting the qcow2 raised `FileNotFoundError`, before the step that removes the state
record. This applies to every server VM made by `create`. A second run could not recover: with no domain and no files
left, it reported "nothing to do" and kept the record.

**Fix:** paths inside an already listed directory are skipped, and a record with neither a domain nor files is now
removed. If an unregistered VM still has a disk, the record is kept and the message points to `--purge-disk`.

**Verification:** `tests/test_destroy.py` covers the purge, recovery, the kept disk, a declined prompt, and that another
VM's files are untouched. libvirt is replaced by a stand-in; the fixed command has not been run on a real VM.

---

# Open finding: the SPICE agent does not stay running (2026-12-11)

**Status: fixed and confirmed on Server 2022 (2026-12-11). Server 2019, Server 2025 and Windows 11 not yet built with the fix.**

## Symptom

`windows-pipeline verify` reports `vdservice -> Stopped`, although the build reported "vdservice Running - all
confirmed". Seen on:

| VM | When |
|---|---|
| `win2022prod-20261211-1019-ea300c54` (Server 2022) | 2026-12-11, minutes after being built |
| `win2025app` (Server 2025) | 2026-10-05, in its saved verify result |

Features that depend on the agent, such as clipboard sharing and automatic screen resizing, should not work. Disk,
network, display and remote access are unaffected.

## Diagnosis (from the Server 2022 VM)

1. The virtio-serial device (`VEN_1AF4&DEV_1043`), which carries the agent's channel, has **no driver**: problem code
   28. The balloon device (`DEV_1045`) has the same problem.
2. With no channel, the agent process exits. `vdservice.log` shows about ten restarts, three seconds apart, then
   "Agent restarted too many times" and a normal stop. It takes about 35 seconds.
3. `setupapi.dev.log` shows why the driver is missing. `spice-guest-tools` tried to install its own copy, and Windows
   refused it:

   ```
   Failed to import driver packages under '...\drivers\vioserial\2k16\amd64\vioser.inf'. Error = 0xe0000242
   The publisher of an Authenticode(tm) signed catalog has not yet been established as trusted.
   ```

**Root cause:** the driver's signature is valid, but its publisher (Red Hat, Inc.) is not in the machine's trusted
publishers. Windows would normally ask the user, and a silent install cannot. The installer still reports success.
Its Balloon, viostor, vioscsi, NetKVM and viorng drivers were refused in the same way. Storage, network and display
work because the pipeline installs those drivers itself.

## Why the build does not catch it

`inject-virtio-spice.sh` starts `vdservice` if it is stopped, waits three seconds and checks it. The service always
looks healthy for about 35 seconds before giving up, so **this check passes whether or not the agent works**. The
script's comment calls the stopped service a harmless start-order race. On this evidence that explanation is wrong, or
at least incomplete. Earlier "vdservice Running" results in these logs, including the one for `win2025app` in E4,
should not be taken as proof that the agent worked.

## Not caused by the extracted-files change

The SPICE delivery ISO holds the same installer, byte for byte, as in the August and September builds. The
installation and check steps were not changed, and `win2025app` shows the same symptom from before this work.

## Experiments on Server 2022 (2026-12-11)

A fresh build (`win2022prod-20261211-1109-05efb0f3`, made with the unchanged code) had the fault. Every test ran on a throwaway qcow2 overlay of its
disk with the build's own Stage 2 devices, and every boot ended in a graceful shutdown. The base disk was checked
unchanged afterwards. Only one thing was changed at a time.

| Test | Serial device | `vdservice` | `vdagent.exe` |
|---|---|---|---|
| Unchanged boot | code 28, no driver | Running, then Stopped by 44 s | never present |
| `Start-Service vdservice`, as the build does | code 28 | Running for ~40 s, then Stopped | never present |
| `pnputil /add-driver vioser.inf /install` only (pinned 0.1.285, `2k22`) | OK, `VirtioSerial` | Running | present in session 1 |
| Reboot after that, no other help | OK | Running for the whole 107 s watched | present |
| Driver added with **no** serial device attached, then booted with one | OK | Running | present |
| Same disk, serial controller behind a `pcie-root-port` (as libvirt places it), so it appears as `DEV_1043`, an ID this disk had never seen | OK | Running | present |

What a SPICE client sees was tested with a headless `spice-client-glib` client (no window and no host clipboard
involved), with the guest signed in:

| | Unfixed disk | Fixed disk |
|---|---|---|
| Main channel `agent-connected` | False | True |
| Resize request to 1280x800 | stays 1024x768 | becomes 1280x800 (QMP `screendump`) |
| Guest `Set-Clipboard`, read by the client | nothing | `guest-to-host-1147` |
| Client offers text, guest `Get-Clipboard` | (not reachable) | `host-to-guest-4711` |

Conclusions:

1. **The missing `vioser` driver is the whole cause on Server 2022.** Nothing else was changed.
2. **Staging the driver in Stage 1 is enough.** The device does not need to be present, and Stage 1 does not need
   Stage 2's serial topology: `vioser.inf` lists both `DEV_1003` and `DEV_1043`, and Windows bound the staged driver to
   both automatically. This corrects the earlier suggestion, which assumed Finding 3A-3 applied.
3. **`vdservice` being Running is not a health signal.** It reads Running for about 40 s while it restarts an agent that
   cannot open its channel. A `vdagent.exe` process in the console session, or the serial device's status being OK, is
   a reliable signal and is available as soon as WinRM answers.
4. **"Desktop: Winlogon" in `vdagent.log` is normal** until someone signs in; the agent connects regardless.

## Fix (2026-12-11)

1. **Stage 1** (`inject-virtio-spice.sh`): `pnputil /add-driver <virtio-win>:\vioserial\<subfolder>\amd64\vioser.inf
   /install`, before `spice-guest-tools`. No serial device is added to Stage 1.
2. **Stage 2**: the old start-and-wait-3-seconds check and its "start-order race" comment are gone. The check now
   requires a present virtio-serial device (`DEV_1003` or `DEV_1043`) with status OK and a `vdagent` process, retrying
   every 3 s for up to 60 s.
3. **`windows-pipeline verify`**: `vdservice_running` is replaced by `virtio_serial_ok` and `spice_agent_running`
   (`tests/test_verify_virtio.py`).

WinRM payload sizes after the change, measured from the script itself for each OS: Stage 1 about 6,230 encoded
characters (Windows 11: 6,640) and Stage 2 about 7,130, against the 7,800 budget. Stage 2 has little room left.

## Verification of the fix

| Check | Result |
|---|---|
| Unit tests | 137 pass, 4 new |
| New Stage 2 check and `verify` on an overlay of an unfixed build | both fail: "virtio-serial device not Status:OK", `vdagent` absent |
| Same overlay after staging `vioser` and rebooting | both pass; the check passes within 9 s |
| Full build, `windows-pipeline create server2022` (`win2022prod-20261211-1218-2a437704`) | "vioser staged"; Stage 2 "virtio-serial OK, vdagent running - all confirmed"; completed |
| `register-vm`, `start`, `verify` | every check passes except `datadog-agent`, left out on purpose (no `DD_API_KEY`) |
| Headless SPICE client on libvirt's port | `agent-connected` True; a resize request changed the screen from 1024x768 to 1280x800 |

Clipboard copying was not repeated on the built VM: it waits at the sign-in screen, and copying needs a signed-in
session. Both directions were shown on the overlay in the experiments above, with the same driver.

## Still to check

- Server 2019, Server 2025 and Windows 11 have not been built with the fix. They run the same code, and the pinned
  ISO has `vioserial` for each (`2k19` is identical to `2k22`; `2k25` is identical to `w11`).
- VMs built before the fix, such as `win2025app`, still have the fault. Running `pnputil /add-driver ... vioser.inf
  /install` on them is enough, as the experiments show.
- Whether the refused Balloon and viorng drivers matter. Nothing in this project is known to need them.
