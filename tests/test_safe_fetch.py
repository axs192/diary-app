"""Tests for fetching a web page without letting it reach anything else."""

import unittest

import httpx

from diary_app import safe_fetch

_HOSTS = {"school.example.org"}


def _public(_host: str) -> list[str]:
    return ["93.184.216.34"]


def _client(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(transport=handler)


def _pages(pages: dict[str, httpx.Response]) -> httpx.Client:
    """A site serving ``pages`` by path; anything else (robots too) is 404."""
    return _client(
        httpx.MockTransport(
            lambda r: pages.get(r.url.path, httpx.Response(404))
        )
    )


class FetchTest(unittest.TestCase):
    def test_returns_the_text_and_where_it_came_from(self) -> None:
        client = _pages(
            {
                "/old": httpx.Response(301, headers={"location": "/new"}),
                "/new": httpx.Response(200, text="hello"),
            }
        )
        page = safe_fetch.fetch(
            "https://school.example.org/old", client, _HOSTS, _public
        )
        self.assertEqual(page.text, "hello")
        self.assertEqual(page.url, "https://school.example.org/new")

    def test_refuses_a_host_that_is_not_allowed(self) -> None:
        with self.assertRaisesRegex(safe_fetch.FetchError, "isn't supported"):
            safe_fetch.fetch(
                "https://other.example.org/", _pages({}), _HOSTS, _public
            )

    def test_refuses_a_private_address(self) -> None:
        with self.assertRaisesRegex(safe_fetch.FetchError, "private network"):
            safe_fetch.fetch(
                "https://school.example.org/",
                _pages({}),
                _HOSTS,
                lambda _host: ["192.168.1.5"],
            )

    def test_an_error_status_is_an_error(self) -> None:
        with self.assertRaisesRegex(safe_fetch.FetchError, "404"):
            safe_fetch.fetch(
                "https://school.example.org/gone", _pages({}), _HOSTS, _public
            )

    def test_obeys_robots_txt(self) -> None:
        client = _pages(
            {
                "/robots.txt": httpx.Response(
                    200, text="User-agent: *\nDisallow: /private"
                ),
                "/private": httpx.Response(200, text="secret"),
            }
        )
        with self.assertRaisesRegex(safe_fetch.FetchError, "robots"):
            safe_fetch.fetch(
                "https://school.example.org/private", client, _HOSTS, _public
            )


if __name__ == "__main__":
    unittest.main()
