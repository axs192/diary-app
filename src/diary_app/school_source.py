"""Reading a school's website: its calendar feed and its news.

This is the only module that knows how a school publishes things. The calendar
is a standard iCalendar (``.ics``) feed. News usually has no feed, so it is
read from the web pages of a common school website system: a list with the id
``NewsListing``, and articles in a ``Content2Column`` block. A site laid out
differently gives a ``SourceError`` rather than nonsense.

Only plain text and web addresses come out: none of the site's HTML is kept.
Attachments are linked to, never downloaded (school sites commonly ask robots
not to). Which school is read comes from the caller; none is named here.
"""

import dataclasses
import datetime
import html.parser
import urllib.parse
import zoneinfo

import httpx
import icalendar

from diary_app import safe_fetch

_NOT_A_CALENDAR = "That address isn't a calendar feed."
_UNKNOWN_NEWS = "The news page isn't laid out in a way the diary can read."
_UNKNOWN_ARTICLE = "That post isn't laid out in a way the diary can read."
_DATE_FORMAT = "%A %d %B %Y"  # Tuesday 8 January 2030
_ONE_DAY = datetime.timedelta(days=1)
_BLOCKS = frozenset(
    {"p", "div", "li", "br", "tr", "h2", "h3", "h4", "h5", "h6", "table"}
)
_HIDDEN = frozenset({"script", "style", "object", "h1"})
_ATTACHMENTS = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx")


class SourceError(Exception):
    """Raised with a message fit to show the household when reading fails."""


@dataclasses.dataclass(frozen=True)
class SourceEvent:
    """One event in the school's calendar.

    Attributes:
        uid: The feed's lasting id for it.
        title: What it is.
        start: Local start time (midnight for an all-day event).
        end: Local end time, exclusive. The same as ``start`` when the feed
            gives a time but no end.
        all_day: Whether it has dates rather than times.
        url: The school's page about it; empty if none.
    """

    uid: str
    title: str
    start: datetime.datetime
    end: datetime.datetime
    all_day: bool
    url: str


@dataclasses.dataclass(frozen=True)
class Headline:
    """One entry in the school's news list.

    Attributes:
        url: The article's address.
        title: Its headline.
        posted: The day it was published.
        summary: The opening words the list shows; empty if none.
    """

    url: str
    title: str
    posted: datetime.date
    summary: str


@dataclasses.dataclass(frozen=True)
class Link:
    """A web address mentioned in an article.

    Attributes:
        label: The words that were linked.
        url: A full ``http`` or ``https`` address.
    """

    label: str
    url: str


@dataclasses.dataclass(frozen=True)
class Article:
    """What a news article says.

    Attributes:
        paragraphs: Its text; empty when the post is only an attachment.
        links: Attachments and other addresses it points to.
    """

    paragraphs: tuple[str, ...]
    links: tuple[Link, ...]


class SchoolSite:
    """Reads a school's calendar and news from addresses you give it.

    Fetching goes through ``safe_fetch``, limited to the host in the address.
    """

    def __init__(
        self,
        client: httpx.Client,
        *,
        resolve: safe_fetch.Resolver | None = None,
        timezone: str = "Europe/London",
    ) -> None:
        """Creates a reader.

        Args:
            client: HTTP client to use; tests pass one with a fake site.
            resolve: Turns a host name into IP addresses. Defaults to the
                system resolver.
            timezone: IANA zone to give event times in.
        """
        self._client = client
        self._resolve = resolve
        self._zone = zoneinfo.ZoneInfo(timezone)

    def events(self, url: str) -> list[SourceEvent]:
        """Reads every event in a calendar feed.

        Repeating events are not expanded: only their first date appears.

        Args:
            url: Address of an ``.ics`` feed.

        Returns:
            The events in the feed's order. Entries with no title or date
            are left out.

        Raises:
            SourceError: If it can't be fetched or isn't a calendar.
        """
        text = self._fetch(url).text
        if "BEGIN:VCALENDAR" not in text:
            raise SourceError(_NOT_A_CALENDAR)
        try:
            feed = icalendar.Calendar.from_ical(text)
            found = [self._event(item) for item in feed.walk("VEVENT")]
        except (ValueError, KeyError, IndexError, AttributeError) as exc:
            raise SourceError(_NOT_A_CALENDAR) from exc
        return [event for event in found if event is not None]

    def headlines(self, url: str) -> list[Headline]:
        """Reads the news list.

        Args:
            url: Address of the school's news list page.

        Returns:
            The posts in the page's order (newest first on school sites).
            Links to other websites are left out.

        Raises:
            SourceError: If it can't be fetched or no post can be read.
        """
        page = self._fetch(url)
        parser = _NewsList()
        parser.feed(page.text)
        host = urllib.parse.urlsplit(page.url).hostname
        found = []
        for entry in parser.entries:
            address = urllib.parse.urljoin(page.url, entry.get("href", ""))
            title = _tidy(entry.get("title", ""))
            try:
                posted = datetime.datetime.strptime(
                    _tidy(entry.get("date", "")), _DATE_FORMAT
                ).date()
            except ValueError:
                continue
            if title and urllib.parse.urlsplit(address).hostname == host:
                summary = _tidy(entry.get("page-overview", ""))
                found.append(Headline(address, title, posted, summary))
        if not found:
            raise SourceError(_UNKNOWN_NEWS)
        return found

    def article(self, url: str) -> Article:
        """Reads one news article.

        Args:
            url: A ``Headline.url``.

        Returns:
            Its text and links.

        Raises:
            SourceError: If it can't be fetched or has no article on it.
        """
        page = self._fetch(url)
        parser = _ArticleBody(page.url)
        parser.feed(page.text)
        parser.close()
        if not parser.found:
            raise SourceError(_UNKNOWN_ARTICLE)
        lines = (_tidy(line) for line in "".join(parser.text).split("\n"))
        return Article(
            tuple(line for line in lines if line),
            tuple(dict.fromkeys(parser.links)),  # each link once
        )

    def _fetch(self, url: str) -> safe_fetch.Page:
        host = urllib.parse.urlsplit(url.strip()).hostname or ""
        bare = host.removeprefix("www.")
        try:
            # Sites often redirect between the bare name and "www.".
            return safe_fetch.fetch(
                url, self._client, {bare, f"www.{bare}"}, self._resolve
            )
        except safe_fetch.FetchError as exc:
            raise SourceError(str(exc)) from exc

    def _event(self, item: icalendar.Component) -> SourceEvent | None:
        uid = str(item.get("UID", ""))
        title = _tidy(str(item.get("SUMMARY", "")))
        first = getattr(item.get("DTSTART"), "dt", None)
        if not uid or not title or not isinstance(first, datetime.date):
            return None
        last = getattr(item.get("DTEND"), "dt", None)
        if not isinstance(last, datetime.date):
            last = first
        all_day = not isinstance(first, datetime.datetime)
        start, end = self._local(first), self._local(last)
        if all_day and end <= start:
            end = start + _ONE_DAY
        return SourceEvent(
            uid=uid,
            title=title,
            start=start,
            end=max(start, end),
            all_day=all_day,
            url=_web_address(str(item.get("URL", ""))),
        )

    def _local(self, moment: datetime.date) -> datetime.datetime:
        if not isinstance(moment, datetime.datetime):
            return datetime.datetime.combine(moment, datetime.time.min)
        if moment.tzinfo is not None:
            moment = moment.astimezone(self._zone)
        return moment.replace(tzinfo=None)


