from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from embodied_daily.config import load_config
from embodied_daily.models import FetchResult, RawRecord, SourceStatus
from embodied_daily.pipeline.dedupe import Deduplicator, title_similarity
from embodied_daily.pipeline.normalize import Normalizer, canonical_url

from support import FakeClock
from test_end_to_end import base_config


def raw_record(**overrides) -> RawRecord:
    values = dict(
        source_id="fixture-arxiv",
        source_type="arxiv",
        source_name="Fixture",
        content_type="paper",
        original_id="2612.00123v2",
        title="A Vision-Language-Action Robot Policy",
        description="We present a robot policy. It learns manipulation from demonstrations.",
        raw_excerpt="We present a robot policy. It learns manipulation from demonstrations.",
        url="https://arxiv.org/abs/2612.00123",
        published_at="2026-12-17T10:00:00Z",
        updated_at="2026-12-18T03:00:00Z",
        authors=("Ada Researcher",),
        tags=("cs.RO",),
        metadata={"arxiv_id": "2612.00123v2", "categories": ["cs.RO"]},
    )
    values.update(overrides)
    return RawRecord(**values)


def make_config():
    directory = tempfile.TemporaryDirectory()
    path = Path(directory.name) / "config.json"
    path.write_text(json.dumps(base_config(), ensure_ascii=False), encoding="utf-8")
    return directory, load_config(path)


class NormalizeTests(unittest.TestCase):
    def test_canonical_url_removes_tracking_and_fragment(self) -> None:
        self.assertEqual(
            canonical_url("HTTPS://Example.COM:443/a//b/?utm_source=x&b=2&a=1#part"),
            "https://example.com/a/b?a=1&b=2",
        )

    def test_normalize_keeps_distinct_dates_and_evidence(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        result = Normalizer().normalize(
            [FetchResult("fixture-arxiv", "Fixture", SourceStatus.OK, records=(raw_record(),))],
            config,
            FakeClock(),
        )
        item = result.items[0]
        self.assertEqual(item.published_at, "2026-12-17T10:00:00Z")
        self.assertEqual(item.updated_at, "2026-12-18T03:00:00Z")
        self.assertGreaterEqual(len(item.evidence), 2)
        self.assertEqual(item.original_sources[0].url, "https://arxiv.org/abs/2612.00123")

    def test_invalid_records_are_quarantined_with_reasons(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        records = (
            raw_record(title=""),
            raw_record(url="javascript:alert(1)"),
            raw_record(description="", raw_excerpt=""),
            raw_record(published_at="not-a-date"),
        )
        result = Normalizer().normalize(
            [FetchResult("fixture", "Fixture", SourceStatus.OK, records=records)],
            config,
            FakeClock(),
        )
        self.assertEqual(len(result.items), 0)
        self.assertEqual(len(result.issues), 4)
        reasons = " ".join(issue.reason for issue in result.issues)
        self.assertIn("标题", reasons)
        self.assertIn("链接", reasons)
        self.assertIn("摘录", reasons)
        self.assertIn("时间", reasons)


class DedupeTests(unittest.TestCase):
    def test_exact_identifiers_merge_and_keep_all_sources(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        first = raw_record(source_id="fixture-arxiv", source_name="arXiv")
        second = raw_record(
            source_id="second",
            source_type="rss",
            source_name="Mirror",
            content_type="paper",
            published_at="2026-12-17T10:00:00Z",
            updated_at="2026-12-17T10:00:00Z",
        )
        normalized = Normalizer().normalize(
            [
                FetchResult("fixture-arxiv", "arXiv", SourceStatus.OK, records=(first,)),
                FetchResult("second", "Mirror", SourceStatus.OK, records=(second,)),
            ],
            config,
            FakeClock(),
        )
        merged = Deduplicator().deduplicate(normalized.items, config)
        self.assertEqual(len(merged.items), 1)
        self.assertEqual(len(merged.items[0].original_sources), 2)
        self.assertEqual(len(merged.merges), 1)

    def test_near_duplicate_titles_merge_only_same_type(self) -> None:
        self.assertGreater(
            title_similarity("Robot Learning with a World Model", "Robot learning with a world model"),
            0.95,
        )
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        records = (
            raw_record(
                original_id="one",
                url="https://example.com/one",
                title="Robot Learning with a World Model",
                metadata={"arxiv_id": "2612.00001"},
            ),
            raw_record(
                original_id="two",
                url="https://example.com/two",
                title="Robot learning with a world model!",
                metadata={"arxiv_id": "2612.00002"},
            ),
        )
        normalized = Normalizer().normalize(
            [FetchResult("fixture", "Fixture", SourceStatus.OK, records=records)],
            config,
            FakeClock(),
        )
        merged = Deduplicator().deduplicate(normalized.items, config)
        self.assertEqual(len(merged.items), 1)
        self.assertIn("title_similarity", merged.merges[0].reason)

    def test_github_readme_mention_links_code_repository_to_paper(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        paper = raw_record(
            metadata={"arxiv_id": "2612.00123"},
            title="A Verified Embodied Robot Policy",
            url="https://arxiv.org/abs/2612.00123",
        )
        project = raw_record(
            source_type="github",
            content_type="project",
            original_id="owner/repo",
            title="owner/repo",
            description="Official code for a robot policy.",
            raw_excerpt="Official code for a robot policy.",
            url="https://github.com/owner/repo",
            metadata={
                "full_name": "owner/repo",
                "readme_excerpt": "Paper: https://arxiv.org/abs/2612.00123",
            },
        )
        normalized = Normalizer().normalize(
            [FetchResult("fixture", "Fixture", SourceStatus.OK, records=(paper, project))],
            config,
            FakeClock(),
        )
        merged = Deduplicator().deduplicate(normalized.items, config)
        by_type = {entry.content_type: entry for entry in merged.items}
        self.assertEqual(
            by_type["paper"].metadata["related_sources"][0]["content_type"],
            "project",
        )
        self.assertIn("arXiv:2612.00123", by_type["project"].metadata["related_sources"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
