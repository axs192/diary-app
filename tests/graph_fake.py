"""A fake Microsoft Graph server for tests (the one mocked boundary).

``FakeGraph`` answers the calls the app makes, as real Graph does:
``GET /me/calendars``, ``GET /me/calendars/{id}/calendarView`` (with paging
through ``@odata.nextLink``) and ``POST /me/calendars/{id}/events``. It
records every request so tests can check headers and how often it was called.
"""

import dataclasses
import datetime
import json
import zoneinfo

import httpx

from diary_app import outlook

_ROOT = "https://graph.microsoft.com/v1.0"


class StaticToken:
    """A token source that always hands out the same token."""

    def token(self) -> str:
        """Returns a fixed access token."""
        return "test-token"


class SignedOutToken:
    """A token source whose refresh token has gone."""

    def token(self) -> str:
        """Always fails, as MSAL does when sign-in is needed again."""
        raise outlook.NeedsSignInError


def graph_event(  # noqa: PLR0913 (a test helper; reads best as is)
    event_id: str,
    title: str,
    start: str,
    end: str,
    *,
    all_day: bool = False,
    note: str | None = None,
) -> dict[str, object]:
    """Builds one event as Graph returns it (times in the requested zone).

    ``note`` becomes ``bodyPreview`` (Graph's plain-text start of the body);
    left out, the field is absent, as when nobody wrote a note.
    """
    event: dict[str, object] = {
        "id": event_id,
        "subject": title,
        "isAllDay": all_day,
        "start": {"dateTime": f"{start}.0000000", "timeZone": "Europe/London"},
        "end": {"dateTime": f"{end}.0000000", "timeZone": "Europe/London"},
        "categories": [],
    }
    if note is not None:
        event["bodyPreview"] = note
    return event


@dataclasses.dataclass
class FakeGraph:
    """In-memory calendars and events, served as Graph would.

    Attributes:
        calendars: Calendar id -> display name.
        events: Calendar id -> events (as built by ``graph_event``).
        page_size: Events per page, to exercise paging.
        failures: Status codes to answer with first, one per request, before
            behaving normally (e.g. ``[429]``).
        retry_after: ``Retry-After`` header sent with a 429.
        read_only: Calendar ids that refuse new events.
        lost_replies: How many creations to carry out and then answer with a
            503, as when the reply goes missing on the way back.
        requests: Every request seen, oldest first.
    """

    calendars: dict[str, str] = dataclasses.field(default_factory=dict)
    events: dict[str, list[dict[str, object]]] = dataclasses.field(
        default_factory=dict
    )
    page_size: int = 100
    failures: list[int] = dataclasses.field(default_factory=list)
    retry_after: str | None = None
    read_only: set[str] = dataclasses.field(default_factory=set)
    lost_replies: int = 0
    requests: list[httpx.Request] = dataclasses.field(default_factory=list)
    _transactions: dict[str, dict[str, object]] = dataclasses.field(
        default_factory=dict
    )

    def client(self) -> httpx.Client:
        """Returns an ``httpx.Client`` that talks to this fake."""
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def calendar_view_calls(self) -> list[httpx.Request]:
        """The calendarView requests seen so far."""
        return [r for r in self.requests if "calendarView" in r.url.path]

    def creations(self) -> list[dict[str, object]]:
        """The JSON bodies sent to create events, oldest first."""
        return [
            json.loads(r.content) for r in self.requests if r.method == "POST"
        ]

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.failures:
            status = self.failures.pop(0)
            headers = {}
            if status == httpx.codes.TOO_MANY_REQUESTS and self.retry_after:
                headers["Retry-After"] = self.retry_after
            return httpx.Response(status, headers=headers, json={})
        path = request.url.path
        if request.method == "POST" and path.endswith("/events"):
            return self._create(request)
        if path.endswith("/me/calendars"):
            return httpx.Response(
                200,
                json={
                    "value": [
                        {"id": cid, "name": name}
                        for cid, name in self.calendars.items()
                    ]
                },
            )
        if path.endswith("/calendarView"):
            return self._calendar_view(request)
        return httpx.Response(404, json={})

    def _create(self, request: httpx.Request) -> httpx.Response:
        calendar_id = request.url.path.split("/calendars/")[1].split("/")[0]
        if calendar_id not in self.calendars:
            return httpx.Response(404, json={})
        if calendar_id in self.read_only:
            return httpx.Response(403, json={})
        sent = json.loads(request.content)
        transaction = sent.get("transactionId", "")
        event = self._transactions.get(transaction) if transaction else None
        if event is None:
            stored = self.events.setdefault(calendar_id, [])
            event = graph_event(
                f"new-{len(stored) + 1}",
                sent["subject"],
                sent["start"]["dateTime"],
                sent["end"]["dateTime"],
                all_day=sent["isAllDay"],
                note=sent["body"]["content"][:255],
            )
            stored.append(event)
            if transaction:
                self._transactions[transaction] = event
        if self.lost_replies:
            self.lost_replies -= 1
            return httpx.Response(503, json={})
        return httpx.Response(201, json=event)

    def _calendar_view(self, request: httpx.Request) -> httpx.Response:
        calendar_id = request.url.path.split("/calendars/")[1].split("/")[0]
        if calendar_id not in self.events:
            return httpx.Response(404, json={})
        window_start = _london(request.url.params["startDateTime"])
        window_end = _london(request.url.params["endDateTime"])
        inside = [
            e
            for e in self.events[calendar_id]
            if _overlaps(e, window_start, window_end)
        ]
        offset = int(request.url.params.get("skip", "0"))
        page = inside[offset : offset + self.page_size]
        body: dict[str, object] = {"value": page}
        if offset + self.page_size < len(inside):
            more = request.url.copy_merge_params(
                {"skip": offset + self.page_size}
            )
            body["@odata.nextLink"] = str(more)
        return httpx.Response(200, json=body)


def _london(text: str) -> datetime.datetime:
    """Reads a query time as Graph does: no offset means UTC.

    Returns:
        The same moment as London wall-clock time (naive), to compare with
        the event times this fake serves.
    """
    moment = datetime.datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=datetime.UTC)
    london = moment.astimezone(zoneinfo.ZoneInfo("Europe/London"))
    return london.replace(tzinfo=None)


def _overlaps(
    event: dict[str, object],
    window_start: datetime.datetime,
    window_end: datetime.datetime,
) -> bool:
    try:
        start = datetime.datetime.fromisoformat(_time(event, "start"))
        end = datetime.datetime.fromisoformat(_time(event, "end"))
    except (KeyError, ValueError):
        return True  # a broken event is still sent; the client must cope
    return start < window_end and end > window_start


def _time(event: dict[str, object], key: str) -> str:
    value = event[key]
    assert isinstance(value, dict)
    return str(value["dateTime"])
