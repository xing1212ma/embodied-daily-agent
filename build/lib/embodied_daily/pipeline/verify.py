from __future__ import annotations

import html
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from ..clock import Clock, parse_iso_datetime
from ..http import HttpClient, HttpError
from ..models import ContentItem


@dataclass(frozen=True)
class VerificationResult:
    item_id: str
    status: str
    summary: str
    checks: dict[str, bool | str]
    issues: tuple[str, ...] = ()
    critical: bool = False

    def as_metadata(self) -> dict:
        return {
            "status": self.status,
            "summary": self.summary,
            "checks": dict(self.checks),
            "issues": list(self.issues),
            "critical": self.critical,
        }


def _normalized(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _source_text(item: ContentItem, kind: str) -> str:
    if kind == "title":
        return item.title
    if kind == "readme":
        return str(item.metadata.get("readme_excerpt") or "")
    if kind == "description":
        return item.description
    return ""


def _page_text(body: str) -> str:
    text = re.sub(r"<script\b.*?</script>", " ", body, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<style\b.*?</style>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _title_matches(expected: str, page: str) -> bool:
    expected_normalized = _normalized(expected)
    page_normalized = _normalized(page)
    if expected_normalized and expected_normalized in page_normalized:
        return True
    tokens = {
        token
        for token in re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", expected_normalized)
        if token not in {"the", "and", "for", "with", "from", "into", "towards"}
    }
    if not tokens:
        return False
    hits = sum(1 for token in tokens if token in page_normalized)
    return hits / len(tokens) >= 0.65


class SourceVerifier:
    def __init__(self, http: HttpClient, clock: Clock):
        self.http = http
        self.clock = clock

    @staticmethod
    def _critical_checks(item: ContentItem, live: bool) -> list[str]:
        issues: list[str] = []
        for evidence in item.evidence:
            if evidence.kind == "metadata":
                continue
            source = _source_text(item, evidence.kind)
            if not source or _normalized(evidence.quote) not in _normalized(source):
                issues.append(f"evidence_not_verbatim:{evidence.evidence_id}")
        fetch = item.metadata.get("source_fetch") or {}
        if live and fetch.get("mode_source") == "fixture":
            issues.append("fixture_data_in_live_mode")
        if (
            live
            and any(evidence.kind == "readme" for evidence in item.evidence)
            and not item.metadata.get("readme_sha256")
        ):
            issues.append("readme_response_digest_missing")
        host = (urllib.parse.urlsplit(item.url).hostname or "").lower()
        if live and (
            host in {"example.com", "example.org", "example.net", "localhost"}
            or host.endswith((".invalid", ".test"))
        ):
            issues.append("reserved_or_local_domain")
        try:
            collected = parse_iso_datetime(item.collected_at)
            if item.published_at and parse_iso_datetime(item.published_at) > collected:
                issues.append("published_after_collection")
        except ValueError:
            issues.append("invalid_timestamp")
        if item.source_type == "arxiv":
            arxiv_id = str(item.metadata.get("arxiv_id") or "").removeprefix("arXiv:")
            if not re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", arxiv_id):
                issues.append("invalid_arxiv_id")
        return issues

    def _network_check(self, item: ContentItem) -> dict[str, bool | str]:
        url = item.url.replace("http://arxiv.org/", "https://arxiv.org/", 1)
        try:
            response = self.http.request(
                url,
                headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5"},
            )
            text = _page_text(response.text)
            return {
                "page_access": True,
                "title_match": _title_matches(item.title, text),
                "page_status": str(response.status),
                "checked_url": url,
            }
        except HttpError as exc:
            return {
                "page_access": False,
                "title_match": False,
                "page_error": exc.error_code,
                "checked_url": url,
            }

    def verify(
        self,
        items: list[ContentItem],
        selected_ids: set[str],
        *,
        mode: str,
    ) -> dict[str, VerificationResult]:
        selected = [item for item in items if item.item_id in selected_ids]
        live = mode == "live"
        network: dict[str, dict[str, bool | str]] = {}
        if live and selected:
            with ThreadPoolExecutor(max_workers=min(4, len(selected))) as pool:
                futures = {pool.submit(self._network_check, item): item for item in selected}
                for future in as_completed(futures):
                    item = futures[future]
                    try:
                        network[item.item_id] = future.result()
                    except Exception:
                        network[item.item_id] = {
                            "page_access": False,
                            "title_match": False,
                            "page_error": "verification_exception",
                        }

        results: dict[str, VerificationResult] = {}
        for item in selected:
            fetch = item.metadata.get("source_fetch") or {}
            checks: dict[str, bool | str] = {
                "exact_evidence": True,
                "source_response_digest": bool(fetch.get("response_sha256")),
                "collection_time": bool(item.collected_at),
                "official_record_fields": bool(item.url and item.title),
            }
            issues = self._critical_checks(item, live)
            checks["exact_evidence"] = not any(
                issue.startswith("evidence_not_verbatim") for issue in issues
            )
            if not live:
                results[item.item_id] = VerificationResult(
                    item_id=item.item_id,
                    status="simulated",
                    summary="固定来源演示数据，不是真实新闻；只用于验证工作流。",
                    checks=checks,
                    issues=("fixture_demo_data",),
                    critical=False,
                )
                continue

            checks.update(network.get(item.item_id, {}))
            if item.source_type == "arxiv":
                checks["arxiv_id_fields"] = "invalid_arxiv_id" not in issues
            critical = bool(issues)
            partial = False
            if not checks.get("page_access"):
                partial = True
                issues.append("page_url_check_incomplete")
            elif not checks.get("title_match"):
                partial = True
                issues.append("fetched_page_title_not_matched")
            status = "rejected" if critical else ("partial" if partial else "verified")
            if status == "verified":
                summary = "官方来源响应已绑定；证据逐字存在；原始链接已打开且标题匹配。"
            elif status == "partial":
                summary = "官方来源响应与证据已绑定；原始页面二次打开或标题匹配未完成，需人工确认。"
            else:
                summary = "来源核验失败：" + "、".join(issues[:3])
            results[item.item_id] = VerificationResult(
                item_id=item.item_id,
                status=status,
                summary=summary,
                checks=checks,
                issues=tuple(issues),
                critical=critical,
            )
        return results
