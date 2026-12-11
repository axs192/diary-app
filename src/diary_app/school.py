"""The school calendar and news, copied from the school's website.

Which school is a setting the household types in (``set_config``). ``sync``
copies the calendar feed and the latest news into the database; the web pages
only read that copy, with ``upcoming``, ``news`` and ``get_post``.
``add_to_calendar`` puts one of those events on the family's Outlook calendar.
"""

import dataclasses
import datetime
import json
import logging
import sqlite3
import urllib.parse
import uuid

from diary_app import calendar_sync, db, outlook, school_source
from diary_app.people import Person

_logger = logging.getLogger(__name__)

_CALENDAR_URL = "school_calendar_url"
_NEWS_URL = "school_news_url"
_CALENDAR_ERROR = "school_calendar_error"
_NEWS_ERROR = "school_news_error"
_SYNCED_AT = "school_synced_at"
_TARGET_CALENDAR = "school_add_calendar"
_ONE_HOUR = datetime.timedelta(hours=1)
# Some school feeds end an event here when they mean "no end time".
_END_OF_DAY = datetime.time(23, 59)
_POSTS_KEPT = 10
_MAX_URL = 500


@dataclasses.dataclass(frozen=True)
class Config:
    """Where the school publishes things. A blank address is not read.

    Attributes:
        calendar_url: Its calendar feed (``.ics``).
        news_url: Its news list page.
    """

    calendar_url: str
    news_url: str


@dataclasses.dataclass(frozen=True)
class Post:
    """One news post.

    Attributes:
        id: Stays the same for as long as the post is listed.
        url: The article on the school's website.
        title: Its headline.
        posted: The day it was published.
        summary: Opening words; empty if none.
        read: Whether the article itself could be read.
        paragraphs: The article's text; empty for an attachment-only post.
        links: Attachments and other addresses it points to.
    """

    id: int
    url: str
    title: str
    posted: datetime.date
    summary: str
    read: bool
    paragraphs: tuple[str, ...]
    links: tuple[school_source.Link, ...]


@dataclasses.dataclass(frozen=True)
class SyncResult:
    """How a sync went.

    Attributes:
        events: Events copied.
        posts: News posts listed.
        problems: A sentence for each part that failed.
    """

    events: int = 0
    posts: int = 0
    problems: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """Whether everything that was asked for worked."""
        return not self.problems


@dataclasses.dataclass(frozen=True)
class Status:
    """What the pages say about the copy.

    Attributes:
        synced_at: When something was last copied successfully, or None.
        problems: A sentence for each part that failed last time.
    """

    synced_at: datetime.datetime | None
    problems: tuple[str, ...]


def get_config(conn: sqlite3.Connection) -> Config:
    """Reads the school's addresses.

    Args:
        conn: Open database connection.

    Returns:
        The saved addresses; both blank until someone saves them.
    """
    return Config(
        db.get_setting(conn, _CALENDAR_URL, ""),
        db.get_setting(conn, _NEWS_URL, ""),
    )


def set_config(
    conn: sqlite3.Connection, calendar_url: str, news_url: str
) -> None:
    """Saves the school's addresses.

    Changing or clearing an address drops what was copied from the old one.

    Args:
        conn: Open database connection.
        calendar_url: The calendar feed; ``webcal://`` is read as
            ``https://``. Blank for none.
        news_url: The news list page. Blank for none.

    Raises:
        ValueError: If either is not a web address (nothing is saved).
    """
    new = Config(_address(calendar_url), _address(news_url))
    old = get_config(conn)
    with db.transaction(conn):
        db.set_setting(conn, _CALENDAR_URL, new.calendar_url)
        db.set_setting(conn, _NEWS_URL, new.news_url)
        if new.calendar_url != old.calendar_url:
            conn.execute("DELETE FROM school_event")
            db.set_setting(conn, _CALENDAR_ERROR, "")
        if new.news_url != old.news_url:
            conn.execute("DELETE FROM school_post")
            db.set_setting(conn, _NEWS_ERROR, "")


def sync(
    conn: sqlite3.Connection,
    site: school_source.SchoolSite,
    now: datetime.datetime,
) -> SyncResult:
    """Copies the school's calendar and newest posts into the database.

    The calendar and the news succeed or fail separately, and a part that
    fails keeps its last good copy. An article is only fetched when its post
    is new, has changed, or could not be read before. Never raises for
    website problems: they are recorded in ``status`` and returned.

    Args:
        conn: Open database connection.
        site: Reads the school's website.
        now: The current local time.

    Returns:
        How it went. With no addresses saved, nothing happens.
    """
    config = get_config(conn)
    problems: list[str] = []
    events = posts = 0
    copied = False
    if config.calendar_url:
        try:
            events = _sync_calendar(conn, site, config.calendar_url)
        except school_source.SourceError as exc:
            problems.append(_note(conn, _CALENDAR_ERROR, f"Calendar: {exc}"))
        else:
            copied = True
            db.set_setting(conn, _CALENDAR_ERROR, "")
    if config.news_url:
        try:
            posts = _sync_news(conn, site, config.news_url)
        except school_source.SourceError as exc:
            problems.append(_note(conn, _NEWS_ERROR, f"News: {exc}"))
        else:
            copied = True
            db.set_setting(conn, _NEWS_ERROR, "")
    if copied:
        db.set_setting(conn, _SYNCED_AT, now.isoformat(timespec="seconds"))
    return SyncResult(events, posts, tuple(problems))


