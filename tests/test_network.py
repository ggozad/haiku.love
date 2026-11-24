import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any

import pytest

from haiku.love.network import (
    MAX_BODY,
    REDIRECTS,
    Failed,
    Refused,
    fetch_text,
    public,
    resolve,
)

# Each path's status, headers and body.
ROUTES: dict[str, tuple[int, dict[str, str], bytes]] = {
    "/text": (200, {"content-type": "text/plain; charset=utf-8"}, "héllo".encode()),
    "/json": (200, {"content-type": "application/json"}, b'{"rate": 1.1}'),
    "/latin": (
        200,
        {"content-type": "text/plain; charset=latin-1"},
        "é".encode("latin-1"),
    ),
    "/odd": (200, {"content-type": "text/plain; charset=nonsense"}, b"plain"),
    "/image": (200, {"content-type": "image/png"}, b"\x89PNG"),
    "/untyped": (200, {}, b"x"),
    "/missing": (404, {"content-type": "text/plain"}, b"no"),
    "/big": (200, {"content-type": "text/plain"}, b"x" * (MAX_BODY + 1)),
    "/host": (200, {"content-type": "text/plain"}, b""),
}


@pytest.fixture
def server() -> Iterator[tuple[int, list[dict[str, str]]]]:
    """A server on 127.0.0.1 answering ROUTES and redirects, and the headers of each request it saw."""
    seen: list[dict[str, str]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append({**self.headers, "port": str(self.client_address[1])})
            if self.path in ("/cookie", "/cookie-then-redirect"):
                self.send_response(302 if "redirect" in self.path else 200)
                self.send_header("set-cookie", "secret=1; Path=/")
                self.send_header("location", "/cookie")
                self.send_header("content-type", "text/plain")
                self.send_header("content-length", "0")
                self.end_headers()
                return
            if self.path == "/short":
                self.send_response(200)
                self.send_header("content-type", "text/plain")
                self.send_header("content-length", "100")
                self.end_headers()
                self.wfile.write(b"cut")
                self.wfile.flush()
                self.connection.close()
                return
            if self.path.startswith("/redirect/"):
                self.send_response(302)
                self.send_header("location", self.path.removeprefix("/redirect/"))
                self.end_headers()
                return
            if self.path == "/loop":
                self.send_response(302)
                self.send_header("location", "/loop")
                self.end_headers()
                return
            if self.path == "/slow":
                time.sleep(0.5)
            status, headers, body = ROUTES.get(self.path, ROUTES["/host"])
            if self.path == "/host":
                body = self.headers["host"].encode()
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as httpd:
        Thread(target=httpd.serve_forever, daemon=True).start()
        yield httpd.server_address[1], seen
        httpd.shutdown()


def resolving(names: dict[str, str]):
    async def fake(host: str, port: int) -> str:
        return names[host]

    return fake


async def fetched(
    url: str,
    origins: list[str],
    allow: list[str] = [],
    names: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> str:
    return await fetch_text(
        url,
        origins,
        allow,
        resolve=resolving(names or {"127.0.0.1": "127.0.0.1"}),
        timeout=timeout,
    )


async def test_a_text_body_is_returned_in_its_charset(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, _ = server
    here = f"http://127.0.0.1:{port}"

    for path, body in [
        ("/text", "héllo"),
        ("/json", '{"rate": 1.1}'),
        ("/latin", "é"),
        ("/odd", "plain"),
    ]:
        assert await fetched(here + path, [here], ["127.0.0.1"]) == body


async def test_the_connection_goes_to_the_checked_address_under_the_names_host(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, _ = server
    here = f"http://api.example:{port}"

    host = await fetched(
        f"{here}/host", [here], ["api.example"], {"api.example": "127.0.0.1"}
    )

    assert host == f"api.example:{port}"


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.5",
        "192.168.1.1",
        "169.254.169.254",
        "100.101.1.2",
        "224.0.0.1",
        "::1",
        "fd00::1",
        "::ffff:10.0.0.1",
        "0.0.0.0",
    ],
)
def test_an_address_that_is_not_public_is_refused(address: str) -> None:
    assert not public(address)


@pytest.mark.parametrize(
    "address", ["93.184.215.14", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"]
)
def test_a_public_address_is_taken(address: str) -> None:
    assert public(address)


@pytest.mark.parametrize(
    "url, names",
    [
        ("http://127.0.0.1:{port}/text", {"127.0.0.1": "127.0.0.1"}),
        ("http://internal.example:{port}/text", {"internal.example": "10.0.0.1"}),
        ("http://box.example:{port}/text", {"box.example": "100.64.0.7"}),
    ],
    ids=["loopback", "a name resolving to a private address", "tailnet"],
)
async def test_the_policy_refuses_what_is_not_public(
    server: tuple[int, list[dict[str, str]]],
    url: str,
    names: dict[str, str],
) -> None:
    port, seen = server
    url = url.format(port=port)
    origin = url.rsplit("/", 1)[0]

    with pytest.raises(Refused, match="is not a public address"):
        await fetched(url, [origin], [], names)
    assert seen == []


async def test_a_redirect_is_checked_as_the_first_request_was(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, seen = server
    public_origin = f"http://api.example:{port}"
    internal = f"http://internal.example:{port}"
    names = {"api.example": "127.0.0.1", "internal.example": "10.0.0.1"}

    with pytest.raises(Refused, match="internal.example is not a public address"):
        await fetched(
            f"{public_origin}/redirect/{internal}/text",
            [public_origin, internal],
            ["api.example"],
            names,
        )
    assert len(seen) == 1


async def test_a_redirect_to_an_origin_not_granted_is_refused(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, _ = server
    here = f"http://127.0.0.1:{port}"

    with pytest.raises(Refused, match="not an origin the app is granted"):
        await fetched(f"{here}/redirect/http://other.example/x", [here], ["127.0.0.1"])


async def test_a_relative_redirect_is_followed(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, _ = server
    here = f"http://127.0.0.1:{port}"

    assert await fetched(f"{here}/redirect//text", [here], ["127.0.0.1"]) == "héllo"


async def test_too_many_redirects_fail(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, seen = server
    here = f"http://127.0.0.1:{port}"

    with pytest.raises(Failed, match=f"more than {REDIRECTS} redirects"):
        await fetched(f"{here}/loop", [here], ["127.0.0.1"])
    assert len(seen) == REDIRECTS + 1


@pytest.mark.parametrize(
    "path, message",
    [
        ("/missing", "404 Not Found"),
        ("/image", "image/png is not text"),
        ("/untyped", "no content type is not text"),
        ("/big", f"the body is over {MAX_BODY} bytes"),
    ],
)
async def test_a_failed_response_is_an_error(
    server: tuple[int, list[dict[str, str]]],
    path: str,
    message: str,
) -> None:
    port, _ = server
    here = f"http://127.0.0.1:{port}"

    with pytest.raises(Failed, match=message):
        await fetched(here + path, [here], ["127.0.0.1"])


async def test_a_url_outside_the_origins_is_refused_before_resolving() -> None:
    for url in ["https://other.example/x", "ftp://a.example/x", "not a url"]:
        with pytest.raises(Refused):
            await fetched(url, ["https://a.example"], [], {})


async def test_a_server_that_does_not_answer_fails() -> None:
    here = "http://127.0.0.1:9"

    with pytest.raises(Failed, match="could not be reached"):
        await fetched(f"{here}/x", [here], ["127.0.0.1"])


async def test_a_slow_server_times_out(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, _ = server
    here = f"http://127.0.0.1:{port}"

    with pytest.raises(TimeoutError):
        await fetched(f"{here}/slow", [here], ["127.0.0.1"], timeout=0.1)


async def test_resolve_gives_an_address_for_a_name() -> None:
    assert await resolve("localhost", 80) in ("127.0.0.1", "::1")


async def test_a_name_that_does_not_resolve_fails() -> None:
    with pytest.raises(Failed, match="could not be resolved"):
        await resolve("nothing.invalid", 80)


def test_refused_and_failed_are_the_python_exceptions_a_handler_sees() -> None:
    assert issubclass(Refused, PermissionError)
    assert issubclass(Failed, ConnectionError)


async def test_no_cookie_carries_over_to_a_later_request(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, seen = server
    here = f"http://127.0.0.1:{port}"

    await fetched(f"{here}/cookie", [here], ["127.0.0.1"])
    await fetched(f"{here}/cookie-then-redirect", [here], ["127.0.0.1"])

    assert [request.get("Cookie") for request in seen] == [None, None, None]


async def test_each_request_has_a_connection_of_its_own(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, seen = server
    here = f"http://127.0.0.1:{port}"

    await fetched(f"{here}/redirect//text", [here], ["127.0.0.1"])

    assert len({request["port"] for request in seen}) == 2


async def test_a_body_cut_short_fails(
    server: tuple[int, list[dict[str, str]]],
) -> None:
    port, _ = server
    here = f"http://127.0.0.1:{port}"

    with pytest.raises(Failed, match="could not be reached"):
        await fetched(f"{here}/short", [here], ["127.0.0.1"])
