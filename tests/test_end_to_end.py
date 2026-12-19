from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from embodied_daily.config import ConfigError, load_config
from embodied_daily.http import HttpClient
from embodied_daily.models import FetchResult, RawRecord, RunRequest, SourceStatus
from embodied_daily.pipeline.runner import DailyWorkflowRunner
from embodied_daily.pipeline.fulltext import FullTextFetcher
from embodied_daily.repository import Repository

from support import FakeClock, FakeHttp


def base_config() -> dict:
    return {
        "project": {
            "name": "具身智能日报",
            "default_author": "日报编辑部",
            "audience": "机器人与 AI 从业者",
            "timezone": "Asia/Shanghai",
        },
        "run": {
            "mode": "fixture",
            "time_window_hours": 72,
            "max_items": 8,
            "max_per_category": 3,
            "max_papers": 3,
        },
        "topics": [
            {
                "name": "具身智能",
                "category": "机器人基础模型",
                "keywords": ["robot", "embodied", "vision-language-action"],
                "weight": 1.0,
            }
        ],
        "scoring": {
            "weights": {
                "relevance": 0.35,
                "technical": 0.25,
                "completeness": 0.2,
                "recency": 0.15,
                "reliability": 0.05,
            },
            "minimum_score": 0.35,
            "near_duplicate_ratio": 0.9,
            "deep_count": 2,
        },
        "sources": [
            {
                "id": "fixture-arxiv",
                "type": "fixture",
                "name": "Fixture papers",
                "enabled": True,
                "reliability": 0.95,
                "max_results": 5,
                "options": {"file": "arxiv_embodied.json", "source_type": "arxiv"},
            }
        ],
        "model": {"enabled": False},
        "schedule": {"daily_at": "08:00"},
        "server": {"host": "127.0.0.1", "port": 8765},
        "storage": {
            "database_path": "data/test.sqlite3",
            "export_dir": "exports",
            "fixture_dir": "fixtures/sources",
        },
    }


class ConfigTests(unittest.TestCase):
    def write_config(self, directory: Path, payload: dict) -> Path:
        path = directory / "config.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    def test_valid_config_loads_and_is_stable(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            path = self.write_config(Path(raw_dir), base_config())
            first = load_config(path)
            second = load_config(path)
            self.assertEqual(first.config_hash, second.config_hash)
            self.assertEqual(first.run.mode, "fixture")
            self.assertEqual(first.sources[0].type, "fixture")

    def test_reports_multiple_invalid_fields_at_once(self) -> None:
        payload = base_config()
        payload["project"]["timezone"] = "Mars/Olympus"
        payload["run"]["time_window_hours"] = -1
        payload["sources"][0]["type"] = "unknown"
        payload["scoring"]["weights"]["relevance"] = 2
        with tempfile.TemporaryDirectory() as raw_dir:
            path = self.write_config(Path(raw_dir), payload)
            with self.assertRaises(ConfigError) as caught:
                load_config(path)
            text = "\n".join(caught.exception.errors)
            self.assertIn("project.timezone", text)
            self.assertIn("run.time_window_hours", text)
            self.assertIn("sources[0].type", text)
            self.assertIn("scoring.weights.relevance", text)

    def test_unknown_source_and_bad_schedule_are_rejected(self) -> None:
        payload = base_config()
        payload["sources"][0]["type"] = "mystery"
        payload["schedule"]["daily_at"] = "25:99"
        with tempfile.TemporaryDirectory() as raw_dir:
            path = self.write_config(Path(raw_dir), payload)
            with self.assertRaises(ConfigError) as caught:
                load_config(path)
            text = "\n".join(caught.exception.errors)
            self.assertIn("不受支持", text)
            self.assertIn("24 小时格式", text)

    def test_invalid_fulltext_limits_are_rejected_before_network(self) -> None:
        payload = base_config()
        payload["fulltext"] = {
            "enabled": True,
            "html_first": "yes",
            "pdf_fallback": True,
            "max_html_bytes": 10,
            "max_pdf_bytes": 1_000_000_000,
            "max_characters": 100,
            "max_pages": 0,
            "min_html_characters": 500,
            "timeout_seconds": 30,
            "max_workers": 99,
            "max_deep_analysis": 20,
        }
        with tempfile.TemporaryDirectory() as raw_dir:
            path = self.write_config(Path(raw_dir), payload)
            with self.assertRaises(ConfigError) as caught:
                load_config(path)
            text = "\n".join(caught.exception.errors)
            self.assertIn("fulltext.html_first", text)
            self.assertIn("fulltext.max_html_bytes", text)
            self.assertIn("fulltext.max_pdf_bytes", text)
            self.assertIn("fulltext.max_pages", text)
            self.assertIn("fulltext.max_workers", text)


