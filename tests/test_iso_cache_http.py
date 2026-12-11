import ssl

import pytest

from windows_pipeline.iso_cache import http as H

HOSTS = {"a.test", "b.test"}


def test_redirect_chain_is_recorded_and_http_is_upgraded(internet):
    internet.redirect("a.test", "/1", "http://b.test/2")
    internet.redirect("b.test", "/2", "/3", status=301)
    internet.routes[("b.test", "/3")] = {"body": b"ok", "headers": {"ETag": '"x"'}}
    response = internet.client().head("https://a.test/1", HOSTS)
    assert response.url == "https://b.test/3"
    assert response.redirects == ["https://a.test/1", "https://b.test/2"]
    assert response.headers["etag"] == '"x"'


@pytest.mark.parametrize("target", [
    "https://evil.test/x", "ftp://a.test/x", "https://user@a.test/x", "https://a.test:8443/x",
])
def test_unsafe_redirects_are_refused(internet, target):
    internet.redirect("a.test", "/1", target)
    with pytest.raises(H.UnexpectedResponse):
        internet.client().head("https://a.test/1", HOSTS)
    assert len(internet.requests) == 1


def test_redirect_loop(internet):
    internet.redirect("a.test", "/1", "/1")
    with pytest.raises(H.UnexpectedResponse, match="redirects"):
        internet.client().head("https://a.test/1", HOSTS)


@pytest.mark.parametrize("code", [405, 501])
def test_head_refused_falls_back_to_one_byte_range(internet, code):
    def route(handler):
        if handler.command == "HEAD":
            return internet.respond(handler, status=code)
        return internet.respond(handler, body=b"x" * 5000)

    internet.routes[("a.test", "/f")] = route
    client = internet.client()
    assert client.head("https://a.test/f", HOSTS).size == 5000
    assert client.bytes_received == 0


@pytest.mark.parametrize("code, attempts", [(400, 1), (403, 1), (404, 1), (429, 3), (500, 3), (503, 3)])
def test_error_statuses(internet, code, attempts):
    internet.routes[("a.test", "/f")] = {"status": code}
    with pytest.raises(H.SourceUnavailable, match=str(code)):
        internet.client().head("https://a.test/f", HOSTS)
    assert len(internet.requests) == attempts


def test_retry_after_is_honoured_and_long_waits_give_up(internet):
    waits = []
    internet.routes[("a.test", "/f")] = [
        {"status": 429, "headers": {"Retry-After": "7"}}, {"body": b"ok"}]
    internet.client(sleep=waits.append).head("https://a.test/f", HOSTS)
    assert waits == [7]
    internet.routes[("a.test", "/g")] = {"status": 429, "headers": {"Retry-After": "3600"}}
    with pytest.raises(H.SourceUnavailable):
        internet.client(sleep=waits.append).head("https://a.test/g", HOSTS)
    assert waits == [7]


def test_body_cap_is_enforced(internet):
    internet.routes[("a.test", "/big")] = {"body": b"x" * 100_000}
    client = internet.client()
    with pytest.raises(H.UnexpectedResponse, match="larger"):
        client.get("https://a.test/big", HOSTS, 1000)
    assert client.bytes_received == 1001


def test_ignored_range_never_downloads_the_file(internet):
    internet.routes[("a.test", "/iso")] = {"body": b"x" * 5_000_000, "honour_range": False}
    client = internet.client()
    with pytest.raises(H.UnexpectedResponse, match="ignored the range"):
        client.get_range("https://a.test/iso", HOSTS, 0, 1000)
    assert client.bytes_received == 0


@pytest.mark.parametrize("error, attempts", [
    (OSError("name lookup failed"), 3), (TimeoutError("timed out"), 3),
    (ssl.SSLCertVerificationError("bad certificate"), 1),
])
def test_connection_failures(error, attempts):
    calls = []

    class Broken:
        def request(self, *args, **kwargs):
            calls.append(1)
            raise error

        def close(self):
            pass

    with pytest.raises(H.SourceUnavailable):
        H.HttpClient(connect=lambda host: Broken(), sleep=lambda s: None).head("https://a.test/", HOSTS)
    assert len(calls) == attempts


def test_real_connections_verify_certificates():
    context = H._tls_connect("a.test")._context
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
