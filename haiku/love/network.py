import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urljoin, urlsplit

import httpx2

from haiku.love.app import origin

MAX_BODY = 1024 * 1024
REDIRECTS = 5
TEXT = re.compile(
    r"text/|application/(json|xml|javascript|ecmascript)|application/[a-z0-9.+-]*\+(json|xml)",
    re.IGNORECASE,
)

Resolver = Callable[[str, int], Awaitable[str]]


class Refused(PermissionError):
    """A fetch the app's grants or the network policy do not allow."""


class Failed(ConnectionError):
    """A fetch that did not come back with a text body."""


async def resolve(host: str, port: int) -> str:
    """The address a connection to the host goes to."""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            host, port, type=socket.SOCK_STREAM
        )
    except OSError as error:
        raise Failed(f"{host} could not be resolved") from error
    return str(infos[0][4][0])


def public(address: str) -> bool:
    """Whether the address is on the public internet: not loopback, private, link-local, shared (CGNAT, tailnets), reserved or multicast."""
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def fetch_text(
    url: str,
    origins: list[str],
    allow: list[str],
    *,
    resolve: Resolver = resolve,
    timeout: float = 9.0,
) -> str:
    """GET a text body from one of the `origins`, under the network policy.

    The name is resolved once and the connection made to that address, which
    must be public unless `allow` names the host. Each redirect is checked the
    same way. Each request has a client of its own: no cookie, no pooled
    connection and no proxy carries over.
    """
    async with asyncio.timeout(timeout):
        for _ in range(REDIRECTS + 1):
            request = await _checked(url, origins, allow, resolve)
            async with httpx2.AsyncClient(
                follow_redirects=False, trust_env=False, timeout=None
            ) as client:
                try:
                    response = await client.send(request, stream=True)
                    try:
                        if not response.is_redirect:
                            return await _text(url, response)
                        location = response.headers["location"]
                    finally:
                        await response.aclose()
                except httpx2.HTTPError as error:
                    raise Failed(f"{url} could not be reached: {error}") from error
            url = urljoin(url, location)
    raise Failed(f"{url}: more than {REDIRECTS} redirects")


async def _checked(
    url: str, origins: list[str], allow: list[str], resolve: Resolver
) -> httpx2.Request:
    """The GET of `url` at its checked address, or Refused."""
    found = origin(url)
    if found is None or found not in origins:
        raise Refused(f"{url}: not an origin the app is granted")
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = parts.port or {"http": 80, "https": 443}[parts.scheme]
    address = await resolve(host, port)
    if host not in allow and not public(address):
        raise Refused(f"{url}: {host} is not a public address")
    at = f"[{address}]" if ":" in address else address
    return httpx2.Request(
        "GET",
        parts._replace(netloc=f"{at}:{port}").geturl(),
        headers={"host": parts.netloc},
        extensions={"sni_hostname": host},
    )


async def _text(url: str, response: httpx2.Response) -> str:
    if not response.is_success:
        raise Failed(f"{url}: {response.status_code} {response.reason_phrase}")
    kind = response.headers.get("content-type", "")
    if not TEXT.match(kind):
        raise Failed(f"{url}: {kind or 'no content type'} is not text")
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body += chunk
        if len(body) > MAX_BODY:
            raise Failed(f"{url}: the body is over {MAX_BODY} bytes")
    try:
        return body.decode(response.charset_encoding or "utf-8", errors="replace")
    except LookupError:
        return body.decode("utf-8", errors="replace")
