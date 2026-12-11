"""Tests for the School tab and its section of Settings."""

import datetime
import pathlib
import re
import tempfile
import unittest

import pydantic
from fastapi import testclient

from diary_app import app as diary_app
from diary_app import config, db, school
from tests import support
from tests.school_fake import (
    CALENDAR_URL,
    HOST,
    NEWS_URL,
    FakeSchool,
    article_page,
    calendar,
    item,
    news_page,
    public,
    vevent,
)

_PIN = "4321"
_TODAY = datetime.date(2030, 1, 8)  # a Tuesday
_SETTINGS = "/settings?section=school"


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.database = pathlib.Path(tmp.name) / "diary.db"
        self.fake = FakeSchool(
            {
                "/feed.ics": calendar(
                    vevent("a", "Training day", "20300114"),
                    vevent(
                        "b",
                        "Class assembly",
                        "20300204T091500",
                        end="20300204T100000",
                    ),
                    vevent("c", "Book week", "20300304", end="20300309"),
                    vevent("old", "Last year", "20290601"),
                ),
                "/News/Latest": news_page(
                    item("Trip", "Tuesday 8 January 2030", "The trip"),
                    item("Menu", "Monday 7 January 2030", "Lunch menu"),
                ),
                "/News/Trip": article_page(
                    "The trip", "<p>Bring a coat.</p><p>And a hat.</p>"
                ),
                "/News/Menu": article_page(
                    "Lunch menu",
                    '<p><a href="/docs/menu.pdf">menu.pdf</a></p>',
                ),
            }
        )
        settings = config.Settings(
            household_pin=pydantic.SecretStr(_PIN),
            session_secret=pydantic.SecretStr(
                "school-web-test-secret-0123456789"
            ),
            database_path=self.database,
        )
        self.app = diary_app.create_app(
            settings,
            http_client=self.fake.client(),
            resolve=public,
            today=lambda: _TODAY,
        )
        self.client = testclient.TestClient(self.app, follow_redirects=False)
        self.client.post("/login", data={"pin": _PIN})

    def save(
        self, calendar_url: str = CALENDAR_URL, news: str = NEWS_URL
    ) -> None:
        response = self.client.post(
            "/settings/school",
            data={"calendar_url": calendar_url, "news_url": news},
        )
        self.assertEqual(response.status_code, 303, response.text)
        self.assertEqual(response.headers["location"], _SETTINGS)

    def sync(self) -> None:
        response = self.client.post("/settings/school/sync")
        self.assertEqual(response.status_code, 303, response.text)
        self.assertEqual(response.headers["location"], _SETTINGS)

    def page(self, path: str = "/school") -> str:
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, response.text)
        return str(response.text)

    def post_url(self, title: str) -> str:
        conn = db.connect(self.database)
        self.addCleanup(conn.close)
        post = next(p for p in school.news(conn) if p.title == title)
        return f"/school/post?id={post.id}"


class SchoolPageTest(_Case):
    def test_the_menu_has_a_school_tab(self) -> None:
        self.assertIn('href="/school"', self.page("/home"))
        self.assertIn('href="/school" aria-current="page"', self.page())

    def test_it_needs_the_pin(self) -> None:
        self.client.post("/logout")
        for path in ("/school", "/school/post?id=1"):
            response = self.client.get(path)
            self.assertEqual(response.headers["location"], "/login", path)

    def test_before_setup_it_says_where_to_set_it_up(self) -> None:
        html = self.page()
        self.assertIn(f'href="{_SETTINGS}"', html)
        self.assertNotIn("Coming up", html)

    def test_events_are_listed_by_month_from_today(self) -> None:
        self.save()
        self.sync()
        html = self.page()
        order = [
            html.index(text)
            for text in (
                "January",
                "Training day",
                "February",
                "Class assembly",
                "March",
                "Book week",
            )
        ]
        self.assertEqual(order, sorted(order))
        self.assertIn("Mon 14", html)
        self.assertIn("9:15am", html)
        self.assertIn("to Fri 8", html)  # Book week's last day
        self.assertNotIn("Last year", html)

    def test_news_headlines_link_to_pages_inside_the_app(self) -> None:
        self.save()
        self.sync()
        html = self.page()
        self.assertIn(f'href="{self.post_url("The trip")}"', html)
        self.assertLess(html.index("The trip"), html.index("Lunch menu"))
        self.assertNotIn(f'href="https://{HOST}', html)

    def test_a_post_shows_its_words_and_a_way_back(self) -> None:
        self.save()
        self.sync()
        html = self.page(self.post_url("The trip"))
        self.assertIn("<p>Bring a coat.</p>", html)
        self.assertIn("<p>And a hat.</p>", html)
        self.assertIn("Tuesday 8 January", html)
        self.assertIn('href="/school"', html)

    def test_attachments_are_links_for_phones_only(self) -> None:
        self.save()
        self.sync()
        html = self.page(self.post_url("Lunch menu"))
        links = re.search(
            r'<div class="post-links phone-only">(.*?)</div>', html, re.DOTALL
        )
        assert links is not None
        self.assertIn(f'href="https://{HOST}/docs/menu.pdf"', links.group(1))
        self.assertIn('class="muted tablet-only"', html)
        self.assertIn("on your phone", html)

    def test_a_post_that_has_gone_says_so(self) -> None:
        response = self.client.get("/school/post?id=999")
        self.assertEqual(response.status_code, 404)
        self.assertIn('href="/school"', response.text)

    def test_a_failed_sync_is_shown_on_the_page(self) -> None:
        self.fake.broken.add("/feed.ics")
        self.save()
        self.sync()
        self.assertIn("Calendar: The site answered", self.page())

    def test_the_schools_words_are_never_treated_as_html(self) -> None:
        self.fake.pages["/feed.ics"] = calendar(
            vevent("x", "<b>bold</b>", "20300114")
        )
        self.save()
        self.sync()
        html = self.page()
        self.assertNotIn("<b>bold</b>", html)
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", html)


class SchoolSettingsTest(_Case):
    def test_saved_addresses_are_shown_again(self) -> None:
        self.save()
        html = self.page(_SETTINGS)
        self.assertIn(f'value="{CALENDAR_URL}"', html)
        self.assertIn(f'value="{NEWS_URL}"', html)
        self.assertIn("Not synced yet", html)

    def test_sync_now_says_when_it_ran(self) -> None:
        self.save()
        self.sync()
        self.assertIn("Synced today", self.page(_SETTINGS))

    def test_a_bad_address_is_refused_with_a_reason(self) -> None:
        response = self.client.post(
            "/settings/school",
            data={"calendar_url": "nonsense", "news_url": ""},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Use a web address", response.text)


class Ios9SafetyTest(_Case):
    def test_only_the_one_app_script_and_plain_post_forms(self) -> None:
        self.save()
        self.sync()
        for url in ("/school", self.post_url("The trip"), _SETTINGS):
            with self.subTest(url=url):
                html = self.page(url)
                support.assert_only_app_script(self, html, url)
                self.assertNotIn("onclick", html)
                for form in re.findall(r"<form[^>]*>", html):
                    self.assertIn('method="post"', form)


if __name__ == "__main__":
    unittest.main()
