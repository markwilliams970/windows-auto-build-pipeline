"""The artifacts this project caches, and how to ask each vendor what is current.

Where a cached file lives is NOT recorded here: common.sh owns that. This holds
only what is written down nowhere else - landing pages, allowed hosts, and the
filename patterns that tell the right media from the wrong edition or language.

Adding an artifact: add an Artifact to ARTIFACTS, with a resolver that returns
an Upstream. A resolver may raise SourceUnavailable or UnexpectedResponse;
resolve() converts both, so one vendor's failure cannot affect another's.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Callable, Optional
from urllib.parse import parse_qs, urljoin, urlsplit

from windows_pipeline.iso_cache import evaluate as E
from windows_pipeline.iso_cache.http import HttpClient, SourceUnavailable, UnexpectedResponse
from windows_pipeline.iso_cache.local import LocalFile

MB = 1024 * 1024
MAX_PAGE = 5 * MB
MAX_CANDIDATE_LINKS = 4
SAMPLE_BYTES = 64 * 1024
RPM_HEADER_BYTES = 512 * 1024
SMALL_FILE_BYTES = 20 * MB

MS_PAGE_HOSTS = {"www.microsoft.com"}
MS_DOWNLOAD_HOST = "software-static.download.prss.microsoft.com"
MS_LINK_HOSTS = {"go.microsoft.com", "aka.ms", MS_DOWNLOAD_HOST}
MS_FORM_HOSTS = {"info.microsoft.com"}
MS_HASH_URL = "https://aka.ms/VerifyWindowsISO"
MS_HASH_HOSTS = {"aka.ms", "support.microsoft.com"}
VIRTIO_HOSTS = {"fedorapeople.org"}
VIRTIO_STABLE = (
    "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/virtio-win.iso"
)
SPICE_HOSTS = {"www.spice-space.org"}
SPICE_DIR = "https://www.spice-space.org/download/windows/spice-guest-tools/"
SPICE_LATEST = SPICE_DIR + "spice-guest-tools-latest.exe"


@dataclass(frozen=True)
class Artifact:
    id: str
    title: str
    cache_pattern: str  # matched against the cached filename
    resolver: Callable[["Artifact", HttpClient], E.Upstream]
    landing_url: str
    hosts: frozenset
    min_size: int
    # Windows media only:
    upstream_pattern: str = ""
    build: Optional[int] = None  # servicing branch; None where feature releases change it
    edition: str = ""
    publishes_hashes: bool = False

    @property
    def is_windows(self) -> bool:
        return bool(self.edition)

    def matches(self, filename: str) -> bool:
        return re.fullmatch(self.cache_pattern, filename, re.I) is not None


# --- Microsoft Evaluation Center ------------------------------------------------------------


class _LinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            attrs = dict(attrs)
            if attrs.get("href"):
                self.links.append((attrs["href"], attrs.get("aria-label") or ""))


def find_iso_links(page: str) -> list[str]:
    """en-US ISO fwlinks from a landing page, in page order and without repeats.

    Labels only narrow the choice. They are not reliable enough to decide it
    (the Server 2025 page calls released media "Preview"), so every candidate's
    resolved filename is checked afterwards.
    """
    parser = _LinkParser()
    parser.feed(page)
    links = []
    for href, label in parser.links:
        if urlsplit(href).hostname != "go.microsoft.com":
            continue
        if re.search(r"\bISO\b.*\(en-US\)", label, re.I) and not re.search(r"LTSC|VHD", label, re.I):
            if href not in links:
                links.append(href)
    return links


def windows_version(filename: str) -> Optional[tuple]:
    match = re.match(r"(\d{5})\.(\d+)\.\d{6}-\d{4}\.", filename)
    return (int(match.group(1)), int(match.group(2))) if match else None


def link_id(url: str) -> Optional[str]:
    query = {k.lower(): v for k, v in parse_qs(urlsplit(url).query).items()}
    return query.get("linkid", [None])[0]


def _binary_filename(response, min_size: int) -> str:
    """Filename of a response that really is a large binary, or raise."""
    kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind.startswith("text/"):
        raise UnexpectedResponse(f"got {kind} instead of a file", response.url)
    if response.size is None or response.size < min_size:
        raise UnexpectedResponse(f"implausible size {response.size}", response.url)
    return urlsplit(response.url).path.rsplit("/", 1)[-1]


def _published_windows_hash(client: HttpClient, release: str) -> Optional[str]:
    """SHA-256 for the en-US x64 Enterprise Evaluation ISO of one release, or None."""
    page = client.get(MS_HASH_URL, MS_HASH_HOSTS, MAX_PAGE).body.decode("utf-8", "replace")
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))
    match = re.search(
        rf"version {re.escape(release)} Evaluation hash values"
        r"(?:(?!hash values).)*?Enterprise Eval x64 Eval EN-US DVD\d*\W+(?:SHA256)?\W*([0-9A-F]{64})\b",
        text,
        re.I,
    )
    return match.group(1).lower() if match else None


def resolve_evalcenter(artifact: Artifact, client: HttpClient) -> E.Upstream:
    page = client.get(artifact.landing_url, MS_PAGE_HOSTS, MAX_PAGE)
    links = find_iso_links(page.body.decode("utf-8", "replace"))
    if not links:
        return E.Upstream(
            E.MANUAL_ONLY, "the download page no longer lists a recognisable en-US ISO link"
        )
    offers, problems, form = [], [], False
    for link in links[:MAX_CANDIDATE_LINKS]:
        try:
            response = client.head(link, MS_LINK_HOSTS)
            filename = _binary_filename(response, artifact.min_size)
        except UnexpectedResponse as exc:
            form = form or urlsplit(exc.url).hostname in MS_FORM_HOSTS
            problems.append(str(exc))
            continue
        version = windows_version(filename)
        if not re.search(artifact.upstream_pattern, filename, re.I) or (
            artifact.build and version and version[0] != artifact.build
        ):
            problems.append(f"link resolves to different media: {filename}")
            continue
        release = re.search(r"\.(\d\dh\d)_", filename, re.I)
        offers.append(
            E.Upstream(
                E.REACHABLE,
                source_url=link,
                resolved_url=response.url,
                filename=filename,
                version=version,
                release=release.group(1).upper() if release else None,
                size=response.size,
                etag=_etag(response),
                last_modified=response.headers.get("last-modified"),
                redirects=response.redirects,
            )
        )
    if not offers:
        if form:
            return E.Upstream(E.MANUAL_ONLY, "the download now requires Microsoft's registration form")
        raise UnexpectedResponse("; ".join(problems) or "no usable link")
    if len({o.resolved_url for o in offers}) > 1 and not all(o.version for o in offers):
        raise UnexpectedResponse("several different ISOs offered, and their order is unclear")
    upstream = max(offers, key=lambda o: o.version or ())
    if artifact.publishes_hashes and upstream.release:
        try:
            upstream.vendor_sha256 = _published_windows_hash(client, upstream.release)
            upstream.vendor_sha256_source = MS_HASH_URL
        except (SourceUnavailable, UnexpectedResponse) as exc:
            upstream.limitations.append(f"Microsoft's hash page could not be read: {exc}")
        if not upstream.vendor_sha256:
            upstream.limitations.append(f"no published hash found for {upstream.release}")
    else:
        upstream.limitations.append("Microsoft publishes no hash for this ISO that we know of")
    return upstream


def _etag(response) -> Optional[str]:
    """Strong ETags without quotes, as the sidecars record them; weak ones keep W/."""
    value = response.headers.get("etag")
    return value.strip('"') if value else None


# --- VirtIO ---------------------------------------------------------------------------------


def rpm_file_sha256(data: bytes, filename: str) -> Optional[str]:
    """SHA-256 of one packaged file, read from the start of an RPM.

    The vendor publishes no checksum for the ISO itself, but the RPM that ships
    it lists one per file. Raises ValueError if this is not a usable RPM header.
    """
    BASENAMES, DIGESTS, DIGEST_ALGO, SHA256 = 1117, 1035, 5011, 8

    def header(offset):
        if data[offset : offset + 3] != b"\x8e\xad\xe8":
            raise ValueError("not an RPM header")
        count, store_size = struct.unpack_from(">II", data, offset + 8)
        store = offset + 16 + 16 * count
        if store + store_size > len(data):
            raise ValueError("RPM header larger than the part downloaded")
        tags = {}
        for i in range(count):
            tag, _type, position, items = struct.unpack_from(">IIII", data, offset + 16 + 16 * i)
            tags[tag] = (store + position, items)
        return tags, store + store_size

    try:
        _signature, end = header(96)
        tags, end = header((end + 7) // 8 * 8)
        if struct.unpack_from(">I", data, tags[DIGEST_ALGO][0])[0] != SHA256:
            raise ValueError("RPM digests are not SHA-256")

        def strings(tag):
            position, items = tags[tag]
            values = data[position:end].split(b"\0", items)[:items]
            if len(values) != items:
                raise ValueError("truncated RPM string array")
            return [v.decode("utf-8", "replace") for v in values]

        digest = dict(zip(strings(BASENAMES), strings(DIGESTS))).get(filename)
    except (struct.error, KeyError) as exc:
        raise ValueError(f"malformed RPM header: {exc!r}") from exc
    return digest.lower() if digest and re.fullmatch(r"[0-9a-fA-F]{64}", digest) else None


def resolve_virtio(artifact: Artifact, client: HttpClient) -> E.Upstream:
    response = client.head(VIRTIO_STABLE, VIRTIO_HOSTS)
    filename = _binary_filename(response, artifact.min_size)
    version = dotted_version(filename)
    if not artifact.matches(filename) or not version:
        raise UnexpectedResponse(f"stable link resolves to {filename}", response.url)
    upstream = E.Upstream(
        E.REACHABLE,
        source_url=VIRTIO_STABLE,
        resolved_url=response.url,
        filename=filename,
        version=version,
        size=response.size,
        etag=_etag(response),
        last_modified=response.headers.get("last-modified"),
        redirects=response.redirects,
    )
    release_dir = response.url.rsplit("/", 1)[0]
    rpm_url = f"{release_dir}/{release_dir.rsplit('/', 1)[-1]}.noarch.rpm"
    try:
        head = client.get_range(rpm_url, VIRTIO_HOSTS, 0, RPM_HEADER_BYTES)
        upstream.vendor_sha256 = rpm_file_sha256(head, filename)
        upstream.vendor_sha256_source = rpm_url
        upstream.limitations.append("the vendor's RPM is unsigned; its hash is trusted through HTTPS only")
    except (SourceUnavailable, UnexpectedResponse, ValueError) as exc:
        upstream.limitations.append(f"vendor SHA-256 unavailable: {exc}")
    return upstream


def dotted_version(filename: str) -> Optional[tuple]:
    match = re.search(r"-(\d+(?:\.\d+)+)\.(?:iso|exe)$", filename)
    return tuple(int(n) for n in match.group(1).split(".")) if match else None


# --- SPICE ----------------------------------------------------------------------------------


def resolve_spice(artifact: Artifact, client: HttpClient) -> E.Upstream:
    latest = client.head(SPICE_LATEST, SPICE_HOSTS)
    _binary_filename(latest, artifact.min_size)
    upstream = E.Upstream(
        E.REACHABLE,
        source_url=SPICE_LATEST,
        resolved_url=latest.url,
        filename="spice-guest-tools-latest.exe",
        size=latest.size,
        etag=_etag(latest),
        last_modified=latest.headers.get("last-modified"),
        redirects=latest.redirects,
        limitations=["the installer carries no version of its own; files are compared by content"],
    )
    # Name the rolling file by finding the versioned release it is a copy of.
    try:
        listing = client.get(SPICE_DIR, SPICE_HOSTS, MAX_PAGE).body.decode("utf-8", "replace")
        releases = {
            tuple(int(n) for n in v.split("."))
            for v in re.findall(r'href="spice-guest-tools-(\d+(?:\.\d+)+)/"', listing)
        }
        if releases:
            newest = E.version_text(max(releases))
            name = f"spice-guest-tools-{newest}.exe"
            versioned = client.head(
                urljoin(SPICE_DIR, f"spice-guest-tools-{newest}/{name}"), SPICE_HOSTS
            )
            if versioned.size == latest.size and _etag(versioned) == upstream.etag:
                upstream.version = max(releases)
                upstream.filename = name
            else:
                upstream.limitations.append(f"'latest' is not the same file as release {newest}")
    except (SourceUnavailable, UnexpectedResponse) as exc:
        upstream.limitations.append(f"release number could not be determined: {exc}")
    return upstream


# --- shared ---------------------------------------------------------------------------------


def resolve(artifact: Artifact, client: HttpClient) -> E.Upstream:
    try:
        upstream = artifact.resolver(artifact, client)
    except SourceUnavailable as exc:
        upstream = E.Upstream(E.UNAVAILABLE, str(exc))
    except UnexpectedResponse as exc:
        upstream = E.Upstream(E.UNEXPECTED_RESPONSE, str(exc))
    upstream.landing_url = artifact.landing_url
    return upstream


def local_version(artifact: Artifact, local: LocalFile) -> Optional[tuple]:
    if artifact.is_windows:
        return local.version  # from inside the ISO, never from its filename
    return dotted_version(local.path.name) if local.path else None


def identity_problem(artifact: Artifact, local: LocalFile) -> Optional[str]:
    """Why a cached file is not what its name implies, if that can be shown."""
    if artifact.is_windows:
        if local.version is None:
            return "could not read a Windows build from the cached ISO"
        if artifact.edition not in local.editions:
            return f"cached ISO holds {', '.join(local.editions)}, not {artifact.edition}"
        if (local.arch, local.language) != ("x64", "en-US"):
            return f"cached ISO is {local.arch} {local.language}, not x64 en-US"
        if artifact.build and local.version[0] != artifact.build:
            return f"cached ISO is build {local.version[0]}, not {artifact.build}"
    elif artifact.id == "virtio" and local.volume_id:
        if f"{local.volume_id}.iso" != local.path.name:
            return f"file is named {local.path.name}, but its volume label is {local.volume_id}"
    return None


def compare_samples(client: HttpClient, upstream: E.Upstream, local: LocalFile, hosts) -> bool:
    """Compare six small ranges of the cached file with the vendor's copy."""
    last = max(local.size - SAMPLE_BYTES, 0)
    offsets = {0, local.wim_offset or 0, last, *(local.size * i // 4 for i in (1, 2, 3))}
    with open(local.path, "rb") as fh:
        for offset in sorted(min(o, last) for o in offsets):
            fh.seek(offset)
            mine = fh.read(SAMPLE_BYTES)
            if client.get_range(upstream.resolved_url, hosts, offset, len(mine)) != mine:
                return False
    return True


def _windows(id_, title, cache_prefix, product, pattern, build, edition, **extra) -> Artifact:
    return Artifact(
        id=id_,
        title=title,
        cache_pattern=cache_prefix + r"-.*\.iso",
        resolver=resolve_evalcenter,
        landing_url=f"https://www.microsoft.com/en-us/evalcenter/download-{product}",
        hosts=frozenset(MS_LINK_HOSTS),
        min_size=2000 * MB,
        upstream_pattern=pattern,
        build=build,
        edition=edition,
        **extra,
    )


_SERVER = r"(?:^|_)SERVER_EVAL_x64FRE_en-us\.iso$"
_CLIENT = r"_CLIENTENTERPRISEEVAL(?:_OEMRET)?_x64FRE_en-us\.iso$"

ARTIFACTS = {
    a.id: a
    for a in (
        _windows("server2019", "Windows Server 2019", "2019", "windows-server-2019",
                 _SERVER, 17763, "ServerStandardEval"),
        _windows("server2022", "Windows Server 2022", "2022", "windows-server-2022",
                 _SERVER, 20348, "ServerStandardEval"),
        _windows("server2025", "Windows Server 2025", "2025", "windows-server-2025",
                 _SERVER, 26100, "ServerStandardEval"),
        _windows("windows11", "Windows 11 Enterprise", "win11ent", "windows-11-enterprise",
                 _CLIENT, None, "EnterpriseEval", publishes_hashes=True),
        Artifact("virtio", "VirtIO drivers (stable)", r"virtio-win-\d+(\.\d+)+\.iso",
                 resolve_virtio, VIRTIO_STABLE, frozenset(VIRTIO_HOSTS), 100 * MB),
        Artifact("spice", "SPICE guest tools", r"spice-guest-tools-.*\.exe",
                 resolve_spice, SPICE_DIR, frozenset(SPICE_HOSTS), 1 * MB),
    )
}
