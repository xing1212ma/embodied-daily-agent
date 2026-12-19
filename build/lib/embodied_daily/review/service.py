from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..models import (
    AuditSeverity,
    ContentState,
    ReviewAction,
    ReviewOutcome,
)
from ..pipeline.quality import QualityGate
from ..repository import Repository, ReviewConflict, VersionConflict


class ReviewService:
    def __init__(
        self,
        repository: Repository,
        config: AppConfig,
        project_root: str | Path,
    ):
        self.repository = repository
        self.config = config
        self.project_root = Path(project_root).resolve()
        self.gate = QualityGate(self.project_root)

    def run_detail(self, run_id: str) -> dict[str, Any]:
        run = self.repository.get_run(run_id)
        if not run:
            raise ReviewConflict("任务不存在")
        article = self.repository.latest_article(run_id)
        return {
            "run": run,
            "article": article,
            "audit": self.repository.latest_audit(run_id, article.version) if article else None,
            "versions": self.repository.list_articles(run_id),
            "reviews": self.repository.list_reviews(run_id),
            "items": self.repository.load_items(run_id),
            "decisions": self.repository.load_decisions(run_id),
            "analyses": self.repository.load_analyses(run_id),
            "source_attempts": self.repository.list_source_attempts(run_id),
            "events": self.repository.list_events(run_id),
        }

    def list_runs(self, status: str | None = None) -> list[dict[str, Any]]:
        rows = self.repository.list_runs(status=status)
        for row in rows:
            article = self.repository.latest_article(row["run_id"])
            row["content_state"] = article.state if article else ""
            row["article_version"] = article.version if article else None
        return rows

    def save_draft(
        self,
        *,
        run_id: str,
        base_version: int,
        title: str,
        markdown: str,
        actor: str,
        note: str = "",
    ) -> Any:
        actor = actor.strip()
        if not actor:
            raise ReviewConflict("编辑者不能为空")
        if not title.strip() or not markdown.strip():
            raise ReviewConflict("标题和正文不能为空")
        if len(title) > 300 or len(markdown) > 200_000:
            raise ReviewConflict("标题或正文超过允许长度")
        article = self.repository.create_article_version(
            run_id=run_id,
            title=title.strip(),
            markdown=markdown,
            author=self.config.project.default_author,
            operation="edit",
            actor=actor,
            note=note,
            template_version="v1",
            base_version=base_version,
            state=ContentState.GENERATED.value,
        )
        self.repository.add_review(
            run_id=run_id,
            version=article.version,
            action=ReviewAction.SAVE,
            actor=actor,
            note=note,
        )
        items = self.repository.load_items(run_id)
        decisions = self.repository.load_decisions(run_id)
        analyses = self.repository.load_analyses(run_id)
        audit = self.gate.audit(
            version=article.version,
            title=article.title,
            markdown=article.markdown,
            items=items,
            decisions=decisions,
            analyses=analyses,
            config=self.config,
        )
        self.repository.save_audit(run_id, audit)
        state = ContentState.BLOCKED if not audit.passed else ContentState.IN_REVIEW
        self.repository.set_article_state(run_id, article.version, state.value)
        return self.repository.get_article(run_id, article.version)

    def _require_latest(self, run_id: str, version: int):
        latest = self.repository.latest_article(run_id)
        if latest is None:
            raise ReviewConflict("任务没有可审核文章")
        if latest.version != version:
            raise VersionConflict(f"只能审核最新版本；当前最新版本为 {latest.version}")
        return latest

    def _require_passing_audit(self, run_id: str, article):
        audit = self.repository.latest_audit(run_id, article.version)
        if audit is None:
            raise ReviewConflict("该版本尚未执行质量门禁")
        if audit.content_hash != article.content_hash:
            raise ReviewConflict("门禁结果与当前版本内容不一致，请重新保存")
        if not audit.passed or audit.blocking:
            raise ReviewConflict("自动门禁仍有阻断问题，不能批准")
        return audit

    def approve(
        self,
        *,
        run_id: str,
        version: int,
        actor: str,
        note: str = "",
        acknowledge_warnings: bool = False,
    ) -> ReviewOutcome:
        article = self._require_latest(run_id, version)
        audit = self._require_passing_audit(run_id, article)
        if audit.warnings and not acknowledge_warnings:
            raise ReviewConflict("存在自动审核警告，必须明确确认后才能批准")
        self.repository.add_review(
            run_id=run_id,
            version=version,
            action=ReviewAction.APPROVE,
            actor=actor,
            note=note,
        )
        return ReviewOutcome(
            run_id=run_id,
            version=version,
            state=ContentState.APPROVED.value,
            action=ReviewAction.APPROVE.value,
            message="版本已批准，可导出",
        )

    def reject(self, *, run_id: str, version: int, actor: str, note: str) -> ReviewOutcome:
        if not note.strip():
            raise ReviewConflict("驳回必须填写原因")
        self._require_latest(run_id, version)
        self.repository.add_review(
            run_id=run_id,
            version=version,
            action=ReviewAction.REJECT,
            actor=actor,
            note=note,
        )
        return ReviewOutcome(
            run_id=run_id,
            version=version,
            state=ContentState.REJECTED.value,
            action=ReviewAction.REJECT.value,
            message="版本已驳回，不会生成批准导出",
        )

    def record_external_change(self, run_id: str, version: int, state: str) -> None:
        self.repository.set_article_state(run_id, version, state)
