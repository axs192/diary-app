"""Tests for ``diary-app sync-school``, which a timer runs."""

import contextlib
import datetime
import io
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from diary_app import cli, db, school
from tests.school_fake import (
    CALENDAR_URL,
    FakeSchool,
    calendar,
    vevent,
)

_NOW = datetime.datetime(2030, 1, 8, 12, 0)
_DEPLOY = pathlib.Path(__file__).parent.parent / "deploy"


class SyncSchoolTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db_path = pathlib.Path(tmp.name) / "diary.db"
        self.fake = FakeSchool(
            {"/feed.ics": calendar(vevent("a", "Training day", "20300114"))}
        )

    def configure(self) -> None:
        conn = db.connect(self.db_path)
        school.set_config(conn, CALENDAR_URL, "")
        conn.close()

    def run_cli(self) -> tuple[int, str]:
        out = io.StringIO()
        # No MS_CLIENT_ID: the school needs nothing from Microsoft.
        environment = {"DATABASE_PATH": str(self.db_path)}
        with (
            mock.patch.dict(os.environ, environment, clear=True),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            code = cli.main(["sync-school"], site=self.fake.site(), now=_NOW)
        return code, out.getvalue()

    def test_copies_the_school_calendar_without_outlook(self) -> None:
        self.configure()
        code, said = self.run_cli()
        self.assertEqual(code, 0, said)
        self.assertIn("1 school event", said)
        conn = db.connect(self.db_path)
        self.addCleanup(conn.close)
        self.assertEqual(len(school.upcoming(conn, _NOW.date())), 1)

    def test_with_no_school_set_up_it_does_nothing_and_succeeds(self) -> None:
        code, said = self.run_cli()
        self.assertEqual(code, 0, said)
        self.assertIn("Settings", said)
        self.assertEqual(self.fake.requests, [])

    def test_a_failure_is_reported_in_the_exit_status(self) -> None:
        self.configure()
        self.fake.broken.add("/feed.ics")
        code, said = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("Calendar:", said)


class SchoolTimerTest(unittest.TestCase):
    def test_the_timer_runs_the_school_sync_as_the_diary_user(self) -> None:
        service = (_DEPLOY / "diary-school.service").read_text()
        self.assertIn("diary-app sync-school", service)
        self.assertIn("User=diary", service)
        self.assertIn("ProtectSystem=strict", service)
        timer = (_DEPLOY / "diary-school.timer").read_text()
        self.assertIn("Unit=diary-school.service", timer)
        self.assertIn("OnUnitActiveSec=6h", timer)


if __name__ == "__main__":
    unittest.main()
