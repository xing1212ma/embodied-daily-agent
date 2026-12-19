from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from embodied_daily.models import (
    AuditIssue,
    AuditSeverity,
    ContentState,
    ContentItem,
    FullTextDocument,
    FullTextParagraph,
    FullTextSection,
    GateResult,
    ReviewAction,
)
from embodied_daily.repository import (
    Repository,
    RepositoryError,
    ReviewConflict,
    VersionConflict,
    content_hash,
)

from support import FakeClock


class RepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "state.sqlite3"
        self.clock = FakeClock()
        self.repo = Repository(self.path, clock=self.clock)

    def create_run(self, suffix: str = "one", trigger: str = "same-key") -> tuple[dict, bool]:
        return self.repo.create_or_get_run(
            run_id="run-" + suffix,
            run_date="2026-12-18",
            mode="fixture",
            trigger_key=trigger,
            config_hash="abc",
        )

    def add_article(self) -> int:
        self.create_run()
        article = self.repo.create_article_version(
            run_id="run-one",
            title="标题",
            markdown="正文",
            author="编辑部",
            operation="generate",
            actor="system",
        )
        return article.version

    def test_duplicate_trigger_returns_existing_run(self) -> None:
        first, created_first = self.create_run()
        second, created_second = self.create_run(suffix="two")
        self.assertTrue(created_first)
        self.assertFalse(created_second)
        self.assertEqual(first["run_id"], second["run_id"])
        self.assertEqual(len(self.repo.list_runs()), 1)

    def test_concurrent_trigger_has_one_winner(self) -> None:
        barrier = threading.Barrier(2)
        results: list[tuple[str, bool]] = []
        errors: list[Exception] = []

        def worker(suffix: str) -> None:
            try:
                barrier.wait(timeout=2)
                run, created = self.create_run(suffix=suffix)
                results.append((run["run_id"], created))
            except Exception as exc:  # pragma: no cover - asserted below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(name,)) for name in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertFalse(errors)
        self.assertEqual(len(results), 2)
        self.assertEqual(len({run_id for run_id, _ in results}), 1)
        self.assertEqual(sorted(created for _, created in results), [False, True])

    def test_stages_survive_reopen(self) -> None:
        self.create_run()
        self.repo.save_stage(
            "run-one",
            "COLLECT",
            status="COMPLETED",
            result={"count": 3},
            input_hash="hash",
        )
        reopened = Repository(self.path, clock=self.clock)
        stage = reopened.get_stage("run-one", "COLLECT")
        self.assertEqual(stage["status"], "COMPLETED")
        self.assertEqual(stage["result"], {"count": 3})

    def test_active_lease_blocks_second_owner_and_expired_lease_allows_recovery(self) -> None:
        self.create_run()
        self.assertTrue(self.repo.claim_run("run-one", "owner-a", lease_seconds=900))
        self.assertFalse(self.repo.claim_run("run-one", "owner-b", lease_seconds=900))
        self.clock.sleep(901)
        self.assertTrue(self.repo.claim_run("run-one", "owner-b", lease_seconds=900))

    def test_edit_creates_new_version_and_stale_base_is_rejected(self) -> None:
        self.add_article()
        second = self.repo.create_article_version(
            run_id="run-one",
            title="标题二",
            markdown="修改正文",
            author="编辑部",
            operation="edit",
            actor="reviewer",
            note="补充边界",
            base_version=1,
        )
        self.assertEqual(second.version, 2)
        self.assertEqual(second.parent_version, 1)
        original = self.repo.get_article("run-one", 1)
        self.assertEqual(original.markdown, "正文")
        with self.assertRaises(VersionConflict):
            self.repo.create_article_version(
                run_id="run-one",
                title="冲突",
                markdown="冲突",
                author="编辑部",
                operation="edit",
                actor="reviewer",
                base_version=1,
            )

    def test_concurrent_edit_has_one_winner_and_one_conflict(self) -> None:
        self.add_article()
        barrier = threading.Barrier(2)
        outcomes: list[str] = []
        lock = threading.Lock()

        def worker(name: str) -> None:
            barrier.wait(timeout=2)
            try:
                self.repo.create_article_version(
                    run_id="run-one",
                    title=name,
                    markdown=name,
                    author="编辑部",
                    operation="edit",
                    actor=name,
                    base_version=1,
                )
                with lock:
                    outcomes.append("ok")
            except VersionConflict:
                with lock:
                    outcomes.append("conflict")

        threads = [threading.Thread(target=worker, args=(name,)) for name in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=3)
        self.assertEqual(sorted(outcomes), ["conflict", "ok"])
        self.assertEqual(len(self.repo.list_articles("run-one")), 2)

    def test_audits_and_approval_are_bound_to_exact_version(self) -> None:
        version = self.add_article()
        article = self.repo.get_article("run-one", version)
        audit = GateResult(
            version=version,
            passed=True,
            blocking=(),
            warnings=(
                AuditIssue("WARN", AuditSeverity.WARNING, "提示", suggested_action="确认"),
            ),
            content_hash=article.content_hash,
        )
        self.repo.save_audit("run-one", audit)
        loaded = self.repo.latest_audit("run-one", version)
        self.assertTrue(loaded.passed)
        self.assertEqual(loaded.content_hash, content_hash("标题", "正文"))
        self.repo.add_review(
            run_id="run-one",
            version=version,
            action=ReviewAction.APPROVE,
            actor="reviewer",
            note="确认",
        )
        self.assertEqual(self.repo.approved_article("run-one").version, version)
        with self.assertRaises(ReviewConflict):
            self.repo.add_review(
                run_id="run-one",
                version=version,
                action=ReviewAction.APPROVE,
                actor="reviewer",
            )

    def test_reject_requires_reason_and_does_not_create_approval(self) -> None:
        version = self.add_article()
        with self.assertRaises(ReviewConflict):
            self.repo.add_review(
                run_id="run-one",
                version=version,
                action=ReviewAction.REJECT,
                actor="reviewer",
            )
        result = self.repo.add_review(
            run_id="run-one",
            version=version,
            action=ReviewAction.REJECT,
            actor="reviewer",
            note="引用不足",
        )
        self.assertEqual(result["action"], "reject")
        self.assertIsNone(self.repo.approved_article("run-one"))
        self.assertEqual(self.repo.get_article("run-one", version).state, ContentState.REJECTED)

    def test_missing_article_is_rejected_before_audit_write(self) -> None:
        self.create_run()
        with self.assertRaises(RepositoryError):
            self.repo.save_audit(
                "run-one",
                GateResult(version=99, passed=True, content_hash="x"),
            )
        self.assertIsNone(self.repo.latest_audit("run-one", 99))
        self.assertEqual(self.repo.list_events("run-one"), [])

    def test_transaction_rolls_back_event_when_foreign_key_fails(self) -> None:
        self.create_run()
        with self.assertRaises(sqlite3.IntegrityError):
            with self.repo.transaction() as connection:
                connection.execute(
                    """
                    INSERT INTO events(run_id, event_type, message, created_at)
                    VALUES ('run-one', 'test', 'kept only on commit', '2026-12-18T00:00:00Z')
                    """
                )
                connection.execute(
                    """
                    INSERT INTO reviews(run_id, article_version, action, actor, created_at)
                    VALUES ('run-one', 999, 'approve', 'reviewer', '2026-12-18T00:00:00Z')
                    """
                )
        self.assertEqual(self.repo.list_events("run-one"), [])

    def test_fulltext_and_page_evidence_survive_reopen(self) -> None:
        self.create_run()
        item = ContentItem(
            item_id="paper-1",
            canonical_id="arxiv:2612.90001",
            source_id="arxiv",
            source_type="arxiv",
            source_name="arXiv",
            content_type="paper",
            title="Paper",
            description="Abstract",
            raw_excerpt="Abstract",
            url="https://arxiv.org/abs/2612.90001",
        )
        self.repo.save_items("run-one", [item])
        document = FullTextDocument(
            item_id="paper-1",
            source_format="pdf",
            status="ok",
            source_url="https://arxiv.org/pdf/2612.90001",
            response_sha256="abc123",
            fetched_at="2026-12-18T00:00:00Z",
            parser_version="pypdf-test",
            sections=(
                FullTextSection(
                    heading="Results",
                    normalized_kind="results",
                    paragraphs=(
                        FullTextParagraph(7, "The method achieves 88.2% success.", 6),
                    ),
                    page_start=6,
                    page_end=6,
                ),
            ),
            plain_text="The method achieves 88.2% success.",
            page_count=8,
            issues=(),
        )
        self.repo.save_fulltext("run-one", document)
        reopened = Repository(self.path, clock=self.clock)
        loaded = reopened.load_fulltext("run-one", "paper-1")
        self.assertEqual(loaded.source_format, "pdf")
        self.assertEqual(loaded.page_count, 8)
        paragraph = loaded.sections[0].paragraphs[0]
        self.assertEqual(paragraph.page, 6)
        self.assertIn("88.2%", paragraph.text)
        evidence = reopened.load_items("run-one")[0].evidence
        page_evidence = [entry for entry in evidence if entry.kind == "fulltext_pdf"]
        self.assertEqual(len(page_evidence), 1)
        self.assertIn("page 6", page_evidence[0].locator)
        self.assertIn("88.2%", page_evidence[0].quote)


if __name__ == "__main__":
    unittest.main()
