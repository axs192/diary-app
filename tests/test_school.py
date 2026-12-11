"""Tests for the diary's copy of the school calendar and news."""

import datetime
import unittest

from diary_app import db, school
from tests.school_fake import (
    CALENDAR_URL,
    HOST,
    NEWS_URL,
    FakeSchool,
    article_page,
    calendar,
    item,
    news_page,
    vevent,
)

NOW = datetime.datetime(2030, 1, 8, 12, 0)  # a Tuesday
TODAY = NOW.date()


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.fake = FakeSchool()
        self.events(vevent("a", "Training day", "20300114"))
        self.posts(("Trip", "Tuesday 8 January 2030", "The trip"))
        school.set_config(self.conn, CALENDAR_URL, NEWS_URL)

    def events(self, *raw: str) -> None:
        self.fake.pages["/feed.ics"] = calendar(*raw)

    def posts(self, *posts: tuple[str, str, str]) -> None:
        """Publishes ``(slug, date, title)`` posts and their articles."""
        self.fake.pages["/News/Latest"] = news_page(
            *(item(*post) for post in posts)
        )
        for slug, _date, title in posts:
            self.fake.pages.setdefault(
                f"/News/{slug}",
                article_page(title, f"<p>About {title}.</p>"),
            )

    def sync(self) -> school.SyncResult:
        return school.sync(self.conn, self.fake.site(), NOW)


class ConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)

    def test_starts_blank(self) -> None:
        self.assertEqual(school.get_config(self.conn), school.Config("", ""))

    def test_saves_trimmed_addresses_and_reads_webcal_as_https(self) -> None:
        school.set_config(
            self.conn, f"  webcal://{HOST}/feed.ics ", f" {NEWS_URL} "
        )
        self.assertEqual(
            school.get_config(self.conn),
            school.Config(CALENDAR_URL, NEWS_URL),
        )

    def test_refuses_something_that_is_not_a_web_address(self) -> None:
        for bad in ("school.example.org", "file:///etc/passwd", "https://"):
            with self.assertRaises(ValueError, msg=bad):
                school.set_config(self.conn, CALENDAR_URL, bad)
        self.assertEqual(school.get_config(self.conn), school.Config("", ""))


class SyncTest(_Case):
    def test_copies_events_and_posts(self) -> None:
        result = self.sync()
        self.assertTrue(result.ok)
        (event,) = school.upcoming(self.conn, TODAY)
        self.assertEqual(event.title, "Training day")
        self.assertTrue(event.all_day)
        (post,) = school.news(self.conn)
        self.assertEqual(post.title, "The trip")
        self.assertEqual(post.posted, TODAY)
        self.assertEqual(post.paragraphs, ("About The trip.",))
        self.assertEqual(school.status(self.conn).synced_at, NOW)

    def test_upcoming_is_today_onwards_in_date_order(self) -> None:
        self.events(
            vevent("later", "Later", "20300201"),
            vevent("past", "Yesterday", "20300107"),
            vevent("week", "Under way", "20300107", end="20300110"),
            vevent("soon", "This morning", "20300108T090000"),
        )
        self.sync()
        self.assertEqual(
            [e.title for e in school.upcoming(self.conn, TODAY)],
            ["Under way", "This morning", "Later"],
        )

    def test_an_article_is_read_once_unless_its_entry_changes(self) -> None:
        self.sync()
        self.sync()
        self.assertEqual(self.fake.requests.count("/News/Trip"), 1)
        self.posts(("Trip", "Tuesday 8 January 2030", "The trip: new time"))
        self.sync()
        self.assertEqual(self.fake.requests.count("/News/Trip"), 2)

    def test_a_post_keeps_its_id_between_syncs(self) -> None:
        self.sync()
        first = school.news(self.conn)[0].id
        self.posts(
            ("Lunch", "Tuesday 8 January 2030", "Lunch"),
            ("Trip", "Tuesday 8 January 2030", "The trip"),
        )
        self.sync()
        self.assertEqual(
            [p.title for p in school.news(self.conn)][1], "The trip"
        )
        self.assertEqual(school.news(self.conn)[1].id, first)
        found = school.get_post(self.conn, first)
        assert found is not None
        self.assertEqual(found.title, "The trip")

    def test_keeps_only_the_newest_ten_posts(self) -> None:
        self.posts(
            *(
                (f"p{n}", "Tuesday 8 January 2030", f"Post {n}")
                for n in range(12)
            )
        )
        self.sync()
        self.assertEqual(
            [p.title for p in school.news(self.conn)],
            [f"Post {n}" for n in range(10)],
        )
        self.assertNotIn("/News/p11", self.fake.requests)

    def test_a_post_that_has_left_the_list_is_removed(self) -> None:
        self.sync()
        old = school.news(self.conn)[0].id
        self.posts(("Lunch", "Tuesday 8 January 2030", "Lunch"))
        self.sync()
        self.assertEqual([p.title for p in school.news(self.conn)], ["Lunch"])
        self.assertIsNone(school.get_post(self.conn, old))

    def test_an_unreadable_article_still_lists_and_is_retried(self) -> None:
        self.fake.broken.add("/News/Trip")
        self.assertTrue(self.sync().ok)
        (post,) = school.news(self.conn)
        self.assertFalse(post.read)
        self.fake.broken.clear()
        self.sync()
        (post,) = school.news(self.conn)
        self.assertTrue(post.read)
        self.assertEqual(post.paragraphs, ("About The trip.",))

    def test_a_broken_calendar_keeps_the_old_events_and_still_reads_news(
        self,
    ) -> None:
        self.sync()
        self.fake.broken.add("/feed.ics")
        self.posts(("Lunch", "Tuesday 8 January 2030", "Lunch"))
        result = self.sync()
        self.assertFalse(result.ok)
        self.assertEqual(len(school.upcoming(self.conn, TODAY)), 1)
        self.assertEqual(school.news(self.conn)[0].title, "Lunch")
        (problem,) = school.status(self.conn).problems
        self.assertIn("Calendar", problem)
        self.assertIn("500", problem)

    def test_a_good_sync_clears_the_problem(self) -> None:
        self.fake.broken.add("/News/Latest")
        self.sync()
        (problem,) = school.status(self.conn).problems
        self.assertIn("News", problem)
        self.fake.broken.clear()
        self.sync()
        self.assertEqual(school.status(self.conn).problems, ())

    def test_with_no_addresses_nothing_is_fetched(self) -> None:
        school.set_config(self.conn, "", "")
        self.assertTrue(self.sync().ok)
        self.assertEqual(self.fake.requests, [])
        self.assertIsNone(school.status(self.conn).synced_at)

    def test_changing_an_address_forgets_what_came_from_the_old_one(
        self,
    ) -> None:
        self.sync()
        school.set_config(self.conn, f"https://{HOST}/other.ics", NEWS_URL)
        self.assertEqual(school.upcoming(self.conn, TODAY), [])
        self.assertEqual(len(school.news(self.conn)), 1)
        school.set_config(self.conn, f"https://{HOST}/other.ics", "")
        self.assertEqual(school.news(self.conn), [])


if __name__ == "__main__":
    unittest.main()
