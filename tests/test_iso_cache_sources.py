import pytest

from tests.conftest import make_rpm
from windows_pipeline.iso_cache import evaluate as E
from windows_pipeline.iso_cache import sources as S

MS, GO, DL = "www.microsoft.com", "go.microsoft.com", S.MS_DOWNLOAD_HOST
BIG = 5_000_000_000
W11_25H2 = "26200.6584.250915-1905.25h2_ge_release_svc_refresh_CLIENTENTERPRISEEVAL_OEMRET_x64FRE_en-us.iso"
W11_26H2 = "26300.9457.260913-1737.26h2_ge_release_svc_refresh_CLIENTENTERPRISEEVAL_OEMRET_x64FRE_en-us.iso"
WS2025 = "26100.32230.260111-0550.lt_release_svc_refresh_SERVER_EVAL_x64FRE_en-us.iso"


def anchor(link, label):
    return f'<a class="x" aria-label="{label}" href="https://go.microsoft.com/fwlink/?linkid={link}&amp;culture=en-us">'


def landing(internet, product, *anchors):
    internet.routes[(MS, f"/en-us/evalcenter/download-{product}")] = {
        "body": ("<html>" + "".join(anchors)).encode(), "headers": {"Content-Type": "text/html"}}


def offer(internet, link, filename, size=BIG, etag="E", host=DL, kind="application/octet-stream"):
    internet.redirect(GO, f"/fwlink/?linkid={link}&culture=en-us", f"https://{host}/d/{filename}")
    internet.routes[(host, f"/d/{filename}")] = {
        "size": size, "headers": {"ETag": f'"{etag}"', "Content-Type": kind}}


def resolve(internet, artifact):
    return S.resolve(S.ARTIFACTS[artifact], internet.client())


EN = "Download Windows 11 Enterprise ISO 64-bit (en-US)"


def test_windows11_picks_enterprise_en_us_from_a_realistic_page(internet):
    landing(internet, "windows-11-enterprise",
            anchor(1, EN), anchor(2, "Download Windows 11 Enterprise ISO LTSC 64-bit (en-US)"),
            anchor(3, "Download Windows 11 Enterprise ISO 64-bit (en-GB)"), '<a href="/privacy">')
    offer(internet, 1, W11_26H2)
    found = resolve(internet, "windows11")
    assert (found.state, found.version, found.release) == (E.REACHABLE, (26300, 9457), "26H2")
    assert not any("linkid=2" in r[2] or "linkid=3" in r[2] for r in internet.requests)


@pytest.mark.parametrize("filename", [
    W11_26H2.replace("en-us", "en-gb"), W11_26H2.replace("x64FRE", "A64FRE"),
    "26100.1742.240906-0331.ge_release_svc_refresh_CLIENT_LTSC_EVAL_x64FRE_en-us.iso",
    "26300.1.260913-1737.26h2_ge_release_svc_refresh_CLIENTCONSUMER_RET_x64FRE_en-us.iso", WS2025,
])
def test_wrong_media_behind_a_correct_label(internet, filename):
    landing(internet, "windows-11-enterprise", anchor(1, EN))
    offer(internet, 1, filename)
    assert resolve(internet, "windows11").state == E.UNEXPECTED_RESPONSE


def test_wrong_server_generation(internet):
    landing(internet, "windows-server-2022", anchor(1, "Download Windows Server 2022 ISO 64-bit (en-US)"))
    offer(internet, 1, WS2025)
    assert resolve(internet, "server2022").state == E.UNEXPECTED_RESPONSE


def test_generic_filename_has_no_version(internet):
    landing(internet, "windows-server-2022", anchor(1, "Download Windows Server 2022 ISO 64-bit (en-US)"))
    offer(internet, 1, "SERVER_EVAL_x64FRE_en-us.iso")
    found = resolve(internet, "server2022")
    assert found.state == E.REACHABLE and found.version is None


def test_changed_page_layout_asks_for_a_manual_check(internet):
    landing(internet, "windows-11-enterprise", "<button>Download</button>")
    assert resolve(internet, "windows11").state == E.MANUAL_ONLY


def test_registration_form(internet):
    landing(internet, "windows-server-2019", anchor(1, "Download Windows Server 2019 ISO 64-bit (en-US)"))
    internet.redirect(GO, "/fwlink/?linkid=1&culture=en-us", "https://info.microsoft.com/form.html")
    found = resolve(internet, "server2019")
    assert found.state == E.MANUAL_ONLY and "form" in found.detail
    assert not any(r[1] == "info.microsoft.com" for r in internet.requests)


def test_unknown_fwlink_goes_to_bing(internet):
    landing(internet, "windows-11-enterprise", anchor(1, EN))
    internet.redirect(GO, "/fwlink/?linkid=1&culture=en-us", "https://www.bing.com/?ref=go")
    assert resolve(internet, "windows11").state == E.UNEXPECTED_RESPONSE


