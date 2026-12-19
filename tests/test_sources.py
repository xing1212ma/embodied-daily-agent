from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from embodied_daily.config import SourceSpec
from embodied_daily.http import HttpClient, HttpError
from embodied_daily.models import SourceStatus
from embodied_daily.models import ContentItem, Evidence
from embodied_daily.pipeline.verify import SourceVerifier
from embodied_daily.sources.arxiv import ArxivConnector
from embodied_daily.sources.fixture import FixtureConnector
from embodied_daily.sources.github import GitHubConnector
from embodied_daily.sources.rss import RssConnector

from support import FakeClock, FakeHttp, ResponseSpec, ScriptedTransport


ARXIV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>https://arxiv.org/abs/2612.00123v1</id>
    <updated>2026-12-18T02:00:00Z</updated>
    <published>2026-12-17T10:00:00Z</published>
    <title>A Robot Foundation Model</title>
    <summary>We present an embodied robot system.</summary>
    <author><name>Ada Researcher</name></author>
    <category term="cs.RO"/>
    <arxiv:primary_category term="cs.RO"/>
    <link href="https://arxiv.org/abs/2612.00123" rel="alternate"/>
    <link href="https://arxiv.org/pdf/2612.00123" rel="related" title="pdf" type="application/pdf"/>
  </entry>
</feed>"""

RSS_XML = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>Official</title>
<item><title>Robot update</title><description>&lt;p&gt;Official robot release.&lt;/p&gt;</description>
<link>https://example.com/robot-update</link><pubDate>Thu, 18 Dec 2026 08:00:00 GMT</pubDate>
<guid>news-1</guid><category>Robotics</category></item>
</channel></rss>"""


class SourceParserTests(unittest.TestCase):
    def spec(self, source_type: str, **kwargs) -> SourceSpec:
        defaults = dict(
            id=f"test-{source_type}",
            type=source_type,
            name=f"Test {source_type}",
            enabled=True,
            reliability=0.9,
            max_results=5,
        )
        defaults.update(kwargs)
        return SourceSpec(**defaults)

    def test_arxiv_parser_keeps_dates_links_and_categories(self) -> None:
        http = FakeHttp({})
        url = (
            "https://export.arxiv.org/api/query?search_query=cat%3Acs.RO&start=0"
            "&max_results=5&sortBy=submittedDate&sortOrder=descending"
        )
        http.responses[url] = ARXIV_XML.encode()
        result = ArxivConnector().fetch(self.spec("arxiv", query="cat:cs.RO"), http, FakeClock())
        self.assertEqual(result.status, SourceStatus.OK)
        record = result.records[0]
        self.assertEqual(record.original_id, "2612.00123v1")
        self.assertEqual(record.published_at, "2026-12-17T10:00:00Z")
        self.assertEqual(record.updated_at, "2026-12-18T02:00:00Z")
        self.assertEqual(record.authors, ("Ada Researcher",))
        self.assertEqual(record.pdf_url, "https://arxiv.org/pdf/2612.00123")
        self.assertIn("cs.RO", record.tags)

    def test_github_parser_and_token_header(self) -> None:
        payload = {
            "items": [
                {
                    "id": 42,
                    "full_name": "lab/robot-model",
                    "html_url": "https://github.com/lab/robot-model",
                    "description": "Embodied robot policy",
                    "created_at": "2026-12-01T00:00:00Z",
                    "updated_at": "2026-12-17T00:00:00Z",
                    "pushed_at": "2026-12-18T00:00:00Z",
                    "stargazers_count": 123,
                    "forks_count": 4,
                    "language": "Python",
                    "topics": ["robotics"],
                    "license": {"spdx_id": "Apache-2.0"},
                    "archived": False,
                }
            ]
        }
        http = FakeHttp({})
        url = "https://api.github.com/search/repositories?q=embodied+AI&sort=updated&order=desc&per_page=5"
        http.responses[url] = json.dumps(payload).encode()
        with patch.dict(os.environ, {"EMBODIED_DAILY_GITHUB_TOKEN": "secret-token"}):
            result = GitHubConnector().fetch(
                self.spec("github", query="embodied AI"),
                http,
                FakeClock(),
            )
        self.assertEqual(result.status, SourceStatus.OK)
        self.assertEqual(http.calls[0][1]["Authorization"], "Bearer secret-token")
        record = result.records[0]
        self.assertEqual(record.metadata["stargazers_count"], 123)
        self.assertEqual(record.published_at, "2026-12-01T00:00:00Z")
        self.assertEqual(record.updated_at, "2026-12-18T00:00:00Z")

    def test_rss_parses_html_text_safely(self) -> None:
        http = FakeHttp({"https://example.com/feed.xml": RSS_XML.encode()})
        result = RssConnector().fetch(
            self.spec("rss", url="https://example.com/feed.xml"),
            http,
            FakeClock(),
        )
        self.assertEqual(result.status, SourceStatus.OK)
        self.assertEqual(result.records[0].description, "Official robot release.")
        self.assertEqual(result.records[0].published_at, "2026-12-18T08:00:00Z")

    def test_malformed_feed_becomes_parse_error(self) -> None:
        http = FakeHttp({"https://example.com/feed.xml": b"<rss><broken>"})
        result = RssConnector().fetch(
            self.spec("rss", url="https://example.com/feed.xml"),
            http,
            FakeClock(),
        )
        self.assertEqual(result.status, SourceStatus.PARSE_ERROR)
        self.assertEqual(result.error_code, "parse_error")

    def test_config_accepts_an_additional_rss_feed_without_code_changes(self) -> None:
        from embodied_daily.config import load_config
        from test_end_to_end import base_config

        payload = base_config()
        payload["sources"].append(
            {
                "id": "new-official-feed",
                "type": "rss",
                "name": "New official feed",
                "enabled": True,
                "reliability": 0.9,
                "max_results": 3,
                "url": "https://example.com/official.xml",
            }
        )
        with tempfile.TemporaryDirectory() as raw_dir:
            path = Path(raw_dir) / "config.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            config = load_config(path)
        self.assertIn("new-official-feed", [source.id for source in config.sources])


