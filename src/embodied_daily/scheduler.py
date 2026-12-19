from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .clock import Clock, SystemClock
from .config import AppConfig
from .models import RunOutcome, RunRequest


def _timezone(config: AppConfig) -> ZoneInfo:
    return ZoneInfo(config.project.timezone)


def parse_daily_time(value: str) -> time:
    hour_text, minute_text = value.split(":", 1)
    return time(hour=int(hour_text), minute=int(minute_text))


class Scheduler:
    def __init__(self, config: AppConfig, runner, clock: Clock | None = None, notifier=None):
        self.config = config
        self.runner = runner
        self.clock = clock or SystemClock()
        self.notifier = notifier
        self.daily_time = parse_daily_time(config.schedule.daily_at)
        self.timezone = _timezone(config)

    def now_local(self) -> datetime:
        return self.clock.now_local(self.config.project.timezone)

    def next_trigger(self, now: datetime | None = None) -> datetime:
        current = now.astimezone(self.timezone) if now else self.now_local()
        candidate = datetime.combine(current.date(), self.daily_time, tzinfo=self.timezone)
        if candidate <= current:
            next_day = current.date() + timedelta(days=1)
            candidate = datetime.combine(next_day, self.daily_time, tzinfo=self.timezone)
        return candidate

    def due_date(self, now: datetime | None = None) -> date | None:
        current = now.astimezone(self.timezone) if now else self.now_local()
        scheduled = datetime.combine(current.date(), self.daily_time, tzinfo=self.timezone)
        return current.date() if current >= scheduled else None

    def run_due(self, now: datetime | None = None) -> RunOutcome | None:
        due = self.due_date(now)
        if due is None:
            return None
        outcome = self.runner.run(
            RunRequest(
                run_date=due.isoformat(),
                mode=self.config.run.mode,
                scheduled=True,
            )
        )
        if outcome and outcome.status != "FAILED" and self.notifier:
            try:
                self.notifier.notify_export(outcome.run_id)
            except Exception as exc:  # noqa: BLE001
                print(f"[scheduler] 推送失败: {exc}")
        return outcome

    def wait_for_trigger(self, target: datetime, max_sleep: float = 30.0) -> None:
        while True:
            remaining = (target - self.now_local()).total_seconds()
            if remaining <= 0:
                return
            self.clock.sleep(min(remaining, max_sleep))

    def run_forever(self, *, max_iterations: int | None = None) -> None:
        iterations = 0
        while max_iterations is None or iterations < max_iterations:
            target = self.next_trigger()
            self.wait_for_trigger(target)
            self.run_due(self.now_local())
            iterations += 1