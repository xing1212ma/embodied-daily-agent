from __future__ import annotations

import time
import hashlib
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from ..clock import Clock, to_utc_iso
from ..config import SourceSpec
from ..http import HttpClient
from ..models import FetchResult, RawRecord
from .base import clean_text, error_result, success_result


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(element: ET.Element, names: set[str]) -> str:
    for child in element:
        if _local_name(child.tag).lower() in names:
            return "".join(child.itertext()).strip()
    return ""


def _normalize_feed_date(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    try:
        parsed = parsedate_to_datetime(value)
        return to_utc_iso(parsed)
    except (TypeError, ValueError, OverflowError):
        try:
            return to_utc_iso(__import__("datetime").datetime.fromisoformat(value.replace("Z", "+00:00")))
        except ValueError:
            return ""


class RssConnector:
    def fetch(self, spec: SourceSpec, http: HttpClient, clock: Clock) -> FetchResult:
        started = time.monotonic()
        try:
            response = http.request(spec.url, headers={"Accept": "application/atom+xml, application/rss+xml, text/xml"})
            root = ET.fromstring(response.text)
            entries = [element for element in root.iter() if _local_name(element.tag).lower() in {"item", "entry"}]
            records: list[RawRecord] = []
            for entry in entries[: spec.max_results]:
                title = clean_text(_child_text(entry, {"title"}), 1000)
                description = clean_text(
                    _child_text(entry, {"description", "summary", "content", "encoded"}),
                    8000,
                )
                link = ""
                for child in entry:
                    if _local_name(child.tag).lower() == "link":
                        candidate = child.attrib.get("href") or (child.text or "")
                        if child.attrib.get("rel", "alternate") == "alternate":
                            link = candidate.strip()
                            break
                        if not link:
                            link = candidate.strip()
                published = _normalize_feed_date(
                    _child_text(entry, {"pubdate", "published", "issued", "updated"})
                )
                updated = _normalize_feed_date(_child_text(entry, {"updated", "modified"}))
                original_id = clean_text(
                    _child_text(entry, {"guid", "id"}),
                    500,
                )
                categories = tuple(
                    clean_text(category.text or category.attrib.get("term", ""), 100)
                    for category in entry
                    if _local_name(category.tag).lower() in {"category"}
                    and clean_text(category.text or category.attrib.get("term", ""), 100)
                )
                records.append(
                    RawRecord(
                        source_id=spec.id,
                        source_type="rss",
                        source_name=spec.name,
                        content_type="news",
                        original_id=original_id,
                        title=title,
                        description=description,
                        raw_excerpt=description,
                        url=link,
                        published_at=published,
                        updated_at=updated,
                        tags=categories,
                        metadata={
                            "feed_url": spec.url,
                            "guid": original_id,
                            "organization": spec.name,
                        },
                    )
                )
            return success_result(
                spec,
                records,
                started,
                (spec.url,),
                response.attempts,
                clock,
                hashlib.sha256(response.body).hexdigest(),
            )
        except Exception as exc:
            return error_result(spec, exc, started, (spec.url,))