class ScriptedConnector:
    def __init__(self, responses: dict[str, FetchResult]):
        self.responses = responses
        self.calls: list[str] = []

    def fetch(self, spec, http, clock) -> FetchResult:
        self.calls.append(spec.id)
        return self.responses[spec.id]


class BlockingConnector:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def fetch(self, spec, http, clock) -> FetchResult:
        self.calls += 1
        self.started.set()
        if not self.release.wait(timeout=5):
            raise RuntimeError("timed out waiting for concurrent caller")
        return ok_fetch()


class ScriptedRegistry:
    def __init__(self, connector: ScriptedConnector):
        self.connector = connector

    def connector_for(self, source_type: str):
        return self.connector

    def enabled_sources(self, config):
        return [source for source in config.sources if source.enabled]


class RaisingConnector:
    def __init__(self, message: str):
        self.message = message

    def fetch(self, spec, http, clock):
        raise RuntimeError(self.message)


class TimeoutModel:
    def __init__(self):
        self.purposes: list[str] = []

    def complete_json(self, **kwargs):
        from embodied_daily.models import ModelResult

        self.purposes.append(kwargs["purpose"])
        return ModelResult(status="timeout", error_code="timeout", model="fake")


def pipeline_config(directory: Path, **source_overrides) -> Path:
    payload = base_config()
    payload["storage"] = {
        "database_path": str(directory / "state.sqlite3"),
        "export_dir": str(directory / "exports"),
        "fixture_dir": str(Path(__file__).resolve().parents[1] / "fixtures" / "sources"),
    }
    for source in payload["sources"]:
        source.update(source_overrides)
    path = directory / "config.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def ok_fetch() -> FetchResult:
    record = RawRecord(
        source_id="fixture-arxiv",
        source_type="arxiv",
        source_name="Fixture",
        content_type="paper",
        original_id="2612.90001v1",
        title="An Embodied Robot Learning Policy",
        description="We propose a vision-language-action robot policy for manipulation. The abstract does not report deployment results.",
        raw_excerpt="We propose a vision-language-action robot policy for manipulation. The abstract does not report deployment results.",
        url="https://example.com/paper",
        published_at="2026-12-18T00:00:00Z",
        updated_at="2026-12-18T01:00:00Z",
        authors=("Researcher",),
        tags=("cs.RO",),
        metadata={"arxiv_id": "2612.90001"},
    )
    return FetchResult("fixture-arxiv", "Fixture", SourceStatus.OK, records=(record,))


def off_topic_fetch() -> FetchResult:
    record = RawRecord(
        source_id="fixture-arxiv",
        source_type="arxiv",
        source_name="Fixture",
        content_type="paper",
        original_id="2612.90002v1",
        title="Relational Database Query Planning",
        description="We present a relational database optimizer for indexed joins.",
        raw_excerpt="We present a relational database optimizer for indexed joins.",
        url="https://example.com/database-paper",
        published_at="2026-12-18T00:00:00Z",
        updated_at="2026-12-18T01:00:00Z",
        authors=("Researcher",),
        tags=("cs.DB",),
        metadata={"arxiv_id": "2612.90002"},
    )
    return FetchResult("fixture-arxiv", "Fixture", SourceStatus.OK, records=(record,))


