"""Fetching a page the household asked for, and nothing else.

``fetch`` downloads one page politely and defensively: only from the hosts the
caller allows, only at public internet addresses (so a pasted address can
never reach another machine on the home network), obeying robots.txt, and
limiting time, size and redirects.

The address check is best effort: the name is resolved once here and again
when the connection is made. That is acceptable for a household app, but it
is not a hardened defence against a hostile DNS server.
"""

import dataclasses
import ipaddress
import socket
import urllib.parse
import urllib.robotparser
from collections.abc import Callable, Collection
from typing import NamedTuple

import httpx

USER_AGENT = "diary-app"
_ROBOTS_AGENT = "diary-app"
_TIMEOUT_SECONDS = 10.0
_MAX_BYTES = 2 * 1024 * 1024
_MAX_REDIRECTS = 3
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

Resolver = Callable[[str], list[str]]


class FetchError(Exception):
    """Raised with a message fit to show the user when a fetch fails."""


@dataclasses.dataclass(frozen=True)
class Page:
    """A downloaded page.

    Attributes:
        url: Where it was found, after any redirects.
        text: The decoded body.
    """

    url: str
    text: str


class _Reply(NamedTuple):
    """What one request returned: status, headers and the decoded body."""

    status_code: int
    headers: httpx.Headers
    text: str


@dataclasses.dataclass(frozen=True)
class _Guard:
    """Which sites may be fetched, and how host names are resolved."""

    resolve: Resolver
    allowed_hosts: Collection[str]


def fetch(
    url: str,
    client: httpx.Client,
    allowed_hosts: Collection[str],
    resolve: Resolver | None = None,
) -> Page:
    """Downloads one page.

    Args:
        url: An ``http`` or ``https`` address on one of ``allowed_hosts``.
        client: HTTP client to use; tests pass one with a mock transport.
        allowed_hosts: Host names that may be contacted, also for redirects
            and robots.txt.
        resolve: Turns a host name into IP addresses. Defaults to the
            system resolver.

    Returns:
        The page.

    Raises:
        FetchError: If the address is not allowed, the site's robots.txt
            forbids it, or the page can't be fetched.
    """
    guard = _Guard(resolve or _system_resolve, allowed_hosts)
    reply, final_url = _request(url.strip(), client, guard, robots=True)
    if reply.status_code != httpx.codes.OK:
        msg = f"The site answered with an error ({reply.status_code})."
        raise FetchError(msg)
    return Page(final_url, reply.text)


def _request(
    url: str,
    client: httpx.Client,
    guard: _Guard,
    *,
    robots: bool,
) -> tuple[_Reply, str]:
    """GETs a URL, re-checking every redirect hop; returns reply and URL."""
    for _ in range(_MAX_REDIRECTS + 1):
        _check_address(url, guard)
        url = _canonical_url(url)
        if robots:
            _check_robots(url, client, guard)
        reply = _get_once(url, client)
        if reply.status_code not in _REDIRECT_STATUSES:
            return reply, url
        location = reply.headers.get("location")
        if not location:
            break
        url = urllib.parse.urljoin(url, location)
    msg = "That address redirects too many times."
    raise FetchError(msg)


def _canonical_url(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    if parts.fragment:
        msg = "Use a web address without a #fragment."
        raise FetchError(msg)
    if parts.username or parts.password:
        msg = "Use a web address without login details."
        raise FetchError(msg)
    host = parts.hostname
    if not host:
        msg = "Use a web address starting http:// or https://."
        raise FetchError(msg)
    netloc = host
    if parts.port is not None:
        netloc = f"{host}:{parts.port}"
    path = parts.path or "/"
    return urllib.parse.urlunsplit(
        (parts.scheme, netloc, path, parts.query, "")
    )


def _check_address(url: str, guard: _Guard) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        msg = "Use a web address starting http:// or https://."
        raise FetchError(msg)
    host = parts.hostname
    if host not in guard.allowed_hosts or parts.username or parts.password:
        sites = ", ".join(sorted(guard.allowed_hosts))
        msg = f"That site isn't supported. Supported: {sites}."
        raise FetchError(msg)
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        addresses = guard.resolve(host)
    if not addresses:
        msg = "That web address could not be found."
        raise FetchError(msg)
    if not all(_is_public(address) for address in addresses):
        msg = "That address is on a private network, so it isn't allowed."
        raise FetchError(msg)


def _is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def _system_resolve(host: str) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return []
    return [str(info[4][0]) for info in infos]


def _check_robots(url: str, client: httpx.Client, guard: _Guard) -> None:
    parts = urllib.parse.urlsplit(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    reply, _ = _request(robots_url, client, guard, robots=False)
    if reply.status_code >= httpx.codes.INTERNAL_SERVER_ERROR:
        msg = (
            "The site's robots.txt could not be read, so the page was skipped."
        )
        raise FetchError(msg)
    if reply.status_code != httpx.codes.OK:
        return  # no robots.txt: nothing is disallowed
    rules = urllib.robotparser.RobotFileParser()
    rules.parse(reply.text.splitlines())
    if not rules.can_fetch(_ROBOTS_AGENT, url):
        msg = (
            "That site's robots.txt asks automated tools not to read this page."
        )
        raise FetchError(msg)


def _get_once(url: str, client: httpx.Client) -> _Reply:
    """One GET with a timeout and a size cap; never follows redirects."""
    try:
        with client.stream(
            "GET",
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=_TIMEOUT_SECONDS,
            follow_redirects=False,
        ) as response:
            body = b""
            # iter_bytes() undoes gzip/deflate, so the cap applies to the
            # decompressed size (a small download can't expand without limit).
            for chunk in response.iter_bytes():
                body += chunk
                if len(body) > _MAX_BYTES:
                    msg = "That page is too large to read."
                    raise FetchError(msg)
            encoding = response.charset_encoding or "utf-8"
            return _Reply(
                response.status_code,
                response.headers,
                body.decode(encoding, errors="replace"),
            )
    except httpx.TimeoutException as exc:
        msg = "The site took too long to answer."
        raise FetchError(msg) from exc
    except httpx.HTTPError as exc:
        msg = "Couldn't reach that page."
        raise FetchError(msg) from exc
    except LookupError as exc:  # a character set Python doesn't know
        msg = "The page uses a text encoding we can't read."
        raise FetchError(msg) from exc