def status(conn: sqlite3.Connection) -> Status:
    """Reports how the last sync went.

    Args:
        conn: Open database connection.

    Returns:
        When something was last copied, and any current problems.
    """
    synced = db.get_setting(conn, _SYNCED_AT, "")
    problems = (
        db.get_setting(conn, key, "") for key in (_CALENDAR_ERROR, _NEWS_ERROR)
    )
    return Status(
        datetime.datetime.fromisoformat(synced) if synced else None,
        tuple(p for p in problems if p),
    )


def upcoming(
    conn: sqlite3.Connection, today: datetime.date
) -> list[school_source.SourceEvent]:
    """Lists school events from today onwards, soonest first.

    Args:
        conn: Open database connection.
        today: Events that finished before this day are left out.

    Returns:
        The events, including any already under way.
    """
    midnight = datetime.datetime.combine(today, datetime.time.min).isoformat()
    rows = conn.execute(
        "SELECT * FROM school_event WHERE ends_at > ? OR starts_at >= ?"
        " ORDER BY starts_at, title COLLATE NOCASE, uid",
        (midnight, midnight),
    )
    return [_event(row) for row in rows]


def target_calendar(
    conn: sqlite3.Connection,
) -> calendar_sync.Calendar | None:
    """Says which Outlook calendar school events are added to.

    Args:
        conn: Open database connection.

    Returns:
        The chosen calendar if it is still one the diary shows, otherwise the
        first that is; None if the diary shows none.
    """
    shown = [c for c in calendar_sync.list_calendars(conn) if c.selected]
    chosen = db.get_setting(conn, _TARGET_CALENDAR, "")
    return next(
        (c for c in shown if c.id == chosen), shown[0] if shown else None
    )


def set_target_calendar(conn: sqlite3.Connection, calendar_id: str) -> None:
    """Chooses which Outlook calendar school events are added to.

    Args:
        conn: Open database connection.
        calendar_id: The id of a calendar the diary shows.

    Raises:
        ValueError: If the diary does not show that calendar.
    """
    if not any(
        c.id == calendar_id and c.selected
        for c in calendar_sync.list_calendars(conn)
    ):
        msg = "Choose one of the calendars the diary shows."
        raise ValueError(msg)
    db.set_setting(conn, _TARGET_CALENDAR, calendar_id)


def added(conn: sqlite3.Connection) -> dict[str, int]:
    """Says which school events have been added to the family calendar.

    Args:
        conn: Open database connection.

    Returns:
        Event ``uid`` to the number of times it has been added. Events never
        added are absent.
    """
    rows = conn.execute("SELECT uid, copies FROM school_added")
    return {r["uid"]: r["copies"] for r in rows}


def add_to_calendar(  # noqa: PLR0913 (what to add, for whom, and with what)
    conn: sqlite3.Connection,
    client: outlook.GraphClient,
    uid: str,
    person: Person,
    today: datetime.date,
    *,
    copies: int = 0,
) -> None:
    """Puts a school event on the family's Outlook calendar.

    An all-day event stays all-day. A timed one with no real end time lasts an
    hour. The school's page about it goes in the notes. It goes on
    ``target_calendar``.

    Asking twice adds it once: nothing happens if it has already been added
    more than ``copies`` times.

    Args:
        conn: Open database connection.
        client: Microsoft Graph client.
        uid: The event's ``uid``, from ``upcoming``.
        person: Who it is for.
        today: The current local date.
        copies: How many times it had been added when the person asked, so
            pass ``added(conn)``'s count to add another on purpose.

    Raises:
        LookupError: If the school no longer lists the event.
        ValueError: If there is no calendar to add it to.
        outlook.NeedsSignInError: If someone must sign in to Outlook again.
        outlook.OutlookError: If Outlook did not accept it.
    """
    row = conn.execute(
        "SELECT * FROM school_event WHERE uid = ?", (uid,)
    ).fetchone()
    if row is None:
        msg = "That event is no longer in the school calendar."
        raise LookupError(msg)
    calendar = target_calendar(conn)
    if calendar is None:
        msg = "Tick a calendar in Settings > Calendar first."
        raise ValueError(msg)
    if added(conn).get(uid, 0) > copies:
        return
    event = _event(row)
    end = event.end
    if not event.all_day and (
        end <= event.start
        or (end.date() == event.start.date() and end.time() == _END_OF_DAY)
    ):
        end = event.start + _ONE_HOUR
    title = calendar_sync.title_for(person, event.title)
    # The same request gives the same id, so if Outlook's reply is lost,
    # trying again does not make a second event.
    request = f"{calendar.id}\n{title}\n{event.start}\n{copies}\n{uid}"
    calendar_sync.add_event(
        conn,
        client,
        calendar.id,
        outlook.NewEvent(
            title,
            event.start,
            end,
            all_day=event.all_day,
            note=event.url,
            request_id=str(uuid.uuid5(uuid.NAMESPACE_URL, request)),
        ),
        today,
    )
    conn.execute(
        "INSERT INTO school_added (uid, copies) VALUES (?, 1)"
        " ON CONFLICT(uid) DO UPDATE SET copies = copies + 1",
        (uid,),
    )