@pytest.mark.parametrize("extra", [{"kind": "text/html"}, {"size": 1234}])
def test_error_page_or_tiny_file_with_http_200(internet, extra):
    landing(internet, "windows-11-enterprise", anchor(1, EN))
    offer(internet, 1, W11_26H2, **extra)
    assert resolve(internet, "windows11").state == E.UNEXPECTED_RESPONSE


@pytest.mark.parametrize("code", [403, 404, 429, 500])
def test_landing_page_down(internet, code):
    internet.routes[(MS, "/en-us/evalcenter/download-windows-server-2025")] = {"status": code}
    assert resolve(internet, "server2025").state == E.UNAVAILABLE


def hash_page(internet, release, digest="C" * 64):
    internet.redirect("aka.ms", "/VerifyWindowsISO", "https://support.microsoft.com/hashes")
    internet.routes[("support.microsoft.com", "/hashes")] = {"body": (
        f"<h2>Windows 11 Enterprise, version {release} Evaluation hash values</h2><table>"
        f"<tr><td>Enterprise Eval x64 Eval EN-GB DVD9</td><td>(SHA256) {'D' * 64}</td></tr>"
        f"<tr><td>Enterprise Eval x64 Eval EN-US DVD9</td><td>(SHA256) {digest}</td></tr></table>"
    ).encode()}


def test_published_hash_is_used_only_for_the_same_release(internet):
    landing(internet, "windows-11-enterprise", anchor(1, EN))
    offer(internet, 1, W11_26H2)
    hash_page(internet, "26H2")
    assert resolve(internet, "windows11").vendor_sha256 == "c" * 64
    hash_page(internet, "25H2")
    found = resolve(internet, "windows11")
    assert found.vendor_sha256 is None and "no published hash" in found.limitations[0]


# --- VirtIO ---

ISO = "virtio-win-0.1.302.iso"
BASE = "/groups/virt/virtio-win/direct-downloads"


def virtio(internet, name=ISO, rpm=None):
    folder = f"{BASE}/archive-virtio/virtio-win-0.1.302-1"
    internet.redirect("fedorapeople.org", f"{BASE}/stable-virtio/virtio-win.iso",
                      f"http://fedorapeople.org{folder}/{name}")
    internet.routes[("fedorapeople.org", f"{folder}/{name}")] = {"size": 877373440}
    if rpm is not None:
        internet.routes[("fedorapeople.org", f"{folder}/virtio-win-0.1.302-1.noarch.rpm")] = rpm


def test_virtio_reads_vendor_hash_and_never_asks_about_latest(internet):
    virtio(internet, rpm={"body": make_rpm({"other": "", ISO: "e" * 64}) + b"payload" * 1000})
    found = resolve(internet, "virtio")
    assert (found.version, found.vendor_sha256) == ((0, 1, 302), "e" * 64)
    assert not any("latest-virtio" in r[2] for r in internet.requests)


@pytest.mark.parametrize("rpm", [
    None, {"body": b"<html>" * 100}, {"body": make_rpm({ISO: "e" * 32}, algo=1)},
    {"body": make_rpm({ISO: "e" * 64})[:150]}, {"body": b"x" * 10**6, "honour_range": False},
])
def test_virtio_without_a_usable_rpm(internet, rpm):
    virtio(internet, rpm=rpm)
    found = resolve(internet, "virtio")
    assert found.state == E.REACHABLE and found.vendor_sha256 is None
    assert "unavailable" in found.limitations[0]


def test_virtio_stable_link_to_something_else(internet):
    virtio(internet, name="virtio-win-nightly.iso")
    assert resolve(internet, "virtio").state == E.UNEXPECTED_RESPONSE


# --- SPICE ---

def spice(internet, versioned_etag="S"):
    internet.routes[("www.spice-space.org", "/download/windows/spice-guest-tools/")] = {
        "body": b'<a href="spice-guest-tools-0.9/"><a href="spice-guest-tools-0.141/"><a href="spice-guest-tools-0.74-src/">'}
    for path, etag in (("spice-guest-tools-latest.exe", "S"),
                       ("spice-guest-tools-0.141/spice-guest-tools-0.141.exe", versioned_etag)):
        internet.routes[("www.spice-space.org", f"/download/windows/spice-guest-tools/{path}")] = {
            "size": 10_136_459, "headers": {"ETag": f'"{etag}"'}}


def test_spice_release_number(internet):
    spice(internet)
    assert resolve(internet, "spice").version == (0, 141)
    spice(internet, versioned_etag="different")
    found = resolve(internet, "spice")
    assert found.version is None and any("not the same file" in x for x in found.limitations)
