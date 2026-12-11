"""Tests for putting a school event on the family calendar."""

import datetime
import unittest

from diary_app import calendar_sync, db, outlook, people, school
from tests.graph_fake import FakeGraph, StaticToken
from tests.school_fake import (
    CALENDAR_URL,
    HOST,
    FakeSchool,
    calendar,
    vevent,
)

_NOW = datetime.datetime(2030, 1, 8, 12, 0)
_TODAY = _NOW.date()
_PAGE = f"https://{HOST}/Calendar/1"


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.graph = FakeGraph(
            calendars={"fam": "Family", "work": "Work"},
            events={"fam": [], "work": []},
        )
        self.client = outlook.GraphClient(
            StaticToken(), self.graph.client(), sleep=lambda _s: None
        )
        calendar_sync.sync(self.conn, self.client, _NOW)
        self.tick("fam")
        self.school = FakeSchool(
            {
                "/feed.ics": calendar(
                    vevent("day", "Training day", "20300114", url=_PAGE),
                    vevent("week", "Book week", "20300304", end="20300309"),
                    vevent(
                        "play",
                        "School play",
                        "20300204T133000",
                        end="20300204T150000",
                    ),
                    vevent("open", "Open evening", "20300205T180000"),
                    vevent(
                        "late",
                        "Disco",
                        "20300206T180000",
                        end="20300206T235900",
                    ),
                )
            }
        )
        school.set_config(self.conn, CALENDAR_URL, "")
        school.sync(self.conn, self.school.site(), _NOW)
        people.add_person(self.conn, "Sam", "Child", "#24508F")
        self.sam = people.list_people(self.conn)[-1]

    def tick(self, *ids: str) -> None:
        calendar_sync.set_selected(self.conn, ids)

    def add(self, uid: str, copies: int = 0) -> None:
        school.add_to_calendar(
            self.conn, self.client, uid, self.sam, _TODAY, copies=copies
        )

    def sent(self) -> dict[str, object]:
        return self.graph.creations()[-1]

    def sent_times(self) -> tuple[str, str]:
        start, end = self.sent()["start"], self.sent()["end"]
        assert isinstance(start, dict)
        assert isinstance(end, dict)
        return start["dateTime"], end["dateTime"]


class AddToCalendarTest(_Case):
    def test_it_is_titled_for_the_person_and_links_to_the_school(self) -> None:
        self.add("day")
        self.assertEqual(self.sent()["subject"], "Sam : Training day")
        self.assertEqual(
            self.sent()["body"], {"contentType": "text", "content": _PAGE}
        )

    def test_all_day_events_stay_all_day(self) -> None:
        self.add("week")
        self.assertTrue(self.sent()["isAllDay"])
        self.assertEqual(
            self.sent_times(),
            ("2030-03-04T00:00:00", "2030-03-09T00:00:00"),
        )

    def test_timed_events_keep_their_times(self) -> None:
        self.add("play")
        self.assertFalse(self.sent()["isAllDay"])
        self.assertEqual(
            self.sent_times(),
            ("2030-02-04T13:30:00", "2030-02-04T15:00:00"),
        )

    def test_a_missing_end_becomes_an_hour(self) -> None:
        self.add("open")
        self.assertEqual(
            self.sent_times(),
            ("2030-02-05T18:00:00", "2030-02-05T19:00:00"),
        )

    def test_an_end_of_one_minute_to_midnight_becomes_an_hour(self) -> None:
        self.add("late")
        self.assertEqual(
            self.sent_times(),
            ("2030-02-06T18:00:00", "2030-02-06T19:00:00"),
        )

    def test_an_unknown_event_is_refused(self) -> None:
        with self.assertRaises(LookupError):
            self.add("nope")

    def test_with_no_calendar_ticked_it_is_refused(self) -> None:
        self.tick()
        with self.assertRaisesRegex(ValueError, "Tick"):
            self.add("day")
        self.assertEqual(self.graph.creations(), [])


class RememberingTest(_Case):
    def test_what_was_added_is_remembered(self) -> None:
        self.assertEqual(school.added(self.conn), {})
        self.add("day")
        self.assertEqual(school.added(self.conn), {"day": 1})

    def test_it_is_still_remembered_after_a_school_sync(self) -> None:
        self.add("day")
        school.sync(self.conn, self.school.site(), _NOW)
        self.assertEqual(school.added(self.conn), {"day": 1})

    def test_sending_the_same_form_twice_adds_it_once(self) -> None:
        self.add("day")
        self.add("day")
        self.assertEqual(len(self.graph.creations()), 1)

    def test_it_can_be_added_again_on_purpose(self) -> None:
        self.add("day")
        self.add("day", copies=1)
        self.assertEqual(len(self.graph.events["fam"]), 2)
        self.assertEqual(school.added(self.conn), {"day": 2})

    def test_trying_again_after_a_lost_reply_adds_it_once(self) -> None:
        self.graph.lost_replies = 3  # every automatic retry is lost too
        with self.assertRaises(outlook.OutlookError):
            self.add("day")
        self.assertEqual(school.added(self.conn), {})
        self.add("day")
        self.assertEqual(len(self.graph.events["fam"]), 1)
        self.assertEqual(school.added(self.conn), {"day": 1})


class WhichCalendarTest(_Case):
    def target(self) -> str:
        found = school.target_calendar(self.conn)
        return found.id if found else ""

    def test_it_is_the_ticked_one(self) -> None:
        self.assertEqual(self.target(), "fam")
        self.add("day")
        self.assertEqual(len(self.graph.events["fam"]), 1)

    def test_none_ticked_means_none(self) -> None:
        self.tick()
        self.assertEqual(self.target(), "")

    def test_with_several_ticked_the_choice_is_used(self) -> None:
        self.tick("fam", "work")
        school.set_target_calendar(self.conn, "work")
        self.add("day")
        self.assertEqual(len(self.graph.events["work"]), 1)
        self.assertEqual(self.graph.events["fam"], [])

    def test_a_choice_since_unticked_is_not_used(self) -> None:
        self.tick("fam", "work")
        school.set_target_calendar(self.conn, "work")
        self.tick("fam")
        self.assertEqual(self.target(), "fam")

    def test_only_a_ticked_calendar_can_be_chosen(self) -> None:
        with self.assertRaises(ValueError):
            school.set_target_calendar(self.conn, "work")


if __name__ == "__main__":
    unittest.main()
