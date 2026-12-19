from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from embodied_daily.config import load_config
from embodied_daily.models import ContentItem, Decision
from embodied_daily.pipeline.relevance import Curator

from test_end_to_end import base_config


def item(identifier: str, title: str, description: str, **overrides) -> ContentItem:
    values = dict(
        item_id=identifier,
        canonical_id="url:" + identifier,
        source_id="fixture",
        source_type="arxiv",
        source_name="Fixture",
        content_type="paper",
        title=title,
        description=description,
        raw_excerpt=description,
        url="https://example.com/" + identifier,
        published_at="2026-12-18T00:00:00Z",
        updated_at="2026-12-18T00:00:00Z",
        authors=["Researcher"],
        tags=["cs.RO"],
        metadata={"source_reliability": 0.95, "identifiers": ["url:https://example.com/" + identifier]},
    )
    values.update(overrides)
    return ContentItem(**values)


def make_config():
    directory = tempfile.TemporaryDirectory()
    path = Path(directory.name) / "config.json"
    path.write_text(json.dumps(base_config(), ensure_ascii=False), encoding="utf-8")
    return directory, load_config(path)


class CuratorTests(unittest.TestCase):
    def test_every_decision_has_scores_category_and_reasons(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        decisions = Curator().curate(
            [item("robot-1", "Embodied robot VLA policy", "We propose a robot manipulation model and benchmark.")],
            config,
            "2026-12-18",
        )
        entry = decisions[0]
        self.assertEqual(entry.category, "机器人基础模型")
        self.assertEqual(entry.decision, Decision.SELECT)
        self.assertTrue(entry.reasons)
        self.assertEqual(set(entry.component_scores), set(config.scoring.weights))

    def test_unrelated_and_low_score_items_are_filtered(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        decisions = Curator().curate(
            [item("finance", "Quarterly bond outlook", "A market report about interest rates.")],
            config,
            "2026-12-18",
        )
        self.assertEqual(decisions[0].decision, Decision.FILTER)
        self.assertIn("未命中", decisions[0].reasons[0])

    def test_quota_demotes_extra_items(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        items = [
            item(
                f"robot-{index}",
                f"Embodied robot VLA model {index}",
                "We propose a robot manipulation model and benchmark.",
            )
            for index in range(4)
        ]
        decisions = Curator().curate(items, config, "2026-12-18")
        selected = [entry for entry in decisions if entry.decision == Decision.SELECT]
        demoted = [entry for entry in decisions if entry.decision == Decision.DEMOTE]
        self.assertEqual(len(selected), config.run.max_per_category)
        self.assertEqual(sum(entry.priority == "S" for entry in selected), config.scoring.deep_count)
        self.assertEqual(len(demoted), 1)
        self.assertIn("论文数量上限", " ".join(demoted[0].reasons))

    def test_risk_flags_are_visible(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        decisions = Curator().curate(
            [
                item(
                    "news",
                    "Revolutionary robot announcement",
                    "The world's first revolutionary robot.",
                    content_type="news",
                    metadata={"source_reliability": 0.5},
                )
            ],
            config,
            "2026-12-18",
        )
        self.assertEqual(decisions[0].decision, Decision.FILTER)
        self.assertIn("来源可靠度偏低", decisions[0].risk_flags)
        self.assertIn("尚未独立验证", " ".join(decisions[0].risk_flags))

    def test_generic_ai_course_is_not_selected_by_partial_keyword_terms(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        decisions = Curator().curate(
            [
                item(
                    "ai-course",
                    "AI Engineering Course",
                    "Learn machine learning, transformer models, LLM inference and AI system design.",
                    source_type="github",
                    content_type="project",
                )
            ],
            config,
            "2026-12-18",
        )
        self.assertEqual(decisions[0].decision, Decision.FILTER)
        self.assertIn("未命中", decisions[0].reasons[0])

    def test_general_world_model_without_embodied_anchor_is_filtered(self) -> None:
        directory, config = make_config()
        self.addCleanup(directory.cleanup)
        decisions = Curator().curate(
            [
                item(
                    "industrial-world-model",
                    "A Policy-Agnostic World Model for Production Scheduling",
                    "The world model supports action prediction for factory scheduling and planning.",
                )
            ],
            config,
            "2026-12-18",
        )
        self.assertEqual(decisions[0].decision, Decision.FILTER)
        self.assertIn("领域锚点", " ".join(decisions[0].reasons))

    def test_dexterous_dataset_gets_specific_category_auxiliary_tags_and_priority(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        payload = base_config()
        payload["topics"] = [
            {"name": "VLA", "category": "VLA", "keywords": ["VLA"], "weight": 1.15},
            {"name": "灵巧手", "category": "灵巧手", "keywords": ["dexterous"], "weight": 1.1},
            {"name": "基准", "category": "评测基准", "keywords": ["benchmark", "dataset"], "weight": 0.9},
            {"name": "基础", "category": "机器人基础模型", "keywords": ["robot learning"], "weight": 1.0},
        ]
        path = Path(temp.name) / "granular.json"
        import json

        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        config = load_config(path)
        decisions = Curator().curate(
            [
                item(
                    "dexterous",
                    "A Dexterous Manipulation Dataset for Robot Learning",
                    "We present a tactile manipulation benchmark dataset for dexterous robot learning.",
                )
            ],
            config,
            "2026-12-18",
        )
        entry = decisions[0]
        self.assertEqual(entry.category, "灵巧手")
        self.assertTrue({"灵巧手", "数据集", "评测基准", "机器人操作", "机器人基础模型"} <= set(entry.tags))
        self.assertIn(entry.priority, {"S", "A", "B"})
        self.assertNotEqual(entry.priority, "-")

    def test_eligible_project_is_kept_when_papers_would_take_all_slots(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        payload = base_config()
        payload["run"]["max_items"] = 2
        payload["run"]["max_per_category"] = 2
        path = Path(temp.name) / "diverse.json"
        import json

        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        config = load_config(path)
        decisions = Curator().curate(
            [
                item(
                    "paper-1",
                    "Embodied robot VLA policy one",
                    "We propose a robot manipulation model and benchmark.",
                ),
                item(
                    "paper-2",
                    "Embodied robot VLA policy two",
                    "We present a robot manipulation framework and dataset.",
                ),
                item(
                    "repo-1",
                    "open-robot-policy",
                    "An open-source robot learning framework for manipulation.",
                    source_type="github",
                    content_type="project",
                    metadata={"source_reliability": 0.9, "full_name": "lab/repo"},
                ),
            ],
            config,
            "2026-12-18",
        )
        selected = [entry for entry in decisions if entry.decision == Decision.SELECT]
        self.assertEqual(len(selected), 2)
        self.assertIn("repo-1", {entry.item_id for entry in selected})


if __name__ == "__main__":
    unittest.main()