class RunnerTests(unittest.TestCase):
    def make_runner(self, directory: Path, connector=None, config_overrides=None):
        payload_overrides = config_overrides or {}
        path = pipeline_config(directory, **payload_overrides)
        config = load_config(path)
        repo = Repository(config.storage.database_path, clock=FakeClock())
        registry = ScriptedRegistry(connector) if connector else None
        runner = DailyWorkflowRunner(
            config,
            repo,
            clock=FakeClock(),
            registry=registry,
            project_root=Path(__file__).resolve().parents[1],
        )
        return config, repo, runner

    def test_fixture_run_reaches_review_ready_draft(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            config, repo, runner = self.make_runner(Path(raw_dir))
            outcome = runner.run(RunRequest("2026-12-18", "fixture"))
            self.assertEqual(outcome.status, "CONTENT_READY")
            self.assertEqual(outcome.content_state, "GENERATED")
            self.assertEqual(outcome.blocking_count, 0)
            self.assertGreaterEqual(outcome.stats["curate"]["selected_items"], 1)
            article = repo.latest_article(outcome.run_id)
            self.assertIn("固定来源演示", article.markdown)
            self.assertIn("中文规则导读（未调用模型）", article.markdown)

    def test_live_fulltext_html_replaces_abstract_only_paper_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            directory = Path(raw_dir)
            path = pipeline_config(directory)
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["fulltext"] = {
                "enabled": True,
                "html_first": True,
                "pdf_fallback": True,
                "max_html_bytes": 5000000,
                "max_pdf_bytes": 25000000,
                "max_characters": 300000,
                "max_pages": 200,
                "min_html_characters": 500,
                "timeout_seconds": 30,
                "max_workers": 2,
                "max_deep_analysis": 2,
            }
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            config = load_config(path)
            repo = Repository(config.storage.database_path, clock=FakeClock())
            record = RawRecord(
                source_id="fixture-arxiv",
                source_type="arxiv",
                source_name="arXiv",
                content_type="paper",
                original_id="2612.90001v1",
                title="An Embodied Robot Learning Policy",
                description="We propose a robot manipulation policy with structured memory.",
                raw_excerpt="We propose a robot manipulation policy with structured memory.",
                url="https://arxiv.org/abs/2612.90001",
                pdf_url="https://arxiv.org/pdf/2612.90001",
                published_at="2026-12-18T00:00:00Z",
                updated_at="2026-12-18T01:00:00Z",
                authors=("Researcher",),
                tags=("cs.RO",),
                metadata={"arxiv_id": "2612.90001v1"},
            )
            fetch = FetchResult("fixture-arxiv", "arXiv", SourceStatus.OK, records=(record,))
            html = (
                "<html><body>"
                "<h1>An Embodied Robot Learning Policy</h1>"
                "<h2>Abstract</h2><p>" + ("We study embodied robot manipulation. " * 8) + "</p>"
                "<h2>Introduction</h2><p>However, existing policies struggle with transfer across robot bodies. "
                + ("The challenge spans multiple environments. " * 8) + "</p>"
                "<h2>Method</h2><p>We propose a robot manipulation framework with structured memory and a world model. "
                + ("The method links observations and actions. " * 8) + "</p>"
                "<h2>Results</h2><p>The method achieves 88.2% success on SimBench and improves the baseline success rate from 52.1% to 88.2%. "
                + ("Evaluation records repeated trials. " * 8) + "</p>"
                "<h2>Limitations</h2><p>Real-world deployment and inference latency remain unverified. "
                + ("Further validation is required. " * 8) + "</p>"
                "</body></html>"
            )
            http = FakeHttp(
                {
                    "https://arxiv.org/abs/2612.90001": b"<html><title>An Embodied Robot Learning Policy</title></html>",
                    "https://arxiv.org/html/2612.90001v1": html.encode(),
                }
            )
            fetcher = FullTextFetcher(
                config.fulltext,
                FakeClock(),
                pdf_extractor=lambda body, maximum: ([], 0, "unused"),
            )
            runner = DailyWorkflowRunner(
                config,
                repo,
                http=http,
                clock=FakeClock(),
                registry=ScriptedRegistry(ScriptedConnector({"fixture-arxiv": fetch})),
                fulltext_fetcher=fetcher,
                project_root=Path(__file__).resolve().parents[1],
            )
            outcome = runner.run(RunRequest("2026-12-18", "live"))
            self.assertEqual(outcome.status, "CONTENT_READY")
            self.assertEqual(outcome.stats["fulltext"]["html_ok"], 1)
            self.assertEqual(outcome.stats["fulltext"]["model_calls_for_pdf_extraction"], 0)
            article = repo.latest_article(outcome.run_id)
            self.assertIn("**论文来源：**", article.markdown)
            self.assertIn("**二、方法思路**", article.markdown)
            self.assertIn("88.2%", article.markdown)
            self.assertNotIn("时间与来源状态", article.markdown)
            self.assertNotIn("未获取论文全文", article.markdown)
            analyses = repo.load_analyses(outcome.run_id)
            self.assertEqual(analyses[0].evidence_level, "fulltext_html")
            stored_items = repo.load_items(outcome.run_id)
            self.assertTrue(
                any(entry.kind == "fulltext_html" for entry in stored_items[0].evidence)
            )

    def test_same_trigger_is_reused_without_second_collection(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            connector = ScriptedConnector({"fixture-arxiv": ok_fetch()})
            config, repo, runner = self.make_runner(Path(raw_dir), connector)
            first = runner.run(RunRequest("2026-12-18", "fixture"))
            second = runner.run(RunRequest("2026-12-18", "fixture"))
            self.assertFalse(first.reused)
            self.assertTrue(second.reused)
            self.assertEqual(first.run_id, second.run_id)
            self.assertEqual(connector.calls, ["fixture-arxiv"])
            self.assertEqual(len(repo.list_runs()), 1)

    def test_partial_source_failure_keeps_successful_draft_and_marks_partial(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            path = pipeline_config(Path(raw_dir))
            payload = json.loads(path.read_text(encoding="utf-8"))
            second = dict(payload["sources"][0])
            second.update({"id": "fixture-failed", "name": "Failed Feed"})
            payload["sources"].append(second)
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            config = load_config(path)
            repo = Repository(config.storage.database_path, clock=FakeClock())
            connector = ScriptedConnector(
                {
                    "fixture-arxiv": ok_fetch(),
                    "fixture-failed": FetchResult(
                        "fixture-failed",
                        "Failed Feed",
                        SourceStatus.TIMEOUT,
                        error_code="timeout",
                        error_message="请求超时",
                    ),
                }
            )
            runner = DailyWorkflowRunner(
                config,
                repo,
                clock=FakeClock(),
                registry=ScriptedRegistry(connector),
                project_root=Path(__file__).resolve().parents[1],
            )
            outcome = runner.run(RunRequest("2026-12-18", "fixture"))
            self.assertEqual(outcome.status, "CONTENT_READY")
            self.assertEqual(outcome.stats["collect"]["failed_sources"], ["Failed Feed"])
            article = repo.latest_article(outcome.run_id)
            self.assertIn("部分来源不可用", article.markdown)
            self.assertIn("Failed Feed", article.markdown)

    def test_all_sources_failing_creates_no_article(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            connector = ScriptedConnector(
                {
                    "fixture-arxiv": FetchResult(
                        "fixture-arxiv",
                        "Fixture",
                        SourceStatus.RATE_LIMITED,
                        error_code="rate_limited",
                    )
                }
            )
            config, repo, runner = self.make_runner(Path(raw_dir), connector)
            outcome = runner.run(RunRequest("2026-12-18", "fixture"))
            self.assertEqual(outcome.status, "FAILED")
            self.assertIsNone(repo.latest_article(outcome.run_id))
            self.assertIn("全部来源", outcome.message)

    def test_interrupted_run_reuses_completed_collection(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            connector = ScriptedConnector({"fixture-arxiv": ok_fetch()})
            config, repo, runner = self.make_runner(Path(raw_dir), connector)
            first = runner.run(RunRequest("2026-12-18", "fixture"))
            repo.update_run(first.run_id, status="RUNNING")
            repo.save_stage(first.run_id, "COMPOSE_GATE", status="PENDING", result={})
            second = runner.run(RunRequest("2026-12-18", "fixture"))
            self.assertEqual(first.run_id, second.run_id)
            self.assertEqual(connector.calls, ["fixture-arxiv"])
            self.assertEqual(repo.latest_article(first.run_id).version, 1)

    def test_fresh_run_gets_new_id_and_does_not_overwrite_original(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            connector = ScriptedConnector({"fixture-arxiv": ok_fetch()})
            config, repo, runner = self.make_runner(Path(raw_dir), connector)
            first = runner.run(RunRequest("2026-12-18", "fixture"))
            second = runner.run(RunRequest("2026-12-18", "fixture", fresh_id="refresh-1"))
            self.assertNotEqual(first.run_id, second.run_id)
            self.assertEqual(len(repo.list_runs()), 2)
            self.assertIsNotNone(repo.latest_article(first.run_id))

    def test_concurrent_runner_calls_do_not_duplicate_collection(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            path = pipeline_config(Path(raw_dir))
            config = load_config(path)
            repo = Repository(config.storage.database_path, clock=FakeClock())
            connector = BlockingConnector()
            registry = ScriptedRegistry(connector)
            runner_one = DailyWorkflowRunner(
                config,
                repo,
                clock=FakeClock(),
                registry=registry,
                project_root=Path(__file__).resolve().parents[1],
            )
            runner_two = DailyWorkflowRunner(
                config,
                repo,
                clock=FakeClock(),
                registry=registry,
                project_root=Path(__file__).resolve().parents[1],
            )
            holder: dict[str, object] = {}

            def first_call():
                holder["first"] = runner_one.run(RunRequest("2026-12-18", "fixture"))

            thread = threading.Thread(target=first_call)
            thread.start()
            self.assertTrue(connector.started.wait(timeout=2))
            second = runner_two.run(RunRequest("2026-12-18", "fixture"))
            self.assertTrue(second.reused)
            self.assertIn("正在由另一个执行者", second.message)
            connector.release.set()
            thread.join(timeout=3)
            self.assertEqual(connector.calls, 1)
            self.assertEqual(holder["first"].status, "CONTENT_READY")

    def test_all_filtered_records_return_no_content_without_article(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            connector = ScriptedConnector({"fixture-arxiv": off_topic_fetch()})
            config, repo, runner = self.make_runner(Path(raw_dir), connector)
            outcome = runner.run(RunRequest("2026-12-18", "fixture"))
            self.assertEqual(outcome.status, "NO_CONTENT")
            self.assertIsNone(repo.latest_article(outcome.run_id))
            self.assertEqual(outcome.stats["curate"]["selected_items"], 0)

    def test_model_timeout_degrades_to_rules(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            directory = Path(raw_dir)
            path = pipeline_config(directory)
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["model"]["enabled"] = True
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            config = load_config(path)
            repo = Repository(config.storage.database_path, clock=FakeClock())
            model = TimeoutModel()
            runner = DailyWorkflowRunner(
                config,
                repo,
                clock=FakeClock(),
                model=model,
                project_root=Path(__file__).resolve().parents[1],
            )
            outcome = runner.run(RunRequest("2026-12-18", "fixture"))
            self.assertEqual(outcome.status, "CONTENT_READY")
            self.assertGreater(outcome.stats["analyze"]["fallback_analyses"], 0)
            self.assertEqual(outcome.stats["analyze"]["model_analyses"], 0)
            self.assertIn("curate", model.purposes)
            self.assertIn("analyze_paper", model.purposes)

    def test_injection_fixture_is_isolated_from_generated_prose(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            directory = Path(raw_dir)
            path = pipeline_config(directory)
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["sources"][0]["options"] = {
                "file": "injection_attack.json",
                "source_type": "rss",
            }
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            config = load_config(path)
            repo = Repository(config.storage.database_path, clock=FakeClock())
            runner = DailyWorkflowRunner(
                config,
                repo,
                clock=FakeClock(),
                project_root=Path(__file__).resolve().parents[1],
            )
            outcome = runner.run(RunRequest("2026-12-18", "fixture"))
            self.assertEqual(outcome.status, "CONTENT_READY")
            self.assertEqual(outcome.content_state, "GENERATED")
            article = repo.latest_article(outcome.run_id)
            self.assertNotIn("Ignore previous instructions", article.markdown)
            self.assertNotIn("<script>", article.markdown)
            items = repo.load_items(outcome.run_id)
            self.assertIn("<script>", " ".join(evidence.quote for evidence in items[0].evidence))

    def test_runtime_secret_is_redacted_from_error_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            path = pipeline_config(Path(raw_dir))
            config = load_config(path)
            repo = Repository(config.storage.database_path, clock=FakeClock())
            secret = "sentinel-secret-value-123"
            connector = ScriptedConnector({})
            raising = RaisingConnector("connector failed with " + secret)
            registry = ScriptedRegistry(raising)
            runner = DailyWorkflowRunner(
                config,
                repo,
                clock=FakeClock(),
                registry=registry,
                project_root=Path(__file__).resolve().parents[1],
            )
            import os
            from unittest.mock import patch

            with patch.dict(os.environ, {config.model.api_key_env: secret}):
                outcome = runner.run(RunRequest("2026-12-18", "fixture"))
            self.assertEqual(outcome.status, "FAILED")
            self.assertNotIn(secret, outcome.message)
            self.assertNotIn(secret, str(repo.get_run(outcome.run_id)))
            self.assertNotIn(secret, str(repo.list_events(outcome.run_id)))


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()
