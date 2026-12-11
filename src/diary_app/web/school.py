"""The School page, one news post, and the school section of Settings."""

import datetime
import itertools
import sqlite3
from typing import Any

import fastapi
from fastapi import responses

from diary_app import school, school_source
from diary_app.web import common

router = common.protected_router()

_PAGE = "/school"
_SETTINGS_URL = "/settings?section=school"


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


common.TEMPLATES.env.filters["last_day"] = _last_day


@router.get(_PAGE)
def show_school(
    request: fastapi.Request, conn: common.Db
) -> responses.HTMLResponse:
    """Shows what is coming up at school, and the latest news."""
    today = request.app.state.today()
    config = school.get_config(conn)
    status = school.status(conn)
    return common.render(
        request,
        conn,
        "school.html",
        configured=bool(config.calendar_url or config.news_url),
        months=_by_month(school.upcoming(conn, today), today),
        posts=school.news(conn),
        problems=status.problems,
        synced=common.synced_text(status.synced_at, today),
    )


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