def news(conn: sqlite3.Connection) -> list[Post]:
    """Lists the newest posts, newest first.

    Args:
        conn: Open database connection.

    Returns:
        Up to ten posts.
    """
    rows = conn.execute(
        "SELECT * FROM school_post ORDER BY posted_on DESC, position"
    )
    return [_post(row) for row in rows]


def get_post(conn: sqlite3.Connection, post_id: int) -> Post | None:
    """Looks one post up.

    Args:
        conn: Open database connection.
        post_id: A ``Post.id``.

    Returns:
        The post, or None if it is no longer listed.
    """
    row = conn.execute(
        "SELECT * FROM school_post WHERE id = ?", (post_id,)
    ).fetchone()
    return _post(row) if row else None


def _event(row: sqlite3.Row) -> school_source.SourceEvent:
    return school_source.SourceEvent(
        uid=row["uid"],
        title=row["title"],
        start=datetime.datetime.fromisoformat(row["starts_at"]),
        end=datetime.datetime.fromisoformat(row["ends_at"]),
        all_day=bool(row["all_day"]),
        url=row["url"],
    )


def _address(text: str) -> str:
    url = text.strip()
    if not url:
        return ""
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://") :]
    parts = urllib.parse.urlsplit(url)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or len(url) > _MAX_URL
    ):
        msg = "Use a web address starting https://, or leave it blank."
        raise ValueError(msg)
    return url


def _note(conn: sqlite3.Connection, key: str, problem: str) -> str:
    db.set_setting(conn, key, problem)
    _logger.warning("School sync failed: %s", problem)
    return problem


def _sync_calendar(
    conn: sqlite3.Connection, site: school_source.SchoolSite, url: str
) -> int:
    events = site.events(url)
    with db.transaction(conn):
        conn.execute("DELETE FROM school_event")
        conn.executemany(
            "INSERT OR REPLACE INTO school_event"
            " (uid, title, starts_at, ends_at, all_day, url)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    e.uid,
                    e.title,
                    e.start.isoformat(),
                    e.end.isoformat(),
                    int(e.all_day),
                    e.url,
                )
                for e in events
            ],
        )
    return len(events)


def _sync_news(
    conn: sqlite3.Connection, site: school_source.SchoolSite, url: str
) -> int:
    headlines = site.headlines(url)[:_POSTS_KEPT]
    known = {r["url"]: r for r in conn.execute("SELECT * FROM school_post")}
    # Fetch before writing, so the database is not locked while we wait.
    contents: dict[str, str | None] = {}
    for headline in headlines:
        row = known.get(headline.url)
        listed = (headline.title, headline.posted.isoformat(), headline.summary)
        if (
            row is not None
            and row["content"] is not None
            and (row["title"], row["posted_on"], row["summary"]) == listed
        ):
            contents[headline.url] = row["content"]
        else:
            contents[headline.url] = _read_article(site, headline.url)
    with db.transaction(conn):
        for gone in set(known) - set(contents):
            conn.execute("DELETE FROM school_post WHERE url = ?", (gone,))
        for position, h in enumerate(headlines):
            conn.execute(
                "INSERT INTO school_post"
                " (url, title, posted_on, summary, position, content)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(url) DO UPDATE SET title = excluded.title,"
                " posted_on = excluded.posted_on, summary = excluded.summary,"
                " position = excluded.position, content = excluded.content",
                (
                    h.url,
                    h.title,
                    h.posted.isoformat(),
                    h.summary,
                    position,
                    contents[h.url],
                ),
            )
    return len(headlines)


def _read_article(site: school_source.SchoolSite, url: str) -> str | None:
    try:
        article = site.article(url)
    except school_source.SourceError as exc:
        # One bad article should not hide the rest of the news.
        _logger.warning("Could not read a school news post: %s", exc)
        return None
    return json.dumps(
        {
            "paragraphs": article.paragraphs,
            "links": [(link.label, link.url) for link in article.links],
        }
    )


def _post(row: sqlite3.Row) -> Post:
    content = json.loads(row["content"]) if row["content"] else {}
    return Post(
        id=row["id"],
        url=row["url"],
        title=row["title"],
        posted=datetime.date.fromisoformat(row["posted_on"]),
        summary=row["summary"],
        read=row["content"] is not None,
        paragraphs=tuple(content.get("paragraphs", ())),
        links=tuple(
            school_source.Link(label, url)
            for label, url in content.get("links", ())
        ),
    )
