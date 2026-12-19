from __future__ import annotations

import dataclasses
import hashlib
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from ..clock import Clock, SystemClock
from ..config import AppConfig, SourceSpec
from ..http import HttpClient
from ..llm import ModelClient
from ..models import (
    AnalysisResult,
    ContentState,
    Decision,
    FetchResult,
    FullTextDocument,
    RawRecord,
    RunOutcome,
    RunRequest,
    RunStatus,
    SourceStatus,
    StageStatus,
    to_jsonable,
)
from ..repository import Repository
from ..sources.registry import SourceRegistry
from .analysis import Analyst
from .compose import Composer
from .dedupe import Deduplicator
from .normalize import Normalizer
from .quality import QualityGate
from .relevance import Curator
from .fulltext import FullTextFetcher
from .verify import SourceVerifier


_FIXTURE_BY_TYPE = {
    "arxiv": "arxiv_embodied.json",
    "github": "github_embodied.json",
    "rss": "rss_official.json",
    "fixture": "arxiv_embodied.json",
}


def _decode_fetch_result(data: dict[str, Any]) -> FetchResult:
    records = tuple(
        RawRecord(
            source_id=entry["source_id"],
            source_type=entry["source_type"],
            source_name=entry["source_name"],
            content_type=entry["content_type"],
            original_id=entry.get("original_id", ""),
            title=entry.get("title", ""),
            description=entry.get("description", ""),
            url=entry.get("url", ""),
            pdf_url=entry.get("pdf_url", ""),
            published_at=entry.get("published_at", ""),
            updated_at=entry.get("updated_at", ""),
            authors=tuple(entry.get("authors", [])),
            tags=tuple(entry.get("tags", [])),
            metadata=dict(entry.get("metadata", {})),
            raw_excerpt=entry.get("raw_excerpt", ""),
        )
        for entry in data.get("records", [])
    )
    return FetchResult(
        source_id=data["source_id"],
        source_name=data["source_name"],
        status=SourceStatus(data["status"]),
        records=records,
        error_code=data.get("error_code", ""),
        error_message=data.get("error_message", ""),
        request_urls=tuple(data.get("request_urls", [])),
        attempts=int(data.get("attempts", 1)),
        elapsed_ms=int(data.get("elapsed_ms", 0)),
        http_status=data.get("http_status"),
        retry_after=data.get("retry_after"),
        fetched_at=data.get("fetched_at", ""),
        response_sha256=data.get("response_sha256", ""),
    )


def _redact(text: str, config: AppConfig) -> str:
    values = []
    names = [config.model.api_key_env, "EMBODIED_DAILY_GITHUB_TOKEN"]
    names.extend(
        source.options["token_env"]
        for source in config.sources
        if isinstance(source.options.get("token_env"), str)
    )
    for name in names:
        value = os.environ.get(name, "")
        if len(value) >= 4:
            values.append(value)
    sanitized = text
    for value in values:
        sanitized = sanitized.replace(value, "[REDACTED]")
    return sanitized[:1000]


def _get(item: Any, key: str, default: Any = "") -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


