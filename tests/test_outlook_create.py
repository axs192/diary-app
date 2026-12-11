"""Tests for creating events in Outlook."""

import datetime
import unittest

from diary_app import outlook
from tests.graph_fake import FakeGraph, SignedOutToken, StaticToken

_DAY = datetime.datetime(2030, 1, 14)
_ONE_DAY = datetime.timedelta(days=1)


def _client(graph: FakeGraph) -> outlook.GraphClient:
    return outlook.GraphClient(
        StaticToken(), graph.client(), sleep=lambda _s: None
    )


def _fake() -> FakeGraph:
    return FakeGraph(calendars={"cal": "Family"}, events={"cal": []})


class CreateEventTest(unittest.TestCase):
    def test_an_all_day_event_is_sent_midnight_to_midnight(self) -> None:
        graph = _fake()
        _client(graph).create_event(
            "cal",
            outlook.NewEvent(
                "Mum : Training day", _DAY, _DAY + _ONE_DAY, all_day=True
            ),
        )
        (sent,) = graph.creations()
        self.assertEqual(sent["subject"], "Mum : Training day")
        self.assertTrue(sent["isAllDay"])
        self.assertEqual(
            sent["start"],
            {"dateTime": "2030-01-14T00:00:00", "timeZone": "Europe/London"},
        )
        self.assertEqual(
            sent["end"],
            {"dateTime": "2030-01-15T00:00:00", "timeZone": "Europe/London"},
        )
        self.assertEqual(
            graph.requests[0].url.path, "/v1.0/me/calendars/cal/events"
        )

    def test_the_note_is_sent_as_plain_text(self) -> None:
        graph = _fake()
        _client(graph).create_event(
            "cal",
            outlook.NewEvent(
                "Play", _DAY, _DAY, note="https://school.example.org/e/1"
            ),
        )
        self.assertEqual(
            graph.creations()[0]["body"],
            {
                "contentType": "text",
                "content": "https://school.example.org/e/1",
            },
        )

    def test_returns_the_event_as_outlook_stored_it(self) -> None:
        start = _DAY.replace(hour=13, minute=30)
        end = _DAY.replace(hour=14, minute=30)
        made = _client(_fake()).create_event(
            "cal", outlook.NewEvent("Play", start, end, note="Hall")
        )
        self.assertEqual(
            made, outlook.RawEvent("new-1", "Play", start, end, False, "Hall")
        )

    def test_the_same_request_id_makes_only_one_event(self) -> None:
        graph = _fake()
        event = outlook.NewEvent("Play", _DAY, _DAY, request_id="abc")
        first = _client(graph).create_event("cal", event)
        second = _client(graph).create_event("cal", event)
        self.assertEqual(first.id, second.id)
        self.assertEqual(len(graph.events["cal"]), 1)
        self.assertEqual(graph.creations()[0]["transactionId"], "abc")

    def test_no_request_id_sends_no_transaction_id(self) -> None:
        graph = _fake()
        _client(graph).create_event("cal", outlook.NewEvent("Play", _DAY, _DAY))
        self.assertNotIn("transactionId", graph.creations()[0])

    def test_a_lost_reply_is_retried_without_a_second_event(self) -> None:
        graph = _fake()
        graph.lost_replies = 1
        _client(graph).create_event(
            "cal", outlook.NewEvent("Play", _DAY, _DAY, request_id="abc")
        )
        self.assertEqual(len(graph.creations()), 2)
        self.assertEqual(len(graph.events["cal"]), 1)

    def test_without_a_request_id_a_failure_is_not_retried(self) -> None:
        graph = _fake()
        graph.lost_replies = 1
        with self.assertRaises(outlook.OutlookError):
            _client(graph).create_event(
                "cal", outlook.NewEvent("Play", _DAY, _DAY)
            )
        self.assertEqual(len(graph.creations()), 1)

    def test_a_read_only_calendar_is_explained(self) -> None:
        graph = _fake()
        graph.read_only.add("cal")
        with self.assertRaisesRegex(outlook.OutlookError, "would not allow"):
            _client(graph).create_event(
                "cal", outlook.NewEvent("Play", _DAY, _DAY)
            )

    def test_signed_out_means_sign_in_again(self) -> None:
        client = outlook.GraphClient(SignedOutToken(), _fake().client())
        with self.assertRaises(outlook.NeedsSignInError):
            client.create_event("cal", outlook.NewEvent("Play", _DAY, _DAY))


class PermissionTest(unittest.TestCase):
    def test_sign_in_asks_to_write_the_calendar(self) -> None:
        self.assertIn("Calendars.ReadWrite", outlook.SCOPES)


if __name__ == "__main__":
    unittest.main()
