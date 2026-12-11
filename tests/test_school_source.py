"""Tests for reading a school's calendar feed and news pages."""

import datetime
import unittest

from diary_app import school_source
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

_ARTICLE_URL = f"https://{HOST}/News/Trip"


def _events(*raw: str) -> list[school_source.SourceEvent]:
    fake = FakeSchool({"/feed.ics": calendar(*raw)})
    return fake.site().events(CALENDAR_URL)


def _article(body: str) -> school_source.Article:
    fake = FakeSchool({"/News/Trip": article_page("The trip", body)})
    return fake.site().article(_ARTICLE_URL)


class CalendarFeedTest(unittest.TestCase):
    def test_a_date_with_no_end_is_one_whole_day(self) -> None:
        (event,) = _events(vevent("a", "Training day", "20300114"))
        self.assertTrue(event.all_day)
        self.assertEqual(event.start, datetime.datetime(2030, 1, 14))
        self.assertEqual(event.end, datetime.datetime(2030, 1, 15))

    def test_a_run_of_days_ends_after_its_last_day(self) -> None:
        (event,) = _events(vevent("a", "Book week", "20300114", end="20300119"))
        self.assertEqual(event.end, datetime.datetime(2030, 1, 19))

    def test_a_timed_event(self) -> None:
        (event,) = _events(
            vevent(
                "a",
                "Assembly",
                "20300114T091500",
                end="20300114T100000",
                url="https://school.example.org/Diary/Assembly",
            )
        )
        self.assertFalse(event.all_day)
        self.assertEqual(event.uid, "a")
        self.assertEqual(event.start, datetime.datetime(2030, 1, 14, 9, 15))
        self.assertEqual(event.end, datetime.datetime(2030, 1, 14, 10, 0))
        self.assertEqual(event.url, "https://school.example.org/Diary/Assembly")

    def test_a_timed_event_with_no_end_ends_as_it_starts(self) -> None:
        (event,) = _events(vevent("a", "Bake sale", "20300114T153000"))
        self.assertEqual(event.end, event.start)

    def test_utc_times_become_household_times(self) -> None:
        (event,) = _events(vevent("a", "Sports day", "20300714T130000Z"))
        self.assertEqual(event.start, datetime.datetime(2030, 7, 14, 14, 0))

    def test_stray_spaces_in_a_title_are_tidied(self) -> None:
        (event,) = _events(vevent("a", " Class  assembly ", "20300114"))
        self.assertEqual(event.title, "Class assembly")

    def test_entries_without_a_date_or_a_title_are_left_out(self) -> None:
        events = _events(
            vevent("a", "No date", ""),
            vevent("b", "", "20300114"),
            vevent("c", "Kept", "20300114"),
        )
        self.assertEqual([e.title for e in events], ["Kept"])

    def test_a_web_page_is_not_a_calendar(self) -> None:
        fake = FakeSchool({"/feed.ics": "<html>Sorry</html>"})
        with self.assertRaisesRegex(school_source.SourceError, "calendar"):
            fake.site().events(CALENDAR_URL)

    def test_a_failed_fetch_is_reported(self) -> None:
        with self.assertRaisesRegex(school_source.SourceError, "404"):
            FakeSchool().site().events(CALENDAR_URL)


class NewsListTest(unittest.TestCase):
    def test_reads_each_post_in_page_order(self) -> None:
        fake = FakeSchool(
            {
                "/News/Latest": news_page(
                    item(
                        "Trip",
                        "Tuesday 8 January 2030",
                        "The trip &#8211; Friday",
                        "Dear all,",
                    ),
                    item("Lunch", "Monday 7 January 2030", "Lunch menu"),
                )
            }
        )
        trip, lunch = fake.site().headlines(NEWS_URL)
        self.assertEqual(trip.url, _ARTICLE_URL)
        self.assertEqual(trip.title, "The trip \N{EN DASH} Friday")
        self.assertEqual(trip.posted, datetime.date(2030, 1, 8))
        self.assertEqual(trip.summary, "Dear all,")
        self.assertEqual(lunch.summary, "")

    def test_links_to_other_sites_are_left_out(self) -> None:
        elsewhere = item("x", "Tuesday 8 January 2030", "Elsewhere").replace(
            "/News/x", "https://other.example.com/x"
        )
        fake = FakeSchool(
            {
                "/News/Latest": news_page(
                    elsewhere,
                    item("Trip", "Tuesday 8 January 2030", "The trip"),
                )
            }
        )
        self.assertEqual(
            [h.title for h in fake.site().headlines(NEWS_URL)], ["The trip"]
        )

    def test_a_page_laid_out_differently_is_reported(self) -> None:
        fake = FakeSchool({"/News/Latest": "<html><p>New design!</p></html>"})
        with self.assertRaisesRegex(school_source.SourceError, "news page"):
            fake.site().headlines(NEWS_URL)


class ArticleTest(unittest.TestCase):
    def test_keeps_the_words_as_plain_paragraphs(self) -> None:
        article = _article(
            "<p>Dear all,</p><p>&nbsp;</p>"
            "<p>The trip is on <strong>Friday</strong>.<br>Bring a coat.</p>"
            "<ul><li>Packed lunch</li></ul>"
            "<script>alert(1)</script>"
        )
        self.assertEqual(
            article.paragraphs,
            (
                "Dear all,",
                "The trip is on Friday.",
                "Bring a coat.",
                "Packed lunch",
            ),
        )

    def test_a_post_that_is_only_an_attachment(self) -> None:
        article = _article(
            '<object data="/docs/menu.pdf"></object>'
            '<p><a class="button-PDF" href="/docs/menu.pdf">menu.pdf</a></p>'
        )
        self.assertEqual(article.paragraphs, ())
        self.assertEqual(
            article.links,
            (school_source.Link("menu.pdf", f"https://{HOST}/docs/menu.pdf"),),
        )

    def test_ordinary_links_stay_in_the_text_and_are_listed(self) -> None:
        article = _article(
            '<p>Book <a href="https://tickets.example.com/x">here</a> now.</p>'
            '<p><a href="javascript:alert(1)">bad</a></p>'
        )
        self.assertEqual(article.paragraphs, ("Book here now.", "bad"))
        self.assertEqual(
            [link.url for link in article.links],
            ["https://tickets.example.com/x"],
        )

    def test_a_page_with_no_article_is_reported(self) -> None:
        fake = FakeSchool({"/News/Trip": "<html><p>Gone</p></html>"})
        with self.assertRaises(school_source.SourceError):
            fake.site().article(_ARTICLE_URL)


if __name__ == "__main__":
    unittest.main()