class DailyWorkflowRunner:
    def __init__(
        self,
        config: AppConfig,
        repository: Repository,
        *,
        http: HttpClient | None = None,
        clock: Clock | None = None,
        registry: SourceRegistry | Any | None = None,
        model: ModelClient | Any | None = None,
        fulltext_fetcher: FullTextFetcher | None = None,
        project_root: str | Path | None = None,
    ):
        self.config = config
        self.repository = repository
        self.clock = clock or SystemClock()
        self.http = http or HttpClient(timeout=10, clock=self.clock)
        self.registry = registry or SourceRegistry.from_config(config)
        self.fulltext_fetcher = fulltext_fetcher
        self.project_root = Path(project_root or Path.cwd()).resolve()
        if model is None and config.model.enabled:
            model = ModelClient.from_config(config, http=self.http)
        self.model = model

    def _event(
        self,
        run_id: str,
        event_type: str,
        message: str,
        *,
        stage: str = "",
        details: dict[str, Any] | None = None,
        elapsed_ms: int = 0,
        version: int | None = None,
    ) -> None:
        safe_details = {}
        for key, value in (details or {}).items():
            if isinstance(value, str):
                safe_details[key] = _redact(value, self.config)
            else:
                safe_details[key] = value
        self.repository.add_event(
            run_id=run_id,
            article_version=version,
            event_type=event_type,
            stage=stage,
            message=_redact(message, self.config),
            details=safe_details,
            elapsed_ms=elapsed_ms,
        )

    @staticmethod
    def _trigger_material(request: RunRequest, config: AppConfig) -> str:
        variation = request.fresh_id or request.trigger_id
        return "|".join(
            [
                request.run_date,
                request.mode,
                config.config_hash,
                "fresh=" + variation,
            ]
        )

    def _fixture_spec(self, spec: SourceSpec) -> SourceSpec:
        filename = str(spec.options.get("file") or _FIXTURE_BY_TYPE.get(spec.type, "arxiv_embodied.json"))
        options = dict(spec.options)
        options.update(
            {
                "file": filename,
                "source_type": spec.type if spec.type != "fixture" else options.get("source_type", "arxiv"),
            }
        )
        return dataclasses.replace(spec, type="fixture", options=options)

    def _collect_one(self, original: SourceSpec, mode: str) -> FetchResult:
        spec = self._fixture_spec(original) if mode == "fixture" else original
        connector = self.registry.connector_for(spec.type)
        return connector.fetch(spec, self.http, self.clock)

    def _collect(
        self,
        run_id: str,
        mode: str,
    ) -> tuple[list[FetchResult], dict[str, Any]]:
        existing = self.repository.get_stage(run_id, "COLLECT")
        if existing and existing["status"] in {
            StageStatus.COMPLETED.value,
            StageStatus.DEGRADED.value,
        }:
            fetches = [_decode_fetch_result(entry) for entry in existing["result"].get("fetches", [])]
            return fetches, existing["result"].get("stats", {})

        started = time.monotonic()
        sources = self.registry.enabled_sources(self.config)
        fetches: list[FetchResult] = []
        if len(sources) <= 1:
            for source in sources:
                fetches.append(self._collect_one(source, mode))
        else:
            with ThreadPoolExecutor(max_workers=min(4, len(sources))) as pool:
                futures = {pool.submit(self._collect_one, source, mode): source for source in sources}
                for future in as_completed(futures):
                    source = futures[future]
                    try:
                        fetches.append(future.result())
                    except Exception:
                        fetches.append(
                            FetchResult(
                                source_id=source.id,
                                source_name=source.name,
                                status=SourceStatus.PARSE_ERROR,
                                error_code="connector_exception",
                                error_message="来源连接器异常，未传递不完整结果",
                            )
                        )
        order = {source.id: index for index, source in enumerate(sources)}
        fetches.sort(key=lambda entry: order.get(entry.source_id, 999))
        for result in fetches:
            self.repository.save_source_attempt(run_id, result)
        successful = [entry for entry in fetches if entry.status in {SourceStatus.OK, SourceStatus.REUSED}]
        failed = [entry for entry in fetches if entry.status not in {SourceStatus.OK, SourceStatus.EMPTY, SourceStatus.REUSED}]
        record_count = sum(len(entry.records) for entry in fetches)
        stats = {
            "sources": len(fetches),
            "successful_sources": len(successful),
            "failed_sources": [entry.source_name for entry in failed],
            "failed_source_codes": {entry.source_id: entry.error_code for entry in failed},
            "records_collected": record_count,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
        if record_count == 0 and len(failed) == len(fetches):
            status = StageStatus.FAILED
        elif failed:
            status = StageStatus.DEGRADED
        else:
            status = StageStatus.COMPLETED
        self.repository.save_stage(
            run_id,
            "COLLECT",
            status=status.value,
            result={"fetches": [to_jsonable(entry) for entry in fetches], "stats": stats},
            attempts=1,
            error_message="全部来源采集失败" if status == StageStatus.FAILED else "",
        )
        self._event(
            run_id,
            "stage_completed" if status != StageStatus.FAILED else "stage_failed",
            f"采集完成：{record_count} 条记录，{len(failed)} 个来源失败",
            stage="COLLECT",
            details=stats,
            elapsed_ms=stats["elapsed_ms"],
        )
        return fetches, stats

    def _curation_suggestions(self, items: list[Any]) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        if self.model is None or not self.config.model.enabled or not items:
            return {}, {"used": False, "accepted": 0, "item_count": len(items)}
        prompt = ModelClient.load_prompt("curate.md", self.project_root)

        items_sorted = sorted(
            items,
            key=lambda item: (
                0 if _get(item, "content_type") == "paper" else 1,
                str(_get(item, "source_type")),
                str(_get(item, "item_id")),
            ),
        )
        candidates = items_sorted[:12]
        items_payload = [
            {
                "item_id": _get(item, "item_id"),
                "title": str(_get(item, "title"))[:200],
                "description": str(_get(item, "description"))[:300],
                "source": _get(item, "source_name"),
                "content_type": _get(item, "content_type"),
            }
            for item in candidates
        ]
        payload = {
            "allowed_categories": [topic.category for topic in self.config.topics],
            "items": items_payload,
        }
        result = self.model.complete_json(
            purpose="curate",
            system_prompt=prompt,
            payload=payload,
            required_fields=("items",),
        )
        if result.status != "ok" or not isinstance(result.data.get("items"), list):
            return {}, {
                "used": False,
                "accepted": 0,
                "status": result.status,
                "error_code": result.error_code,
                "item_count": len(items),
            }
        valid_ids = {str(_get(item, "item_id")) for item in items}
        allowed_categories = {topic.category for topic in self.config.topics}
        suggestions: dict[str, dict[str, Any]] = {}
        for entry in result.data["items"]:
            if not isinstance(entry, dict):
                continue
            item_id = entry.get("item_id")
            relevance = entry.get("relevance")
            category = entry.get("category")
            if (
                isinstance(item_id, str)
                and item_id in valid_ids
                and isinstance(category, str)
                and category in allowed_categories
                and isinstance(relevance, (int, float))
                and not isinstance(relevance, bool)
                and 0 <= float(relevance) <= 1
            ):
                suggestions[item_id] = {
                    "category": category,
                    "relevance": float(relevance),
                }
        return suggestions, {
            "used": True,
            "accepted": len(suggestions),
            "status": result.status,
            "item_count": len(items),
        }

    def _curate(
        self,
        run_id: str,
        run_date: str,
        fetches: list[FetchResult],
    ) -> tuple[Any, dict[str, Any]]:
        existing = self.repository.get_stage(run_id, "CURATE")
        if existing and existing["status"] in {
            StageStatus.COMPLETED.value,
            StageStatus.DEGRADED.value,
        }:
            return existing["result"].get("stats", {}), existing["result"].get("stats", {})
        started = time.monotonic()
        normalized = Normalizer().normalize(fetches, self.config, self.clock)
        deduped = Deduplicator().deduplicate(normalized.items, self.config)
        self.repository.save_items(run_id, deduped.items)
        suggestions, model_stats = self._curation_suggestions(deduped.items)
        decisions = Curator().curate(deduped.items, self.config, run_date, model_suggestions=suggestions)
        self.repository.save_decisions(run_id, decisions)
        selected = Curator.selected_ids(decisions)
        stats = {
            "normalized_items": len(normalized.items),
            "invalid_items": len(normalized.issues),
            "deduped_items": len(deduped.items),
            "merged_items": len(deduped.merges),
            "selected_items": len(selected),
            "model_curation": model_stats,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
        status = StageStatus.COMPLETED if deduped.items else StageStatus.FAILED
        self.repository.save_stage(
            run_id,
            "CURATE",
            status=status.value,
            result={"stats": stats, "selected_ids": selected},
            attempts=1,
            error_message="" if deduped.items else "没有可用的规范化内容",
        )
        self._event(
            run_id,
            "stage_completed" if status == StageStatus.COMPLETED else "stage_failed",
            f"精选完成：{len(deduped.items)} 条有效内容，{len(selected)} 条入选",
            stage="CURATE",
            details=stats,
            elapsed_ms=stats["elapsed_ms"],
        )
        return stats, stats

    def _fulltext(self, run_id: str, mode: str) -> dict[str, Any]:
        existing = self.repository.get_stage(run_id, "FULLTEXT")
        if existing and existing["status"] in {
            StageStatus.COMPLETED.value,
            StageStatus.DEGRADED.value,
        }:
            return existing["result"].get("stats", {})
        started = time.monotonic()
        items = self.repository.load_items(run_id)
        decisions = self.repository.load_decisions(run_id)
        decision_by_id = {entry.item_id: entry for entry in decisions}
        selected_papers = [
            item
            for item in items
            if item.content_type == "paper"
            and decision_by_id.get(item.item_id)
            and decision_by_id[item.item_id].decision == Decision.SELECT
        ]
        selected_papers.sort(
            key=lambda item: (
                0 if decision_by_id[item.item_id].priority == "S" else 1,
                -decision_by_id[item.item_id].total_score,
                item.item_id,
            )
        )
        deep_items = (
            selected_papers[: self.config.fulltext.max_deep_analysis]
            if self.config.fulltext.enabled
            else []
        )
        deep_ids = {item.item_id for item in deep_items}
        documents: dict[str, FullTextDocument] = {}

        if mode == "fixture":
            for item in deep_items:
                documents[item.item_id] = FullTextDocument(
                    item_id=item.item_id,
                    source_format="unavailable",
                    status="unavailable",
                    source_url=item.pdf_url or item.url,
                    response_sha256="",
                    fetched_at="",
                    parser_version="",
                    sections=(),
                    plain_text="",
                    issues=("fixture_mode_fulltext_unavailable",),
                )
        elif deep_items:
            fetcher = self.fulltext_fetcher or FullTextFetcher(self.config.fulltext, self.clock)
            with ThreadPoolExecutor(
                max_workers=min(self.config.fulltext.max_workers, len(deep_items))
            ) as pool:
                futures = {
                    pool.submit(fetcher.fetch, item, self.http): item
                    for item in deep_items
                }
                for future in as_completed(futures):
                    item = futures[future]
                    try:
                        documents[item.item_id] = future.result()
                    except Exception:
                        documents[item.item_id] = FullTextDocument(
                            item_id=item.item_id,
                            source_format="unavailable",
                            status="unavailable",
                            source_url=item.pdf_url or item.url,
                            response_sha256="",
                            fetched_at="",
                            parser_version="",
                            sections=(),
                            plain_text="",
                            issues=("fulltext_fetcher_exception",),
                        )

        for item in items:
            document = documents.get(item.item_id)
            if document is not None:
                evidence_level = (
                    "fulltext_html"
                    if document.status == "ok" and document.source_format == "html"
                    else (
                        "fulltext_pdf"
                        if document.status == "ok" and document.source_format == "pdf"
                        else "abstract_only"
                    )
                )
                item.metadata["fulltext"] = {
                    "evidence_level": evidence_level,
                    "source_format": document.source_format,
                    "status": document.status,
                    "source_url": document.source_url,
                    "response_sha256": document.response_sha256,
                    "fetched_at": document.fetched_at,
                    "parser_version": document.parser_version,
                    "page_count": document.page_count,
                    "issues": list(document.issues),
                }
            elif item.content_type == "paper":
                item.metadata["fulltext"] = {
                    "evidence_level": "abstract_only",
                    "source_format": "unavailable",
                    "status": "not_requested" if item.item_id not in deep_ids else "unavailable",
                    "issues": ["brief_analysis_uses_abstract"],
                }
        self.repository.save_items(run_id, items)
        for item in items:
            document = documents.get(item.item_id)
            if document is not None:
                self.repository.save_fulltext(run_id, document)

        stats = {
            "deep_papers_requested": len(deep_items),
            "html_ok": sum(
                1
                for document in documents.values()
                if document.status == "ok" and document.source_format == "html"
            ),
            "pdf_ok": sum(
                1
                for document in documents.values()
                if document.status == "ok" and document.source_format == "pdf"
            ),
            "abstract_only": sum(
                1
                for document in documents.values()
                if document.status != "ok"
            )
            + (len(selected_papers) - len(deep_items)),
            "model_calls_for_pdf_extraction": 0,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
        status = (
            StageStatus.DEGRADED
            if documents and all(document.status != "ok" for document in documents.values())
            else StageStatus.COMPLETED
        )
        self.repository.save_stage(
            run_id,
            "FULLTEXT",
            status=status.value,
            result={
                "stats": stats,
                "items": {
                    item_id: {
                        "source_format": document.source_format,
                        "status": document.status,
                        "issues": list(document.issues),
                    }
                    for item_id, document in documents.items()
                },
            },
            attempts=1,
        )
        self._event(
            run_id,
            "fulltext_completed",
            f"全文阶段完成：HTML {stats['html_ok']} 篇，PDF {stats['pdf_ok']} 篇",
            stage="FULLTEXT",
            details=stats,
            elapsed_ms=stats["elapsed_ms"],
        )
        return stats

    def _analyze(
        self,
        run_id: str,
        decisions: list[Any],
    ) -> tuple[list[AnalysisResult], dict[str, Any]]:
        existing = self.repository.get_stage(run_id, "ANALYZE")
        if existing and existing["status"] in {
            StageStatus.COMPLETED.value,
            StageStatus.DEGRADED.value,
        }:
            return self.repository.load_analyses(run_id), existing["result"].get("stats", {})
        started = time.monotonic()
        items = self.repository.load_items(run_id)
        fulltexts = self.repository.load_all_fulltexts(run_id)
        analyst = Analyst(self.project_root)
        analyses = analyst.analyze(
            items,
            decisions,
            self.config,
            model=self.model,
            fulltexts=fulltexts,
        )
        usable = [analysis for analysis in analyses if analysis.claims]
        self.repository.save_items(run_id, items)
        self.repository.save_analyses(run_id, analyses)
        stats = {
            "analyses": len(analyses),
            "usable_analyses": len(usable),
            "model_analyses": sum(1 for analysis in analyses if analysis.model_used),
            "fallback_analyses": sum(1 for analysis in analyses if analysis.fallback_used),
            "model_diagnostics": analyst.diagnostics,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
        status = StageStatus.COMPLETED if usable else StageStatus.FAILED
        self.repository.save_stage(
            run_id,
            "ANALYZE",
            status=status.value,
            result={"stats": stats},
            attempts=1,
            error_message="" if usable else "没有通过证据校验的分析结果",
        )
        self._event(
            run_id,
            "stage_completed" if status == StageStatus.COMPLETED else "stage_failed",
            f"证据分析完成：{len(usable)} 条可用",
            stage="ANALYZE",
            details=stats,
            elapsed_ms=stats["elapsed_ms"],
        )
        return analyses, stats

    def _verify(self, run_id: str, mode: str) -> dict[str, Any]:
        existing = self.repository.get_stage(run_id, "VERIFY")
        if existing and existing["status"] in {
            StageStatus.COMPLETED.value,
            StageStatus.DEGRADED.value,
        }:
            return existing["result"].get("stats", {})
        started = time.monotonic()
        items = self.repository.load_items(run_id)
        decisions = self.repository.load_decisions(run_id)
        selected_ids = {
            decision.item_id
            for decision in decisions
            if decision.decision.value == "select"
        }
        results = SourceVerifier(self.http, self.clock).verify(
            items,
            selected_ids,
            mode=mode,
        )
        for item in items:
            result = results.get(item.item_id)
            if result is not None:
                item.metadata["verification"] = result.as_metadata()
            elif item.item_id not in selected_ids:
                item.metadata.setdefault(
                    "verification",
                    {
                        "status": "not_selected",
                        "summary": "未进入本期候选，不执行二次核验。",
                        "checks": {},
                        "issues": [],
                        "critical": False,
                    },
                )
        self.repository.save_items(run_id, items)

        updated_decisions = []
        rejected_ids: set[str] = set()
        for decision in decisions:
            result = results.get(decision.item_id)
            if decision.decision.value == "select" and result and result.critical:
                rejected_ids.add(decision.item_id)
                updated_decisions.append(
                    dataclasses.replace(
                        decision,
                        decision=Decision.FILTER,
                        priority="-",
                        reasons=(*decision.reasons, "来源核验未通过，已移出日报候选"),
                        risk_flags=(*decision.risk_flags, "来源核验失败"),
                    )
                )
            else:
                updated_decisions.append(decision)
        if rejected_ids:
            self.repository.save_decisions(run_id, updated_decisions)

        stats = {
            "checked_items": len(results),
            "verified_items": sum(1 for value in results.values() if value.status == "verified"),
            "partial_items": sum(1 for value in results.values() if value.status == "partial"),
            "rejected_items": sum(1 for value in results.values() if value.critical),
            "simulated_items": sum(1 for value in results.values() if value.status == "simulated"),
            "remaining_selected": len(selected_ids - rejected_ids),
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
        status = StageStatus.DEGRADED if rejected_ids else StageStatus.COMPLETED
        self.repository.save_stage(
            run_id,
            "VERIFY",
            status=status.value,
            result={
                "stats": stats,
                "items": {
                    item_id: result.as_metadata()
                    for item_id, result in results.items()
                },
            },
            attempts=1,
        )
        self._event(
            run_id,
            "sources_verified",
            f"来源核验完成：{stats['verified_items']} 条完全通过，{stats['rejected_items']} 条被拒绝",
            stage="VERIFY",
            details=stats,
            elapsed_ms=stats["elapsed_ms"],
        )
        return stats

    def _compose_and_gate(
        self,
        run_id: str,
        run_date: str,
        mode: str,
        items: list[Any],
        decisions: list[Any],
        analyses: list[AnalysisResult],
        stats: dict[str, Any],
    ) -> tuple[int, str, int, int, dict[str, Any]]:
        existing_stage = self.repository.get_stage(run_id, "COMPOSE_GATE")
        latest = self.repository.latest_article(run_id)
        if existing_stage and existing_stage["status"] == StageStatus.COMPLETED.value and latest:
            audit = self.repository.latest_audit(run_id, latest.version)
            return (
                latest.version,
                latest.state,
                len(audit.blocking) if audit else 0,
                len(audit.warnings) if audit else 0,
                existing_stage["result"].get("stats", {}),
            )
        started = time.monotonic()
        usable_ids = {analysis.item_id for analysis in analyses if analysis.claims}
        usable_analyses = [analysis for analysis in analyses if analysis.item_id in usable_ids]
        composer = Composer(
            Path(__file__).resolve().parents[1] / "templates" / "article.md.tmpl"
        )
        composed = composer.compose(
            run_date=run_date,
            mode=mode,
            config=self.config,
            items=items,
            decisions=decisions,
            analyses=usable_analyses,
            stats=stats,
        )
        if latest is not None:
            version = latest.version
        else:
            article = self.repository.create_article_version(
                run_id=run_id,
                title=composed.title,
                markdown=composed.markdown,
                author=self.config.project.default_author,
                operation="generate",
                actor="system",
                template_version=composed.template_version,
                state=ContentState.GENERATED.value,
            )
            version = article.version
        gate = QualityGate(self.project_root)
        audit = gate.audit(
            version=version,
            title=composed.title,
            markdown=composed.markdown,
            items=items,
            decisions=decisions,
            analyses=usable_analyses,
            config=self.config,
            model=self.model,
        )
        self.repository.save_audit(run_id, audit)
        state = ContentState.BLOCKED.value if audit.blocking else ContentState.GENERATED.value
        self.repository.set_article_state(run_id, version, state)
        compose_stats = {
            "article_version": version,
            "template_version": composed.template_version,
            "sections": list(composed.sections),
            "gate_passed": audit.passed,
            "blocking_issues": len(audit.blocking),
            "warnings": len(audit.warnings),
            "gate_model_used": audit.model_used,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
        }
        self.repository.save_stage(
            run_id,
            "COMPOSE_GATE",
            status=StageStatus.DEGRADED.value if audit.blocking else StageStatus.COMPLETED.value,
            result={"stats": compose_stats},
            attempts=1,
        )
        self._event(
            run_id,
            "draft_blocked" if audit.blocking else "draft_generated",
            "草稿被自动质量门禁阻断" if audit.blocking else "草稿生成并通过自动质量门禁",
            stage="COMPOSE_GATE",
            details=compose_stats,
            elapsed_ms=compose_stats["elapsed_ms"],
            version=version,
        )
        return version, state, len(audit.blocking), len(audit.warnings), compose_stats

    def _outcome_from_run(self, run: dict[str, Any], reused: bool, message: str = "") -> RunOutcome:
        article = self.repository.latest_article(run["run_id"])
        audit = self.repository.latest_audit(run["run_id"], article.version) if article else None
        return RunOutcome(
            run_id=run["run_id"],
            run_date=run["run_date"],
            mode=run["mode"],
            status=run["status"],
            content_state=article.state if article else "",
            article_version=article.version if article else None,
            reused=reused,
            stats=run.get("stats", {}),
            message=message or run.get("error_message", ""),
            blocking_count=len(audit.blocking) if audit else 0,
            warning_count=len(audit.warnings) if audit else 0,
        )

    def run(self, request: RunRequest) -> RunOutcome:
        if request.mode not in {"live", "fixture"}:
            raise ValueError("运行模式只能是 live 或 fixture")
        material = self._trigger_material(request, self.config)
        trigger_key = hashlib.sha256(material.encode("utf-8")).hexdigest()
        run_id = "run-" + trigger_key[:16]
        run, created = self.repository.create_or_get_run(
            run_id=run_id,
            run_date=request.run_date,
            mode=request.mode,
            trigger_key=trigger_key,
            config_hash=self.config.config_hash,
            scheduled=request.scheduled,
        )
        if not created and run["status"] in {RunStatus.CONTENT_READY.value, RunStatus.NO_CONTENT.value}:
            return self._outcome_from_run(run, reused=True, message="已存在完成的任务，未重复调用来源或模型")
        owner = f"{os.getpid()}:{threading.get_ident()}:{uuid.uuid4().hex[:10]}"
        if not self.repository.claim_run(run_id, owner, lease_seconds=900):
            current = self.repository.get_run(run_id)
            return self._outcome_from_run(
                current,
                reused=True,
                message="同一任务正在由另一个执行者处理，本次调用未重复启动",
            )
        started = time.monotonic()
        try:
            fetches, collect_stats = self._collect(run_id, request.mode)
            failed = collect_stats.get("failed_sources", [])
            records = sum(len(result.records) for result in fetches)
            if records == 0:
                all_failed = len(failed) == len(fetches)
                status = RunStatus.FAILED.value if all_failed else RunStatus.NO_CONTENT.value
                error = "全部来源采集失败" if all_failed else "本次运行没有采集到新内容"
                self.repository.update_run(
                    run_id,
                    status=status,
                    stats={"collect": collect_stats},
                    error_message=error,
                    finished=True,
                )
                self._event(run_id, "run_finished", error, details={"status": status})
                current = self.repository.get_run(run_id)
                return self._outcome_from_run(current, reused=False, message=error)

            curation_stats, _ = self._curate(run_id, request.run_date, fetches)
            if curation_stats.get("selected_items", 0) == 0:
                message = "没有内容同时满足时间窗、主题、质量与配额条件"
                self.repository.update_run(
                    run_id,
                    status=RunStatus.NO_CONTENT.value,
                    stats={"collect": collect_stats, "curate": curation_stats},
                    error_message=message,
                    finished=True,
                )
                self._event(run_id, "run_finished", message, details={"status": RunStatus.NO_CONTENT.value})
                current = self.repository.get_run(run_id)
                return self._outcome_from_run(current, reused=False, message=message)

            verify_stats = self._verify(run_id, request.mode)
            if verify_stats.get("remaining_selected", 0) == 0:
                message = "候选内容均未通过来源核验，未生成日报"
                self.repository.update_run(
                    run_id,
                    status=RunStatus.NO_CONTENT.value,
                    stats={
                        "collect": collect_stats,
                        "curate": curation_stats,
                        "verify": verify_stats,
                    },
                    error_message=message,
                    finished=True,
                )
                return self._outcome_from_run(self.repository.get_run(run_id), reused=False, message=message)

            items = self.repository.load_items(run_id)
            decisions = self.repository.load_decisions(run_id)
            fulltext_stats = self._fulltext(run_id, request.mode)
            items = self.repository.load_items(run_id)
            analyses, analyze_stats = self._analyze(run_id, decisions)
            items = self.repository.load_items(run_id)
            if not any(analysis.claims for analysis in analyses):
                message = "没有通过证据校验的内容分析，未生成日报"
                self.repository.update_run(
                    run_id,
                    status=RunStatus.NO_CONTENT.value,
                    stats={
                        "collect": collect_stats,
                        "curate": curation_stats,
                        "verify": verify_stats,
                        "fulltext": fulltext_stats,
                        "analyze": analyze_stats,
                    },
                    error_message=message,
                    finished=True,
                )
                return self._outcome_from_run(self.repository.get_run(run_id), reused=False, message=message)

            article_version, state, blocking, warnings, compose_stats = self._compose_and_gate(
                run_id,
                request.run_date,
                request.mode,
                items,
                decisions,
                analyses,
                {**collect_stats, **curation_stats},
            )
            total_stats = {
                "collect": collect_stats,
                "curate": curation_stats,
                "verify": verify_stats,
                "fulltext": fulltext_stats,
                "analyze": analyze_stats,
                "compose": compose_stats,
                "article_version": article_version,
                "content_state": state,
                "total_elapsed_ms": int((time.monotonic() - started) * 1000),
            }
            message = (
                f"草稿 V{article_version} 已生成并通过自动门禁"
                if not blocking
                else f"草稿 V{article_version} 已生成，但有 {blocking} 个阻断问题"
            )
            self.repository.update_run(
                run_id,
                status=RunStatus.CONTENT_READY.value,
                stats=total_stats,
                error_message=message,
                finished=True,
            )
            self._event(run_id, "run_finished", message, details=total_stats, version=article_version)
            return self._outcome_from_run(self.repository.get_run(run_id), reused=False, message=message)
        except Exception as exc:
            safe = _redact(f"{type(exc).__name__}: {exc}", self.config)
            self.repository.update_run(
                run_id,
                status=RunStatus.FAILED.value,
                error_message=safe,
                finished=True,
            )
            self._event(run_id, "run_failed", safe)
            return self._outcome_from_run(self.repository.get_run(run_id), reused=False, message=safe)