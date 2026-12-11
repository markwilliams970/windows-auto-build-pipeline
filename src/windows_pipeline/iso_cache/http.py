"""Bounded HTTP for the freshness check.

Standard library only. urllib and requests follow redirects by themselves, and
this needs to inspect every hop: the VirtIO download redirects to plain http://,
and an unknown Microsoft fwlink redirects to bing.com with HTTP 200.

Guarantees: HTTPS with certificate verification, an explicit host allowlist per
request, capped redirects and retries, and no body read past its cap - so a
server that ignores Range cannot send a multi-gigabyte ISO.
"""

from __future__ import annotations

import http.client
import re
import ssl
import time
from dataclasses import dataclass, field
from typing import Callable, Optional
from urllib.parse import urljoin, urlsplit

TIMEOUT_SECONDS = 30
MAX_REDIRECTS = 8
RETRIES = 2
MAX_RETRY_DELAY = 20
USER_AGENT = "windows-pipeline-iso-cache-check/1.0"


class SourceUnavailable(Exception):
    """The source could not be reached, or refused to answer."""


class UnexpectedResponse(Exception):
    """The source answered, but not with what was asked for."""

    def __init__(self, message: str, url: str = ""):
        super().__init__(message)
        self.url = url


@dataclass
class Response:
    status: int
    url: str
    headers: dict
    body: bytes = b""
    redirects: list = field(default_factory=list)

    @property
    def size(self) -> Optional[int]:
        """Full size of the resource, whether or not this was a range request."""
        match = re.fullmatch(r"bytes \d+-\d+/(\d+)", self.headers.get("content-range", ""))
        value = match.group(1) if match else self.headers.get("content-length", "")
        return int(value) if value.isdigit() else None


def _tls_connect(host: str) -> http.client.HTTPConnection:
    return http.client.HTTPSConnection(
        host, timeout=TIMEOUT_SECONDS, context=ssl.create_default_context()
    )


class HttpClient:
    def __init__(
        self,
        connect: Callable[[str], http.client.HTTPConnection] = _tls_connect,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._connect = connect
        self._sleep = sleep
        self.bytes_received = 0

    def head(self, url: str, hosts: set) -> Response:
        """Metadata only. Falls back to a one-byte range where HEAD is refused."""
        response = self._follow("HEAD", url, hosts, {}, 0)
        if response.status in (405, 501):
            response = self._follow("GET", url, hosts, {"Range": "bytes=0-0"}, 0)
        self._require_ok(response)
        return response

    def get(self, url: str, hosts: set, max_bytes: int) -> Response:
        response = self._follow("GET", url, hosts, {}, max_bytes)
        self._require_ok(response)
        if len(response.body) > max_bytes:
            raise UnexpectedResponse(f"response larger than {max_bytes} bytes", response.url)
        return response

    def get_range(self, url: str, hosts: set, start: int, length: int) -> bytes:
        wanted = f"bytes={start}-{start + length - 1}"
        response = self._follow("GET", url, hosts, {"Range": wanted}, length)
        self._require_ok(response)
        if response.status != 206 or not response.headers.get("content-range", "").startswith(
            f"bytes {start}-"
        ):
            raise UnexpectedResponse("server ignored the range request", response.url)
        return response.body[:length]

    @staticmethod
    def _require_ok(response: Response) -> None:
        if response.status not in (200, 206):
            raise SourceUnavailable(f"HTTP {response.status} from {response.url}")

    def _follow(self, method, url, hosts, headers, max_bytes) -> Response:
        redirects = []
        for _ in range(MAX_REDIRECTS + 1):
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or parts.username or parts.port:
                raise UnexpectedResponse(f"refusing to follow {url}", url)
            if parts.hostname not in hosts:
                raise UnexpectedResponse(f"redirected to unexpected host {parts.hostname}", url)
            url = parts._replace(scheme="https", fragment="").geturl()
            response = self._with_retries(method, url, headers, max_bytes)
            response.redirects = list(redirects)
            location = response.headers.get("location")
            if response.status not in (301, 302, 303, 307, 308) or not location:
                return response
            redirects.append(url)
            url = urljoin(url, location)
        raise UnexpectedResponse(f"more than {MAX_REDIRECTS} redirects", url)

    def _with_retries(self, method, url, headers, max_bytes) -> Response:
        for attempt in range(RETRIES + 1):
            delay = 2**attempt
            try:
                response = self._once(method, url, headers, max_bytes)
            except ssl.SSLCertVerificationError as exc:
                raise SourceUnavailable(f"certificate check failed for {url}: {exc}") from exc
            except (OSError, http.client.HTTPException) as exc:
                failure = f"{type(exc).__name__}: {exc} ({url})"
            else:
                if response.status != 429 and response.status < 500 or response.status == 501:
                    return response
                failure = f"HTTP {response.status} from {url}"
                retry_after = response.headers.get("retry-after", "")
                if retry_after.isdigit():
                    delay = int(retry_after)
            if attempt == RETRIES or delay > MAX_RETRY_DELAY:
                break  # asked to wait longer than we are willing to: give up, do not hammer
            self._sleep(delay)
        raise SourceUnavailable(failure)

    def _once(self, method, url, headers, max_bytes) -> Response:
        parts = urlsplit(url)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        connection = self._connect(parts.hostname)
        try:
            connection.request(
                method,
                target,
                headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity", **headers},
            )
            raw = connection.getresponse()
            body = b""
            ranged_ok = "Range" not in headers or raw.status == 206
            if method == "GET" and raw.status in (200, 206) and ranged_ok and max_bytes:
                body = raw.read(max_bytes + 1)
                self.bytes_received += len(body)
            return Response(raw.status, url, {k.lower(): v for k, v in raw.getheaders()}, body)
        finally:
            connection.close()  # never drain: anything past the cap is dropped here
