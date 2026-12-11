"""The School page, one news post, and the school section of Settings."""

import datetime
import itertools
import sqlite3
import uuid
from typing import Any

import fastapi
from fastapi import responses

from diary_app import calendar_sync, outlook, people, school, school_source
from diary_app.web import common

router = common.protected_router()

_PAGE = "/school"
_SETTINGS_URL = "/settings?section=school"
_NOT_CONNECTED = "Outlook is not connected, so events can't be added."
_SIGN_IN_AGAIN = (
    "Outlook needs signing in again. On the server run diary-app login-outlook."
)


def settings_context(
    request: fastapi.Request, conn: sqlite3.Connection
) -> dict[str, Any]:
    """Returns what the Settings page needs for its School section.

    Args:
        request: The current request.
        conn: Open database connection.

    Returns:
        Template values to merge into the Settings context.
    """
    status = school.status(conn)
    return {
        "school_config": school.get_config(conn),
        "school_problems": status.problems,
        "school_synced": common.synced_text(
            status.synced_at, request.app.state.today()
        ),
        "school_calendars": [
            c for c in calendar_sync.list_calendars(conn) if c.selected
        ],
        "school_target": school.target_calendar(conn),
    }


def _by_month(
    events: list[school_source.SourceEvent], today: datetime.date
) -> list[tuple[str, list[school_source.SourceEvent]]]:
    """Groups events under ``January``, adding the year when it is not now."""
    months = itertools.groupby(
        events, key=lambda e: e.start.date().replace(day=1)
    )
    return [
        (
            f"{month:%B}" if month.year == today.year else f"{month:%B %Y}",
            list(found),
        )
        for month, found in months
    ]


def _last_day(event: school_source.SourceEvent) -> datetime.date:
    return (event.end - datetime.timedelta(microseconds=1)).date()


def _anchor(uid: str) -> str:
    """An id for an event's row, so the page can come back to it."""
    # The feed's own ids can hold characters that do not belong in an address.
    return f"event-{uuid.uuid5(uuid.NAMESPACE_URL, uid).hex[:12]}"


common.TEMPLATES.env.filters["last_day"] = _last_day
common.TEMPLATES.env.filters["anchor"] = _anchor


@router.get(_PAGE)
def show_school(
    request: fastapi.Request, conn: common.Db
) -> responses.HTMLResponse:
    """Shows what is coming up at school, and the latest news."""
    today = request.app.state.today()
    config = school.get_config(conn)
    status = school.status(conn)
    connected = request.app.state.graph is not None
    return common.render(
        request,
        conn,
        "school.html",
        configured=bool(config.calendar_url or config.news_url),
        months=_by_month(school.upcoming(conn, today), today),
        posts=school.news(conn),
        problems=status.problems,
        synced=common.synced_text(status.synced_at, today),
        connected=connected,
        add_to=school.target_calendar(conn) if connected else None,
        added=school.added(conn),
        people=people.list_people(conn),
    )


@router.post("/school/add", response_model=None)
def submit_add(
    request: fastapi.Request,
    conn: common.Db,
    uid: common.FormText = "",
    person: common.FormText = "",
    copies: common.FormText = "",
) -> responses.Response:
    """Puts a school event on the family's Outlook calendar."""
    graph = request.app.state.graph
    if graph is None:
        return common.rejected(request, conn, _NOT_CONNECTED, _PAGE)
    who = next(
        (p for p in people.list_people(conn) if str(p.id) == person), None
    )
    if who is None:
        return common.rejected(request, conn, "Choose who it is for.", _PAGE)
    if not copies.isdecimal():
        message = "That didn't work. Go back and try again."
        return common.rejected(request, conn, message, _PAGE)
    try:
        school.add_to_calendar(
            conn, graph, uid, who, request.app.state.today(), copies=int(copies)
        )
    except outlook.NeedsSignInError:
        message = _SIGN_IN_AGAIN
    except (outlook.OutlookError, LookupError, ValueError) as exc:
        message = str(exc)
    else:
        return common.back_to(f"{_PAGE}#{_anchor(uid)}")
    return common.rejected(request, conn, message, _PAGE)


@router.post("/settings/school/calendar", response_model=None)
def submit_target_calendar(
    request: fastapi.Request,
    conn: common.Db,
    calendar: common.FormText = "",
) -> responses.Response:
    """Chooses which Outlook calendar school events are added to."""
    try:
        school.set_target_calendar(conn, calendar)
    except ValueError as exc:
        return common.rejected(request, conn, str(exc), _SETTINGS_URL)
    return common.back_to(_SETTINGS_URL)


@router.get("/school/post", response_model=None)
def show_post(
    request: fastapi.Request,
    conn: common.Db,
    post_id: int = fastapi.Query(0, alias="id"),
) -> responses.Response:
    """Shows one news post inside the app."""
    post = school.get_post(conn, post_id)
    if post is None:
        return common.rejected(
            request,
            conn,
            "That post is no longer on the school's news page.",
            back=_PAGE,
            status_code=404,
        )
    return common.render(request, conn, "school_post.html", post=post)


@router.post("/settings/school", response_model=None)
def submit_addresses(
    request: fastapi.Request,
    conn: common.Db,
    calendar_url: common.FormText = "",
    news_url: common.FormText = "",
) -> responses.Response:
    """Saves where the school publishes its calendar and news."""
    try:
        school.set_config(conn, calendar_url, news_url)
    except ValueError as exc:
        return common.rejected(request, conn, str(exc), _SETTINGS_URL)
    return common.back_to(_SETTINGS_URL)


@router.post("/settings/school/sync")
def submit_sync_now(
    request: fastapi.Request, conn: common.Db
) -> responses.RedirectResponse:
    """Reads the school's website right now."""
    site = school_source.SchoolSite(
        common.http_client(request),
        resolve=request.app.state.resolve,
        timezone=request.app.state.timezone,
    )
    school.sync(conn, site, common.now(request))
    return common.back_to(_SETTINGS_URL)
