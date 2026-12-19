from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from embodied_daily.http import HttpResponse, HttpError


class FakeClock:
    def __init__(self, start: datetime | None = None):
        self.current = start or datetime(2026, 12, 18, 0, 0, tzinfo=timezone.utc)
        self.sleeps: list[float] = []

    def now_utc(self) -> datetime:
        return self.current

    def now_local(self, timezone_name: str):
        from zoneinfo import ZoneInfo

        return self.current.astimezone(ZoneInfo(timezone_name))

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.current += timedelta(seconds=seconds)


@dataclass
class ResponseSpec:
    status: int = 200
    headers: dict[str, str] | None = None
    body: bytes = b""
    error: Exception | None = None


class ScriptedTransport:
    def __init__(self, responses: list[ResponseSpec]):
        self.responses = list(responses)
        self.calls: list[tuple[str, str, dict[str, str]]] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        timeout: float,
        body: bytes | None = None,
    ):
        self.calls.append((method, url, dict(headers)))
        if not self.responses:
            raise AssertionError("没有预设的 HTTP 响应")
        response = self.responses.pop(0)
        if response.error:
            raise response.error
        return response.status, dict(response.headers or {}), response.body


class FakeHttp:
    def __init__(self, responses: dict[str, bytes | Exception]):
        self.responses = dict(responses)
        self.calls: list[tuple[str, dict[str, str]]] = []

    def request(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        method: str = "GET",
        **_: object,
    ) -> HttpResponse:
        self.calls.append((url, dict(headers or {})))
        value = self.responses[url]
        if isinstance(value, Exception):
            raise value
        return HttpResponse(status=200, headers={"content-type": "text/plain; charset=utf-8"}, body=value, url=url)