class _NewsList(html.parser.HTMLParser):
    """Collects the entries of ``<ul id="NewsListing">``.

    Each entry is a dict with ``href`` and the text of its ``date``,
    ``title`` and ``page-overview`` spans.
    """

    _FIELDS = ("date", "title", "page-overview")

    def __init__(self) -> None:
        super().__init__()
        self.entries: list[dict[str, str]] = []
        self._lists = 0  # how deep inside the news list we are
        self._field = ""

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        values = dict(attrs)
        if tag == "ul":
            if self._lists or values.get("id") == "NewsListing":
                self._lists += 1
        elif not self._lists:
            return
        elif tag == "li":
            self.entries.append({})
        elif tag == "a" and self.entries:
            self.entries[-1].setdefault("href", values.get("href") or "")
        elif tag == "span" and self.entries:
            names = (values.get("class") or "").split()
            self._field = next((n for n in names if n in self._FIELDS), "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "ul" and self._lists:
            self._lists -= 1
        elif tag == "span":
            self._field = ""

    def handle_data(self, data: str) -> None:
        if self._lists and self._field and self.entries:
            entry = self.entries[-1]
            entry[self._field] = entry.get(self._field, "") + data


class _ArticleBody(html.parser.HTMLParser):
    """Collects the text and links inside the article block."""

    def __init__(self, base: str) -> None:
        super().__init__()
        self.found = False
        self.text: list[str] = []
        self.links: list[Link] = []
        self._base = base
        self._depth = 0  # <div>s open since the article block began
        self._hidden = 0
        self._href = ""
        self._label = ""
        self._attachment = False

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        values = dict(attrs)
        if not self._depth:
            names = (values.get("class") or "").split()
            if tag == "div" and "Content2Column" in names:
                self.found = True
                self._depth = 1
            return
        if tag == "div":
            self._depth += 1
        if tag in _HIDDEN:
            self._hidden += 1
        if tag in _BLOCKS:
            self.text.append("\n")
        if tag == "a":
            target = urllib.parse.urljoin(self._base, values.get("href") or "")
            self._href = _web_address(target)
            self._label = ""
            path = urllib.parse.urlsplit(self._href).path.lower()
            self._attachment = path.endswith(_ATTACHMENTS)

    def handle_endtag(self, tag: str) -> None:
        if not self._depth:
            return
        if tag in _HIDDEN and self._hidden:
            self._hidden -= 1
        if tag in _BLOCKS:
            self.text.append("\n")
        if tag == "a":
            if self._href:
                label = _tidy(self._label) or self._href
                self.links.append(Link(label, self._href))
            self._href = ""
            self._attachment = False
        if tag == "div":
            self._depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._depth or self._hidden:
            return
        if self._href:
            self._label += data
        # An attachment's name is shown as a link, not repeated in the text.
        if not self._attachment:
            # Line breaks in the HTML source are only spaces.
            self.text.append(data.replace("\n", " "))


def _tidy(text: str) -> str:
    return " ".join(text.split())


def _web_address(url: str) -> str:
    """Returns ``url`` if it is safe to link to, otherwise nothing."""
    return url if url.startswith(("http://", "https://")) else ""
