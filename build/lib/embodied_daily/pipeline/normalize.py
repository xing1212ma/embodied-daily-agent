from __future__ import annotations

import hashlib
import re
import urllib.parse
from dataclasses import dataclass

from ..clock import Clock, parse_iso_datetime, to_utc_iso
from ..config import AppConfig
from ..models import ContentItem, Evidence, FetchResult, ItemSource, RawRecord, to_jsonable


@dataclass(frozen=True)
class NormalizationIssue:
    source_id: str
    title: str
    reason: str
    original_url: str = ""


@dataclass(frozen=True)
class NormalizationResult:
    items: list[ContentItem]
    issues: list[NormalizationIssue]


_VERSION_RE = re.compile(r"v\d+$", re.IGNORECASE)
_TRACKING_PREFIX = ("utm_",)
_TRACKING_NAMES = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref_src"}


def canonical_url(value: str) -> str:
    parsed = urllib.parse.urlsplit(value.strip())
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host}:{port}"
    else:
        netloc = host
    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if path != "/":
        path = path.rstrip("/")
    pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    kept = [
        (key, val)
        for key, val in pairs
        if not key.lower().startswith(_TRACKING_PREFIX) and key.lower() not in _TRACKING_NAMES
    ]
    query = urllib.parse.urlencode(sorted(kept))
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def _valid_url(value: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(value)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _stable_id(prefix: str, value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:14]
    return f"{prefix}-{digest}"


def _identifiers(record: RawRecord, normalized_url: str) -> list[str]:
    values: list[str] = []
    metadata = record.metadata
    doi = str(metadata.get("doi") or metadata.get("DOI") or "").strip().lower()
    if doi:
        values.append("doi:" + doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/"))
    arxiv_id = str(metadata.get("arxiv_id") or "").strip()
    if not arxiv_id and record.source_type == "arxiv" and record.original_id:
        arxiv_id = record.original_id
    if arxiv_id:
        arxiv_id = _VERSION_RE.sub("", arxiv_id.rsplit("/", 1)[-1])
    if arxiv_id:
        values.append(f"arxiv:{arxiv_id.lower()}")
    full_name = str(metadata.get("full_name") or "").strip().lower()
    if record.source_type == "github":
        if not full_name and "/" in record.original_id:
            full_name = record.original_id.lower()
        if not full_name:
            parsed = urllib.parse.urlsplit(normalized_url)
            pieces = [piece for piece in parsed.path.split("/") if piece]
            if len(pieces) >= 2:
                full_name = f"{pieces[0]}/{pieces[1]}".lower()
        if full_name:
            values.append(f"github:{full_name}")
    values.append("url:" + normalized_url)
    return list(dict.fromkeys(values))


def _evidence(item_id: str, title: str, description: str, url: str) -> list[Evidence]:
    evidence = [
        Evidence(
            evidence_id=f"{item_id}-title",
            item_id=item_id,
            kind="title",
            locator="title",
            quote=title[:1000],
            url=url,
        )
    ]
    sentences = [part.strip() for part in re.split(r"(?<=[.!?。！？])\s+", description) if part.strip()]
    for index, sentence in enumerate(sentences[:4], start=1):
        evidence.append(
            Evidence(
                evidence_id=f"{item_id}-text-{index}",
                item_id=item_id,
                kind="description",
                locator=f"description.sentence.{index}",
                quote=sentence[:1200],
                url=url,
            )
        )
    return evidence


def _readme_evidence(item_id: str, excerpt: str, url: str) -> list[Evidence]:
    normalized = re.sub(r"\s+", " ", excerpt).strip()
    if not normalized:
        return []
    chunks = [
        chunk.strip()[:1200]
        for chunk in re.split(r"(?<=[.!?。！？])\s+|(?=\n#{1,3}\s)", excerpt)
        if chunk.strip()
    ]
    return [
        Evidence(
            evidence_id=f"{item_id}-readme-{index}",
            item_id=item_id,
            kind="readme",
            locator=f"readme.chunk.{index}",
            quote=chunk,
            url=url,
        )
        for index, chunk in enumerate(chunks[:20], start=1)
    ]


class Normalizer:
    def normalize(
        self,
        fetch_results: list[FetchResult],
        config: AppConfig,
        clock: Clock,
    ) -> NormalizationResult:
        items: list[ContentItem] = []
        issues: list[NormalizationIssue] = []
        collected_at = to_utc_iso(clock.now_utc())
        reliability_by_source = {source.id: source.reliability for source in config.sources}

        for result in fetch_results:
            for record in result.records:
                title = re.sub(r"\s+", " ", record.title).strip()
                description = re.sub(r"\s+", " ", record.description or record.raw_excerpt).strip()
                if not title:
                    issues.append(NormalizationIssue(record.source_id, title, "缺少标题", record.url))
                    continue
                if not _valid_url(record.url):
                    issues.append(NormalizationIssue(record.source_id, title, "缺少有效的 HTTP(S) 原始链接", record.url))
                    continue
                if not description:
                    issues.append(NormalizationIssue(record.source_id, title, "缺少摘要或正文摘录", record.url))
                    continue
                try:
                    normalized_url = canonical_url(record.url)
                except (ValueError, UnicodeError):
                    issues.append(NormalizationIssue(record.source_id, title, "原始链接无法规范化", record.url))
                    continue
                published_at = ""
                updated_at = ""
                try:
                    if record.published_at.strip():
                        published_at = to_utc_iso(parse_iso_datetime(record.published_at))
                    if record.updated_at.strip():
                        updated_at = to_utc_iso(parse_iso_datetime(record.updated_at))
                except (ValueError, OverflowError):
                    issues.append(NormalizationIssue(record.source_id, title, "发布时间或更新时间无法解析", record.url))
                    continue

                identifiers = _identifiers(record, normalized_url)
                primary = identifiers[0]
                item_id = _stable_id("item", primary)
                metadata = dict(record.metadata)
                metadata["identifiers"] = identifiers
                metadata["source_reliability"] = reliability_by_source.get(record.source_id, 0.7)
                metadata["normalized_url"] = normalized_url
                metadata["source_fetch"] = {
                    "endpoint": list(result.request_urls),
                    "fetched_at": result.fetched_at,
                    "response_sha256": result.response_sha256,
                    "http_status": result.http_status or (200 if result.status.value in {"ok", "empty"} else None),
                    "mode_source": "fixture" if result.request_urls and result.request_urls[0].startswith("fixture://") else "network",
                }
                original_source = ItemSource(
                    source_id=record.source_id,
                    source_type=record.source_type,
                    source_name=record.source_name,
                    url=record.url,
                    original_id=record.original_id,
                    raw=to_jsonable(record),
                )
                evidence = _evidence(item_id, title[:1000], description[:8000], record.url)
                readme_url = str(metadata.get("readme_url") or "")
                if metadata.get("readme_excerpt"):
                    evidence.extend(
                        _readme_evidence(
                            item_id,
                            str(metadata["readme_excerpt"]),
                            readme_url or record.url,
                        )
                    )
                item = ContentItem(
                    item_id=item_id,
                    canonical_id=primary,
                    source_id=record.source_id,
                    source_type=record.source_type,
                    source_name=record.source_name,
                    content_type=record.content_type,
                    title=title[:1000],
                    description=description[:8000],
                    raw_excerpt=(record.raw_excerpt or description)[:8000],
                    url=record.url,
                    pdf_url=record.pdf_url,
                    published_at=published_at,
                    updated_at=updated_at,
                    collected_at=collected_at,
                    authors=list(dict.fromkeys(author.strip() for author in record.authors if author.strip())),
                    tags=list(dict.fromkeys(tag.strip() for tag in record.tags if tag.strip())),
                    metadata=metadata,
                    evidence=evidence,
                    original_sources=[original_source],
                )
                items.append(item)
        return NormalizationResult(items=items, issues=issues)