class HttpTests(unittest.TestCase):
    def test_transient_failure_retries_twice_then_succeeds(self) -> None:
        transport = ScriptedTransport(
            [
                ResponseSpec(status=500, body=b"error"),
                ResponseSpec(status=503, body=b"error"),
                ResponseSpec(status=200, body=b"ok"),
            ]
        )
        clock = FakeClock()
        client = HttpClient(max_retries=2, base_delay=0.5, clock=clock, transport=transport)
        response = client.request("https://example.com/data")
        self.assertEqual(response.text, "ok")
        self.assertEqual(response.attempts, 3)
        self.assertEqual(clock.sleeps, [0.5, 1.0])

    def test_permanent_error_is_not_retried(self) -> None:
        transport = ScriptedTransport([ResponseSpec(status=404, body=b"not found")])
        client = HttpClient(max_retries=2, clock=FakeClock(), transport=transport)
        with self.assertRaises(HttpError) as caught:
            client.request("https://example.com/data")
        self.assertEqual(caught.exception.error_code, "http_error")
        self.assertEqual(len(transport.calls), 1)

    def test_rate_limit_honors_large_retry_after_as_terminal(self) -> None:
        transport = ScriptedTransport(
            [ResponseSpec(status=429, headers={"Retry-After": "60"}, body=b"limited")]
        )
        client = HttpClient(max_retries=2, max_retry_after=5, clock=FakeClock(), transport=transport)
        with self.assertRaises(HttpError) as caught:
            client.request("https://example.com/data")
        self.assertEqual(caught.exception.error_code, "rate_limited")
        self.assertEqual(caught.exception.retry_after, 60)

    def test_response_limit_and_invalid_scheme(self) -> None:
        transport = ScriptedTransport([ResponseSpec(status=200, body=b"x" * 20)])
        client = HttpClient(max_response_bytes=10, clock=FakeClock(), transport=transport)
        with self.assertRaises(HttpError) as caught:
            client.request("https://example.com/data")
        self.assertEqual(caught.exception.error_code, "response_too_large")
        with self.assertRaises(HttpError):
            client.request("file:///secret.txt")

    def test_timeout_becomes_error_without_secret_in_message(self) -> None:
        transport = ScriptedTransport([ResponseSpec(error=TimeoutError("token=should-not-leak"))])
        client = HttpClient(max_retries=0, clock=FakeClock(), transport=transport)
        with self.assertRaises(HttpError) as caught:
            client.request("https://example.com/data?token=also-secret")
        self.assertEqual(caught.exception.error_code, "timeout")
        self.assertNotIn("secret", str(caught.exception))


