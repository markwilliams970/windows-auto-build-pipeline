"""Fixtures: a tiny fake cache, a fake internet on loopback, and no real network."""

import hashlib
import http.client
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from windows_pipeline.iso_cache.http import HttpClient

SECTOR = 2048


@pytest.fixture(autouse=True)
def no_real_network(monkeypatch):
    """Anything but loopback fails the test, including a name lookup."""
    real_connect = socket.socket.connect

    def connect(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1"):
            raise AssertionError(f"test tried to reach {address}")
        return real_connect(self, address)

    real_lookup = socket.getaddrinfo

    def lookup(host, *args, **kwargs):
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise AssertionError(f"test tried to resolve {host}")
        return real_lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.delenv("ISO_CACHE_DIR", raising=False)
    monkeypatch.delenv("VIRTIO_WIN_ISO", raising=False)


class FakeInternet:
    """Routes are keyed (host, path-with-query) -> dict or callable(handler)."""

    def __init__(self):
        self.routes = {}
        self.requests = []
        internet = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _serve(self):
                host = self.headers["Host"].split(":")[0]
                internet.requests.append((self.command, host, self.path, dict(self.headers)))
                route = internet.routes.get((host, self.path), {"status": 404})
                if isinstance(route, list):
                    route = route.pop(0) if len(route) > 1 else route[0]
                if callable(route):
                    return route(self)
                internet.respond(self, **route)

            do_GET = do_HEAD = _serve

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    @staticmethod
    def respond(handler, status=200, body=b"", headers=None, honour_range=True, size=None):
        """size advertises a Content-Length without needing a body that large."""
        headers = dict(headers or {})
        wanted = handler.headers.get("Range")
        total = size if size is not None else len(body)
        if status == 200 and wanted and honour_range:
            first, last = wanted.split("=")[1].split("-")
            first, last = int(first), min(int(last), total - 1)
            body = body[first : last + 1]
            status = 206
            headers["Content-Range"] = f"bytes {first}-{last}/{total}"
            total = last - first + 1
        handler.send_response(status)
        for key, value in headers.items():
            handler.send_header(key, value)
        handler.send_header("Content-Length", str(total))
        handler.end_headers()
        if handler.command == "GET":
            try:
                handler.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def redirect(self, host, path, location, status=302):
        self.routes[(host, path)] = {"status": status, "headers": {"Location": location}}

    def client(self, **kwargs):
        port = self.server.server_address[1]

        class Loopback(http.client.HTTPConnection):
            def connect(self):
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)

        kwargs.setdefault("sleep", lambda seconds: None)
        return HttpClient(connect=Loopback, **kwargs)


@pytest.fixture
def internet():
    fake = FakeInternet()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


def make_wim(build=20348, revision=587, editions=("ServerStandardEval",), arch=9, language="en-US"):
    images = "".join(
        f'<IMAGE INDEX="{i}"><WINDOWS><ARCH>{arch}</ARCH><EDITIONID>{e}</EDITIONID>'
        f"<LANGUAGES><LANGUAGE>{language}</LANGUAGE></LANGUAGES><VERSION><MAJOR>10</MAJOR>"
        f"<BUILD>{build}</BUILD><SPBUILD>{revision}</SPBUILD></VERSION></WINDOWS></IMAGE>"
        for i, e in enumerate(editions, 1)
    )
    xml = b"\xff\xfe" + f"<WIM>{images}</WIM>".encode("utf-16-le")
    header = bytearray(208)
    header[:8] = b"MSWIM\0\0\0"
    struct.pack_into("<QQQ", header, 72, len(xml) | (2 << 56), 208, len(xml))
    return bytes(header) + xml


def make_iso(*payloads, volume_id="TEST", filler=b"\x00"):
    """Just enough ISO 9660 to carry a volume descriptor and sector-aligned payloads."""
    body = b""
    for payload in payloads:
        body += payload + bytes(-len(payload) % SECTOR)
    body += filler * (4 * 65536)  # enough that the sampled ranges are distinct
    blocks = 17 + len(body) // SECTOR
    pvd = bytearray(SECTOR)
    pvd[0:6] = b"\x01CD001"
    pvd[40:72] = volume_id.encode().ljust(32)
    struct.pack_into("<I", pvd, 80, blocks)
    return bytes(16 * SECTOR) + bytes(pvd) + body


def boot_wim():
    return make_wim(editions=("WindowsPE",))


def make_rpm(files, algo=8):
    """RPM lead + empty signature header + main header with per-file digests."""

    def header(tags):
        index, store = b"", b""
        for tag, kind, count, data in tags:
            store += bytes(-len(store) % 4)
            index += struct.pack(">IIII", tag, kind, len(store), count)
            store += data
        return b"\x8e\xad\xe8\x01" + bytes(4) + struct.pack(">II", len(tags), len(store)) + index + store

    names = b"".join(n.encode() + b"\0" for n in files)
    digests = b"".join(d.encode() + b"\0" for d in files.values())
    signature = header([(1000, 4, 1, struct.pack(">I", 0))])
    out = bytes(96) + signature
    out += bytes(-len(out) % 8)
    return out + header([
        (1117, 8, len(files), names), (1035, 8, len(files), digests),
        (5011, 4, 1, struct.pack(">I", algo)),
    ])


def put(directory, name, content, meta="", sha=None):
    path = directory / name
    path.write_bytes(content)
    digest = sha or hashlib.sha256(content).hexdigest()
    (directory / f"{name}.sha256").write_text(f"{digest}  {name}\n")
    (directory / f"{name}.meta").write_text(meta)
    return path
