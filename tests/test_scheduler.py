from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from embodied_daily.cli import main
from embodied_daily.config import load_config
from embodied_daily.models import RunRequest
from embodied_daily.pipeline.runner import DailyWorkflowRunner
from embodied_daily.repository import Repository
from embodied_daily.scheduler import Scheduler

from support import FakeClock
from test_end_to_end import base_config


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SHANGHAI = ZoneInfo("Asia/Shanghai")


class SchedulerTests(unittest.TestCase):
    def make(self, schedule: str = "08:00", now: datetime | None = None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        payload = base_config()
        payload["schedule"]["daily_at"] = schedule
        payload["storage"] = {
            "database_path": str(directory / "state.sqlite3"),
            "export_dir": str(directory / "exports"),
            "fixture_dir": str(PROJECT_ROOT / "fixtures" / "sources"),
        }
        path = directory / "config.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        config = load_config(path)
        clock = FakeClock(now or datetime(2026, 12, 18, 7, 30, tzinfo=SHANGHAI))
        repo = Repository(config.storage.database_path, clock=clock)
        runner = DailyWorkflowRunner(
            config,
            repo,
            clock=clock,
            project_root=PROJECT_ROOT,
        )
        return config, clock, repo, runner, Scheduler(config, runner, clock)

    def test_next_trigger_before_and_at_schedule(self) -> None:
        _, _, _, _, scheduler = self.make(now=datetime(2026, 12, 18, 7, 30, tzinfo=SHANGHAI))
        self.assertEqual(
            scheduler.next_trigger(),
            datetime(2026, 12, 18, 8, 0, tzinfo=SHANGHAI),
        )
        at_schedule = datetime(2026, 12, 18, 8, 0, tzinfo=SHANGHAI)
        self.assertEqual(
            scheduler.next_trigger(at_schedule),
            datetime(2026, 12, 19, 8, 0, tzinfo=SHANGHAI),
        )

    def test_due_date_is_none_before_schedule_and_today_after(self) -> None:
        _, _, _, _, scheduler = self.make(now=datetime(2026, 12, 18, 7, 30, tzinfo=SHANGHAI))
        self.assertIsNone(scheduler.due_date())
        due = scheduler.due_date(datetime(2026, 12, 18, 8, 1, tzinfo=SHANGHAI))
        self.assertEqual(due.isoformat(), "2026-12-18")

    def test_midnight_boundary_uses_project_timezone_not_utc_date(self) -> None:
        _, _, _, _, scheduler = self.make(
            now=datetime(2026, 12, 18, 23, 59, tzinfo=SHANGHAI),
        )
        self.assertEqual(scheduler.due_date().isoformat(), "2026-12-18")
        self.assertEqual(
            scheduler.next_trigger(),
            datetime(2026, 12, 19, 8, 0, tzinfo=SHANGHAI),
        )

    def test_run_due_twice_is_idempotent(self) -> None:
        _, clock, repo, _, scheduler = self.make(
            now=datetime(2026, 12, 18, 8, 1, tzinfo=SHANGHAI),
        )
        first = scheduler.run_due()
        second = scheduler.run_due()
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(first.run_id, second.run_id)
        self.assertFalse(first.reused)
        self.assertTrue(second.reused)
        self.assertEqual(len(repo.list_runs()), 1)

    def test_wait_slices_sleep_and_eventually_returns(self) -> None:
        _, clock, _, _, scheduler = self.make(
            now=datetime(2026, 12, 18, 7, 59, 40, tzinfo=SHANGHAI),
        )
        target = datetime(2026, 12, 18, 8, 0, tzinfo=SHANGHAI)
        scheduler.wait_for_trigger(target, max_sleep=10)
        self.assertEqual(sum(clock.sleeps), 20)
        self.assertGreaterEqual(clock.now_local("Asia/Shanghai"), target)

    def test_cli_validate_help_and_list(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        payload = base_config()
        payload["storage"] = {
            "database_path": str(directory / "state.sqlite3"),
            "export_dir": str(directory / "exports"),
            "fixture_dir": str(PROJECT_ROOT / "fixtures" / "sources"),
        }
        path = directory / "config.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        import contextlib
        import io

        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(main(["validate", "--config", str(path), "--json"]), 0)
            self.assertEqual(main(["list", "--config", str(path), "--json"]), 0)
        lines = [json.loads(line) for line in output.getvalue().strip().splitlines()]
        self.assertTrue(lines[0]["ok"])
        self.assertEqual(lines[1], [])


if __name__ == "__main__":
    unittest.main()
