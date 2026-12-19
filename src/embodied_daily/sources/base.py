from __future__ import annotations

import re
import time
from typing import Protocol

from ..clock import Clock, to_utc_iso
from ..config import SourceSpec
from ..http import HttpClient, HttpError
from ..models import FetchResult, RawRecord, SourceStatus


class SourceConnector(Protocol):
    def fetch(
        self,
        spec: SourceSpec,
        http: HttpClient,
        clock: Clock,
    ) -> FetchResult: ...


_TAG_RE = re.compile(r"<[^>]{1,200}>")


def clean_text(value: str | None, limit: int = 8000) -> str:
    if not value:
        return ""
    without_tags = _TAG_RE.sub(" ", value)
    return re.sub(r"\s+", " ", without_tags).strip()[:limit]


def error_result(
    spec: SourceSpec,
    error: Exception,
    started: float,
    request_urls: tuple[str, ...],
) -> FetchResult:
    if isinstance(error, HttpError):
        code = error.error_code
        message = str(error)
        status = error.status
        attempts = error.attempts
        retry_after = error.retry_after
    else:
        code = "parse_error"
        message = "来源响应解析失败"
        status = None
        attempts = 1
        retry_after = None
    mapping = {
        "timeout": SourceStatus.TIMEOUT,
        "rate_limited": SourceStatus.RATE_LIMITED,
        "parse_error": SourceStatus.PARSE_ERROR,
    }
    return FetchResult(
        source_id=spec.id,
        source_name=spec.name,
        status=mapping.get(code, SourceStatus.HTTP_ERROR),
        error_code=code,
        error_message=message,
        request_urls=request_urls,
        attempts=attempts,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        http_status=status,
        retry_after=retry_after,
    )


def success_result(
    spec: SourceSpec,
    records: list[RawRecord],
    started: float,
    request_urls: tuple[str, ...],
    attempts: int,
    clock: Clock,
    response_sha256: str = "",
) -> FetchResult:
    return FetchResult(
        source_id=spec.id,
        source_name=spec.name,
        status=SourceStatus.OK if records else SourceStatus.EMPTY,
        records=tuple(records),
        request_urls=request_urls,
        attempts=attempts,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        fetched_at=to_utc_iso(clock.now_utc()),
        response_sha256=response_sha256,
    )