class FixtureConnectorTests(unittest.TestCase):
    def test_fixture_cannot_escape_fixture_directory(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            spec = SourceSpec(
                id="fixture",
                type="fixture",
                name="Fixture",
                enabled=True,
                reliability=1,
                max_results=2,
                options={"file": "../outside.json"},
            )
            result = FixtureConnector(Path(raw_dir)).fetch(spec, FakeHttp({}), FakeClock())
            self.assertEqual(result.status, SourceStatus.PARSE_ERROR)


class SourceVerifierTests(unittest.TestCase):
    def item(self, url: str = "https://research.example.edu/papers/robot-policy") -> ContentItem:
        quote = "We propose a verified robot policy for manipulation."
        return ContentItem(
            item_id="paper-1",
            canonical_id="arxiv:2612.90001",
            source_id="arxiv",
            source_type="arxiv",
            source_name="arXiv",
            content_type="paper",
            title="A Verified Robot Policy",
            description=quote,
            raw_excerpt=quote,
            url=url,
            published_at="2026-12-17T10:00:00Z",
            updated_at="2026-12-17T10:00:00Z",
            collected_at="2026-12-18T00:00:00Z",
            metadata={
                "arxiv_id": "2612.90001v1",
                "source_fetch": {
                    "mode_source": "network",
                    "response_sha256": "abc123",
                    "fetched_at": "2026-12-18T00:00:00Z",
                },
            },
            evidence=[
                Evidence(
                    evidence_id="paper-1-text",
                    item_id="paper-1",
                    kind="description",
                    locator="description",
                    quote=quote,
                    url=url,
                )
            ],
        )

    def test_live_verification_checks_page_and_title_match(self) -> None:
        item = self.item()
        http = FakeHttp(
            {
                item.url: b"<html><title>A Verified Robot Policy</title><body>Paper abstract.</body></html>"
            }
        )
        result = SourceVerifier(http, FakeClock()).verify(
            [item],
            {item.item_id},
            mode="live",
        )[item.item_id]
        self.assertEqual(result.status, "verified")
        self.assertTrue(result.checks["exact_evidence"])
        self.assertTrue(result.checks["page_access"])
        self.assertTrue(result.checks["title_match"])
        self.assertFalse(result.critical)

    def test_reserved_domain_is_rejected_in_live_mode(self) -> None:
        item = self.item(url="https://example.com/fake-news")
        result = SourceVerifier(FakeHttp({item.url: b"<html>A Verified Robot Policy</html>"}), FakeClock()).verify(
            [item],
            {item.item_id},
            mode="live",
        )[item.item_id]
        self.assertTrue(result.critical)
        self.assertEqual(result.status, "rejected")
        self.assertIn("reserved_or_local_domain", result.issues)

    def test_quote_not_in_source_is_rejected(self) -> None:
        item = self.item()
        item.evidence[0] = Evidence(
            evidence_id="paper-1-text",
            item_id="paper-1",
            kind="description",
            locator="description",
            quote="This sentence is absent from the fetched abstract.",
            url=item.url,
        )
        result = SourceVerifier(
            FakeHttp({item.url: b"<html>A Verified Robot Policy</html>"}),
            FakeClock(),
        ).verify([item], {item.item_id}, mode="live")[item.item_id]
        self.assertTrue(result.critical)
        self.assertTrue(any(issue.startswith("evidence_not_verbatim") for issue in result.issues))

    def test_fixture_mode_is_explicitly_simulated_not_verified_news(self) -> None:
        item = self.item(url="https://example.com/demo")
        result = SourceVerifier(FakeHttp({}), FakeClock()).verify(
            [item],
            {item.item_id},
            mode="fixture",
        )[item.item_id]
        self.assertEqual(result.status, "simulated")
        self.assertIn("不是真实新闻", result.summary)


if __name__ == "__main__":
    unittest.main()
