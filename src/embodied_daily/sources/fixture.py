from __future__ import annotations

import json
import hashlib
import time
from pathlib import Path

from ..clock import Clock
from ..config import SourceSpec
from ..http import HttpClient
from ..models import FetchResult, RawRecord
from .base import error_result, success_result


class FixtureConnector:
    def __init__(self, fixture_dir: Path):
        self.fixture_dir = fixture_dir.resolve()

    def fetch(self, spec: SourceSpec, http: HttpClient, clock: Clock) -> FetchResult:
        started = time.monotonic()
        filename = str(spec.options.get("file", spec.id))
        target = (self.fixture_dir / filename).resolve()
        request_urls = (f"fixture://{filename}",)
        try:
            if self.fixture_dir not in target.parents:
                raise ValueError("夹具路径越界")
            payload = json.loads(target.read_text(encoding="utf-8"))
            entries = payload.get("items", []) if isinstance(payload, dict) else payload
            if not isinstance(entries, list):
                raise ValueError("夹具必须是数组或含 items 数组")
            source_type = str(spec.options.get("source_type", "fixture"))
            records: list[RawRecord] = []
            for entry in entries[: spec.max_results]:
                if not isinstance(entry, dict):
                    continue
                record_source_type = str(entry.get("source_type") or source_type)
                content_type = str(entry.get("content_type") or {
                    "arxiv": "paper",
                    "github": "project",
                    "rss": "news",
                }.get(record_source_type, "news"))
                records.append(
                    RawRecord(
                        source_id=spec.id,
                        source_type=record_source_type,
                        source_name=str(entry.get("source_name") or spec.name),
                        content_type=content_type,
                        original_id=str(entry.get("original_id") or entry.get("id") or ""),
                        title=str(entry.get("title") or ""),
                        description=str(entry.get("description") or entry.get("abstract") or ""),
                        raw_excerpt=str(entry.get("raw_excerpt") or entry.get("description") or entry.get("abstract") or ""),
                        url=str(entry.get("url") or ""),
                        pdf_url=str(entry.get("pdf_url") or ""),
                        published_at=str(entry.get("published_at") or ""),
                        updated_at=str(entry.get("updated_at") or ""),
                        authors=tuple(str(author) for author in entry.get("authors", [])),
                        tags=tuple(str(tag) for tag in entry.get("tags", [])),
                        metadata=dict(entry.get("metadata") or {}),
                    )
                )
            body = target.read_bytes()
            return success_result(
                spec,
                records,
                started,
                request_urls,
                1,
                clock,
                hashlib.sha256(body).hexdigest(),
            )
        except Exception as exc:
            return error_result(spec, exc, started, request_urls)
