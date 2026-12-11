"""Tests for adding a school event to the calendar from the School tab."""

import datetime
import html
import pathlib
import re
import tempfile
import unittest

import httpx
import pydantic
from fastapi import testclient

from diary_app import app as diary_app
from diary_app import calendar_sync, config, db, outlook, people, school
from tests import support
from tests.graph_fake import FakeGraph, SignedOutToken, StaticToken
from tests.school_fake import (
    CALENDAR_URL,
    FakeSchool,
    calendar,
    public,
    vevent,
)

_PIN = "4321"
_TODAY = datetime.date(2030, 1, 8)  # a Tuesday
_SETTINGS = "/settings?section=school"


class _Case(unittest.TestCase):
    connected = True

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.database = pathlib.Path(tmp.name) / "diary.db"
        self.graph = FakeGraph(
            calendars={"fam": "Family diary", "work": "Work"},
            events={"fam": [], "work": []},
        )
        school_site = FakeSchool(
            {
                "/feed.ics": calendar(
                    vevent("day@x", "Training day", "20300114"),
                    vevent("play@x", "School play", "20300115T133000"),
                )
            }
        )
        settings = config.Settings(
            household_pin=pydantic.SecretStr(_PIN),
            session_secret=pydantic.SecretStr(
                "school-add-web-test-secret-0123456789"
            ),
            database_path=self.database,
        )
        graph = outlook.GraphClient(
            StaticToken(), self.graph.client(), sleep=lambda _s: None
        )
        self.app = diary_app.create_app(
            settings,
            graph=graph if self.connected else None,
            http_client=school_site.client(),
            resolve=public,
            today=lambda: _TODAY,
        )
        self.client = testclient.TestClient(self.app, follow_redirects=False)
        self.client.post("/login", data={"pin": _PIN})
        self.conn = db.connect(self.database)
        self.addCleanup(self.conn.close)
        people.add_person(self.conn, "Sam", "Child", "#24508F")
        self.sam = people.list_people(self.conn)[-1]
        self.client.post(
            "/settings/school",
            data={"calendar_url": CALENDAR_URL, "news_url": ""},
        )
        self.client.post("/settings/school/sync")
        calendar_sync.sync(
            self.conn, graph, datetime.datetime(2030, 1, 8, 12, 0)
        )
        self.tick("fam")

    def tick(self, *ids: str) -> None:
        calendar_sync.set_selected(self.conn, ids)

    def page(self, path: str = "/school") -> str:
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, response.text)
        return str(response.text)

    def add(self, **changes: str) -> httpx.Response:
        data = {"uid": "day@x", "person": str(self.sam.id), "copies": "0"}
        response: httpx.Response = self.client.post(
            "/school/add", data=data | changes
        )
        return response

    def rows(self) -> dict[str, str]:
        """Each event on the page: its title to its HTML."""
        found = re.findall(
            r'<li class="school-event".*?</li>', self.page(), re.DOTALL
        )
        return {
            title: row
            for row in found
            for title in ("Training day", "School play")
            if title in row
        }


class AddingTest(_Case):
    def test_each_event_offers_to_add_it_for_someone(self) -> None:
        for title, row in self.rows().items():
            with self.subTest(title=title):
                self.assertIn('action="/school/add"', row)
                self.assertIn(">Add</summary>", row)
                self.assertIn(f'<option value="{self.sam.id}">Sam', row)
                self.assertIn(">Family</option>", row)
                self.assertIn("Family diary", row)  # says where it will go

    def test_adding_puts_it_in_outlook_and_comes_back_to_it(self) -> None:
        response = self.add()
        self.assertEqual(response.status_code, 303, response.text)
        self.assertEqual(
            [c["subject"] for c in self.graph.creations()],
            ["Sam : Training day"],
        )
        page, anchor = response.headers["location"].split("#")
        self.assertEqual(page, "/school")
        self.assertIn(f'id="{anchor}"', self.rows()["Training day"])

    def test_it_then_says_added(self) -> None:
        self.add()
        rows = self.rows()
        self.assertIn("Added \N{CHECK MARK}", rows["Training day"])
        self.assertIn('name="copies" value="1"', rows["Training day"])
        self.assertIn("Add it again", rows["Training day"])
        self.assertNotIn("Added \N{CHECK MARK}", rows["School play"])

    def test_it_shows_on_the_calendar_tab_at_once(self) -> None:
        self.add()
        self.assertIn("Training day", self.page("/calendar?week=2030-01-14"))

    def test_with_no_calendar_ticked_it_says_what_to_do(self) -> None:
        self.tick()
        page = self.page()
        self.assertNotIn('action="/school/add"', page)
        self.assertIn('href="/settings?section=calendar"', page)

    def test_it_needs_the_pin(self) -> None:
        self.client.post("/logout")
        self.assertEqual(self.add().headers["location"], "/login")
        self.assertEqual(self.graph.creations(), [])


