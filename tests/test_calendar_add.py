"""Tests for adding an event to the family calendar."""

import datetime
import unittest

from diary_app import calendar_sync, db, outlook, people
from tests.calendar_support import CALENDAR_ID, NOW, sync_events
from tests.graph_fake import FakeGraph, StaticToken

_TODAY = NOW.date()  # Tuesday 8 January 2030


def _event(
    day: datetime.date, title: str = "Family : Play"
) -> outlook.NewEvent:
    start = datetime.datetime.combine(day, datetime.time.min)
    return outlook.NewEvent(
        title, start, start + datetime.timedelta(days=1), all_day=True
    )


def _client(graph: FakeGraph) -> outlook.GraphClient:
    return outlook.GraphClient(
        StaticToken(), graph.client(), sleep=lambda _s: None
    )


class AddEventTest(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.graph = sync_events(self.conn, [])

    def add(self, day: datetime.date) -> None:
        calendar_sync.add_event(
            self.conn, _client(self.graph), CALENDAR_ID, _event(day), _TODAY
        )

    def titles(self, day: datetime.date) -> list[str]:
        return [
            e.title for e in calendar_sync.events_by_day(self.conn, day, 1)[day]
        ]

    def test_it_is_created_in_outlook(self) -> None:
        self.add(datetime.date(2030, 1, 14))
        self.assertEqual(
            [c["subject"] for c in self.graph.creations()], ["Family : Play"]
        )

    def test_it_shows_in_the_diary_straight_away(self) -> None:
        self.add(datetime.date(2030, 1, 14))
        self.assertEqual(self.titles(datetime.date(2030, 1, 14)), ["Play"])

    def test_the_next_sync_does_not_double_it(self) -> None:
        self.add(datetime.date(2030, 1, 14))
        calendar_sync.sync(self.conn, _client(self.graph), NOW)
        self.assertEqual(self.titles(datetime.date(2030, 1, 14)), ["Play"])

    def test_one_beyond_the_synced_weeks_is_only_in_outlook(self) -> None:
        # The default window ends on Monday 21 January.
        self.add(datetime.date(2030, 3, 4))
        self.assertEqual(len(self.graph.creations()), 1)
        self.assertEqual(self.titles(datetime.date(2030, 3, 4)), [])

    def test_one_on_a_calendar_not_shown_is_not_shown(self) -> None:
        calendar_sync.set_selected(self.conn, [])
        self.add(datetime.date(2030, 1, 14))
        self.assertEqual(len(self.graph.creations()), 1)
        self.assertEqual(self.titles(datetime.date(2030, 1, 14)), [])

    def test_if_outlook_refuses_nothing_is_stored(self) -> None:
        self.graph.read_only.add(CALENDAR_ID)
        with self.assertRaises(outlook.OutlookError):
            self.add(datetime.date(2030, 1, 14))
        self.assertEqual(self.titles(datetime.date(2030, 1, 14)), [])


class TitleForTest(unittest.TestCase):
    def test_the_title_reads_back_as_the_same_person(self) -> None:
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        people.add_person(conn, "Sam", "Child", "#24508F")
        everyone = people.list_people(conn)
        for person in everyone:
            with self.subTest(person=person.name):
                title = calendar_sync.title_for(person, "Trip : Zoo")
                self.assertEqual(title, f"{person.name} : Trip : Zoo")
                parsed = calendar_sync.parse_title(title, everyone)
                self.assertEqual(parsed.person, person)
                self.assertEqual(parsed.title, "Trip : Zoo")


if __name__ == "__main__":
    unittest.main()
