from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from embodied_daily.export import ExportError, Exporter
from embodied_daily.config import load_config
from embodied_daily.models import AuditIssue, AuditSeverity, GateResult, RunRequest
from embodied_daily.pipeline.runner import DailyWorkflowRunner
from embodied_daily.repository import Repository, ReviewConflict, VersionConflict, content_hash
from embodied_daily.review.service import ReviewService

from support import FakeClock
from test_end_to_end import base_config


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ReviewExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        directory = Path(self.temp.name)
        payload = base_config()
        payload["storage"] = {
            "database_path": str(directory / "state.sqlite3"),
            "export_dir": str(directory / "exports"),
            "fixture_dir": str(PROJECT_ROOT / "fixtures" / "sources"),
        }
        path = directory / "config.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        self.config = load_config(path)
        self.repo = Repository(self.config.storage.database_path, clock=FakeClock())
        runner = DailyWorkflowRunner(
            self.config,
            self.repo,
            clock=FakeClock(),
            project_root=PROJECT_ROOT,
        )
        self.outcome = runner.run(RunRequest("2026-12-18", "fixture"))
        self.run_id = self.outcome.run_id
        self.service = ReviewService(self.repo, self.config, PROJECT_ROOT)
        self.exporter = Exporter(self.repo, self.config, PROJECT_ROOT)

    def edited_markdown(self) -> str:
        article = self.repo.latest_article(self.run_id)
        return re.sub(
            r"^## [^\n]*今日技术观察$",
            "## 审核补充\n\n本期内容已由人工复核；新增结论均保持来源边界。\n\n## 今日技术观察",
            article.markdown,
            count=1,
            flags=re.MULTILINE,
        )

    def test_edit_saves_new_version_and_leaves_old_unchanged(self) -> None:
        original = self.repo.latest_article(self.run_id)
        edited = self.service.save_draft(
            run_id=self.run_id,
            base_version=1,
            title=original.title,
            markdown=self.edited_markdown(),
            actor="张审核",
            note="补充审核说明",
        )
        self.assertEqual(edited.version, 2)
        self.assertEqual(edited.parent_version, 1)
        self.assertEqual(edited.state, "IN_REVIEW")
        self.assertEqual(self.repo.get_article(self.run_id, 1).markdown, original.markdown)
        self.assertEqual(len(self.repo.list_articles(self.run_id)), 2)

    def test_stale_base_version_is_rejected(self) -> None:
        self.service.save_draft(
            run_id=self.run_id,
            base_version=1,
            title="标题",
            markdown=self.edited_markdown(),
            actor="审核人",
        )
        with self.assertRaises(VersionConflict):
            self.service.save_draft(
                run_id=self.run_id,
                base_version=1,
                title="另一个标题",
                markdown=self.edited_markdown(),
                actor="另一个审核人",
            )

    def test_blocked_edit_cannot_be_approved_and_can_be_fixed(self) -> None:
        article = self.repo.latest_article(self.run_id)
        blocked = self.service.save_draft(
            run_id=self.run_id,
            base_version=1,
            title=article.title,
            markdown=article.markdown.replace("[S:", "[S:unknown_", 1),
            actor="审核人",
        )
        self.assertEqual(blocked.state, "BLOCKED")
        with self.assertRaises(ReviewConflict):
            self.service.approve(
                run_id=self.run_id,
                version=blocked.version,
                actor="审核人",
            )
        fixed = self.service.save_draft(
            run_id=self.run_id,
            base_version=blocked.version,
            title=article.title,
            markdown=article.markdown,
            actor="审核人",
        )
        self.assertEqual(fixed.state, "IN_REVIEW")

    def test_approval_exports_only_approved_exact_version(self) -> None:
        edited = self.service.save_draft(
            run_id=self.run_id,
            base_version=1,
            title=self.repo.latest_article(self.run_id).title,
            markdown=self.edited_markdown(),
            actor="审核人",
            note="内容确认",
        )
        approved = self.service.approve(
            run_id=self.run_id,
            version=edited.version,
            actor="审核人",
            note="批准发布",
        )
        self.assertEqual(approved.state, "APPROVED")
        exported = self.exporter.export_approved(self.run_id)
        markdown_path = Path(exported.markdown_path)
        html_path = Path(exported.html_path)
        self.assertTrue(markdown_path.is_file())
        self.assertTrue(html_path.is_file())
        self.assertIn("审核补充", markdown_path.read_text(encoding="utf-8"))
        html = html_path.read_text(encoding="utf-8")
        self.assertIn("<!doctype html>", html)
        self.assertNotIn("<script", html.lower())
        self.assertNotIn("https://fonts", html)
        self.assertEqual(exported.version, edited.version)

    def test_approved_version_is_not_replaced_by_later_edit(self) -> None:
        self.service.approve(run_id=self.run_id, version=1, actor="审核人", note="批准")
        first_export = self.exporter.export_approved(self.run_id)
        edited = self.service.save_draft(
            run_id=self.run_id,
            base_version=1,
            title=self.repo.latest_article(self.run_id).title,
            markdown=self.edited_markdown(),
            actor="审核人",
            note="批准后修订，需重新审核",
        )
        second_export = self.exporter.export_approved(self.run_id)
        self.assertEqual(first_export.version, second_export.version)
        self.assertEqual(first_export.html_path, second_export.html_path)
        self.assertEqual(edited.state, "IN_REVIEW")
        self.assertNotIn("审核补充", Path(second_export.markdown_path).read_text(encoding="utf-8"))

    def test_reject_requires_reason_and_creates_no_export(self) -> None:
        with self.assertRaises(ReviewConflict):
            self.service.reject(run_id=self.run_id, version=1, actor="审核人", note="")
        result = self.service.reject(
            run_id=self.run_id,
            version=1,
            actor="审核人",
            note="来源说明不充分",
        )
        self.assertEqual(result.state, "REJECTED")
        with self.assertRaises(ExportError):
            self.exporter.export_approved(self.run_id)

    def test_warning_requires_explicit_acknowledgement(self) -> None:
        article = self.repo.latest_article(self.run_id)
        audit = GateResult(
            version=article.version,
            passed=True,
            warnings=(
                AuditIssue(
                    code="MANUAL_WARNING",
                    severity=AuditSeverity.WARNING,
                    message="请确认术语",
                    suggested_action="检查术语解释",
                ),
            ),
            content_hash=article.content_hash,
        )
        self.repo.save_audit(self.run_id, audit)
        with self.assertRaises(ReviewConflict):
            self.service.approve(run_id=self.run_id, version=1, actor="审核人")
        result = self.service.approve(
            run_id=self.run_id,
            version=1,
            actor="审核人",
            note="已确认术语警告",
            acknowledge_warnings=True,
        )
        self.assertEqual(result.state, "APPROVED")

    def test_html_escapes_external_link_and_html_text(self) -> None:
        from embodied_daily.review.render import markdown_to_html

        rendered = markdown_to_html("# 标题\n\n<script>alert(1)</script> [坏](javascript:alert(1))")
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertNotIn("javascript:", rendered)


if __name__ == "__main__":
    unittest.main()
