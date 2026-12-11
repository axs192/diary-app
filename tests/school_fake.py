"""A made-up school website for tests (the one mocked boundary).

Everything here is invented: no real school's pages or events belong in this
repository. ``FakeSchool`` serves a calendar feed, a news list and articles
laid out the way ``diary_app.school_source`` expects.
"""

import dataclasses

import httpx

from diary_app import school_source

HOST = "school.example.org"
CALENDAR_URL = f"https://{HOST}/feed.ics"
NEWS_URL = f"https://{HOST}/News/Latest"


def vevent(
    uid: str, title: str, start: str, end: str = "", url: str = ""
) -> str:
    """One event; ``start`` is ``20300114`` or ``20300114T133000``.

    Dates are written without ``VALUE=DATE``, as some school feeds do.
    """
    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"SUMMARY:{title}"]
    if start:
        lines.append(f"DTSTART:{start}")
    if end:
        lines.append(f"DTEND:{end}")
    if url:
        lines.append(f"URL;VALUE=URI:{url}")
    lines.append("END:VEVENT")
    return "\r\n".join(lines)


def calendar(*events: str) -> str:
    """A whole calendar feed holding ``events``."""
    return "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//Example Primary//EN",
            *events,
            "END:VCALENDAR",
            "",
        ]
    )


def item(slug: str, date: str, title: str, summary: str = "") -> str:
    """One entry of the news list; ``date`` is ``Tuesday 8 January 2030``."""
    overview = (
        f'<span class="page-overview">{summary}</span>' if summary else ""
    )
    return (
        '<li class="background-box2">'
        f'<a href="/News/{slug}" class="clickable"><div class="text-box">'
        f'<span class="date">{date}</span>'
        f'<span class="title">{title}</span>{overview}'
        "</div></a></li>"
    )


def news_page(*items: str) -> str:
    """The news list page, with a menu around it that must be ignored."""
    return (
        '<html><body><nav><ul><li><a href="/Menu">Menu</a></li></ul></nav>'
        f'<h1>Latest News</h1><ul id="NewsListing">{"".join(items)}</ul>'
        '<footer><a href="/Contact">Contact</a></footer></body></html>'
    )


def article_page(title: str, body: str) -> str:
    """One article, with a sidebar and footer that must be ignored."""
    return (
        '<html><body><div id="mainholder">'
        '<div class="ColumnRight"><ul><li><a href="/Side">Side menu</a></li>'
        "</ul></div>"
        f'<div class="Content2Column"><h1 class="HTXT">{title}</h1>{body}</div>'
        "</div><footer><p>Footer words</p></footer></body></html>"
    )


@dataclasses.dataclass
class FakeSchool:
    """The website, held in memory.

    Attributes:
        pages: Path -> body. A path not listed answers 404.
        broken: Paths that answer 500.
        requests: Paths asked for, oldest first (robots.txt left out).
    """

    pages: dict[str, str] = dataclasses.field(default_factory=dict)
    broken: set[str] = dataclasses.field(default_factory=set)
    requests: list[str] = dataclasses.field(default_factory=list)

    def client(self) -> httpx.Client:
        """An HTTP client whose requests are answered by this fake."""
        return httpx.Client(transport=httpx.MockTransport(self._answer))

    def site(self) -> school_source.SchoolSite:
        """The real reader, wired to this fake."""
        return school_source.SchoolSite(self.client(), resolve=public)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(404)
        self.requests.append(path)
        if path in self.broken:
            return httpx.Response(500)
        if path not in self.pages:
            return httpx.Response(404)
        return httpx.Response(200, text=self.pages[path])


def public(_host: str) -> list[str]:
    """A resolver that says every name is on the public internet."""
    return ["93.184.216.34"]
