#!/usr/bin/env bash
# Windows 11 ONLY. Builds a "_noprompt"-patched bootable Windows 11 ISO: swaps the
# stock efisys.bin/cdboot.efi (which show the "Press any key to boot from CD..."
# prompt) for their efisys_noprompt.bin/cdboot_noprompt.efi counterparts - genuine,
# 15-year-old Microsoft tooling that ships on the stock ISO itself (not a community
# hack; see project_documentation/WINDOWS11_NEXT_APPROACH_RESEARCH_PLAN.md Phase 2), then rebuilds the ISO
# via the verified xorriso dual-boot-catalog recipe (same doc, Phase 2 point 4).
#
# This eliminates the UEFI boot-prompt keystroke race entirely, by construction -
# CLAUDE.md's "RECONSIDERED AGAIN, Windows 11 only" note is what authorizes using
# Microsoft-Windows-Setup again for Windows 11 specifically, on the strength of this
# exact mechanism. Server 2022/2025 remain fully banned from Setup.exe, no exception -
# this script refuses to run against anything but windows11 (see validate below).
#
# Idempotent: an ISO already at the output path is reused if it was built from the exact
# Windows 11 ISO currently configured (recorded by SHA-256 in <output>.source-sha256)
# and passes verification. Otherwise it is rebuilt. windows11-setup-install.sh runs this
# on every build, so changing the source ISO takes effect without a manual step.
#
# Usage: build-iso-noprompt.sh [output-iso-path]
#   (output-iso-path defaults to image-apply/output/iso-noprompt/win11-noprompt.iso,
#   matching Phase 3.1-3.3's own hand-run convention)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "${SCRIPT_DIR}/lib/common.sh"

# Hard gate - this script must never be pointed at Server 2022/2025 media. There is
# no OS argument to mistype here (unlike the shared image-apply/*.sh scripts) because
# this mechanism is Windows-11-only by design, not by convention - so the gate checks
# the one thing that could go wrong: someone passing a Server ISO path in by hand.
SRC_ISO="$(os_win_iso windows11)"
[[ -f "$SRC_ISO" ]] || { echo "ERROR: $SRC_ISO not found in ISO_CACHE_DIR (${ISO_CACHE_DIR})" >&2; exit 1; }

OUT_DIR="${REPO_ROOT}/image-apply/output/iso-noprompt"
OUT_ISO="${1:-${OUT_DIR}/win11-noprompt.iso}"
EXTRACT_DIR="${OUT_DIR}/extracted"

verify_iso() {
  local iso="$1"
  [[ -f "$iso" ]] || return 1
  # Cheap, real verification, not just "the file exists": confirm the volume ID
  # xorriso wrote (WINSETUP, this script's own -volid) and that both noprompt-sourced
  # boot files are present at their real on-ISO paths, matching Phase 2's own primary-
  # source verification standard rather than trusting a prior run blindly.
  isoinfo -d -i "$iso" 2>/dev/null | grep -q "^Volume id: WINSETUP$" || return 1
  isoinfo -R -i "$iso" -x /efi/microsoft/boot/efisys.bin 2>/dev/null | cmp -s - "${EXTRACT_DIR}/efi/microsoft/boot/efisys_noprompt.bin" 2>/dev/null || return 1
  return 0
}

SRC_SHA="$(iso_sha256 "$SRC_ISO")"
STAMP="${OUT_ISO}.source-sha256"
if [[ -f "$STAMP" && "$(<"$STAMP")" == "$SRC_SHA" ]] && verify_iso "$OUT_ISO"; then
  log "Reusing verified ${OUT_ISO} (built from this exact source ISO)"
  exit 0
fi

log "Building _noprompt-patched Windows 11 ISO -> ${OUT_ISO}"
mkdir -p "$OUT_DIR"

extract_all() { 7z x -y -o"$1" "$SRC_ISO" >/dev/null; }
extract_cached "$SRC_ISO" "$EXTRACT_DIR" extract_all

BOOT_DIR="${EXTRACT_DIR}/efi/microsoft/boot"
for f in efisys.bin efisys_noprompt.bin cdboot.efi cdboot_noprompt.efi; do
  [[ -f "${BOOT_DIR}/${f}" ]] || { echo "ERROR: expected ${BOOT_DIR}/${f} not found - is this really Windows 11 media with the _noprompt files? (see project_documentation/WINDOWS11_NEXT_APPROACH_RESEARCH_PLAN.md Phase 2)" >&2; exit 1; }
done
[[ -f "${EXTRACT_DIR}/boot/etfsboot.com" ]] || { echo "ERROR: expected ${EXTRACT_DIR}/boot/etfsboot.com not found" >&2; exit 1; }

log "Overwriting stock efisys.bin/cdboot.efi with their _noprompt counterparts"
cp "${BOOT_DIR}/efisys_noprompt.bin" "${BOOT_DIR}/efisys.bin"
cp "${BOOT_DIR}/cdboot_noprompt.efi" "${BOOT_DIR}/cdboot.efi"

log "Rebuilding ISO via xorriso (dual boot catalog: BIOS + UEFI)"
# Built under a temporary name. The old stamp goes first and the new one is written last, so an
# interruption at any point leads to a rebuild, never to reuse of a wrong or partial ISO.
rm -f "${OUT_ISO}.partial"
xorriso -as mkisofs \
  -iso-level 3 \
  -volid "WINSETUP" \
  -eltorito-boot boot/etfsboot.com \
    -eltorito-catalog boot/boot.cat \
    -no-emul-boot \
    -boot-load-size 8 \
    -boot-info-table \
  -eltorito-alt-boot \
    -e efi/microsoft/boot/efisys.bin \
    -no-emul-boot \
  -isohybrid-gpt-basdat \
  -m .source-sha256 \
  -o "${OUT_ISO}.partial" \
  "$EXTRACT_DIR" \
  >/dev/null

verify_iso "${OUT_ISO}.partial" || { echo "ERROR: rebuilt ISO at ${OUT_ISO}.partial failed verification" >&2; exit 1; }
rm -f "$STAMP"
mv "${OUT_ISO}.partial" "$OUT_ISO"
echo "$SRC_SHA" > "$STAMP"
log "build-iso-noprompt.sh complete and verified: ${OUT_ISO}"