class RefusedTest(_Case):
    def assert_refused(self, response: httpx.Response, words: str) -> None:
        self.assertGreaterEqual(response.status_code, 400)
        self.assertIn(words, html.unescape(response.text))
        self.assertIn('href="/school"', response.text)

    def test_a_read_only_calendar(self) -> None:
        self.graph.read_only.add("fam")
        self.assert_refused(self.add(), "would not allow")
        self.assertEqual(school.added(self.conn), {})

    def test_signed_out_of_outlook(self) -> None:
        self.app.state.graph = outlook.GraphClient(
            SignedOutToken(), self.graph.client()
        )
        self.assert_refused(self.add(), "diary-app login-outlook")

    def test_an_event_the_school_has_removed(self) -> None:
        self.assert_refused(self.add(uid="gone"), "no longer")

    def test_a_person_who_does_not_exist(self) -> None:
        for person in ("999", "", "Sam"):
            with self.subTest(person=person):
                self.assert_refused(self.add(person=person), "who it is for")
        self.assertEqual(self.graph.creations(), [])

    def test_a_garbled_count(self) -> None:
        self.assert_refused(self.add(copies="lots"), "try again")
        self.assertEqual(self.graph.creations(), [])


class NotConnectedTest(_Case):
    connected = False

    def test_there_is_nothing_to_press(self) -> None:
        page = self.page()
        self.assertIn("Training day", page)
        self.assertNotIn('action="/school/add"', page)

    def test_a_stale_form_is_refused(self) -> None:
        response = self.add()
        self.assertEqual(response.status_code, 400)
        self.assertIn("not connected", response.text)


class WhichCalendarSettingTest(_Case):
    def test_with_one_calendar_there_is_nothing_to_choose(self) -> None:
        self.assertNotIn(
            'action="/settings/school/calendar"', self.page(_SETTINGS)
        )

    def test_with_two_the_choice_is_offered_and_kept(self) -> None:
        self.tick("fam", "work")
        self.assertIn(
            'action="/settings/school/calendar"', self.page(_SETTINGS)
        )
        response = self.client.post(
            "/settings/school/calendar", data={"calendar": "work"}
        )
        self.assertEqual(response.headers["location"], _SETTINGS)
        self.assertIn('<option value="work" selected>', self.page(_SETTINGS))
        self.add()
        self.assertEqual(len(self.graph.events["work"]), 1)

    def test_an_unticked_calendar_cannot_be_chosen(self) -> None:
        response = self.client.post(
            "/settings/school/calendar", data={"calendar": "work"}
        )
        self.assertEqual(response.status_code, 400)


class Ios9SafetyTest(_Case):
    def test_adding_uses_plain_post_forms(self) -> None:
        self.tick("fam", "work")
        self.add()
        for url in ("/school", _SETTINGS):
            with self.subTest(url=url):
                page = self.page(url)
                support.assert_only_app_script(self, page, url)
                self.assertNotIn("onclick", page)
                self.assertNotIn("onchange", page)
                for form in re.findall(r"<form[^>]*>", page):
                    self.assertIn('method="post"', form)


if __name__ == "__main__":
    unittest.main()
