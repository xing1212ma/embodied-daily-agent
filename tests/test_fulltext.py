from __future__ import annotations

import unittest

from embodied_daily.config import FullTextConfig
from embodied_daily.http import HttpError
from embodied_daily.models import ContentItem
from embodied_daily.pipeline.fulltext import FullTextFetcher

from support import FakeClock, FakeHttp


HTML_URL = "https://arxiv.org/html/2612.90001v1"
PDF_URL = "https://arxiv.org/pdf/2612.90001v1"


def paper() -> ContentItem:
    return ContentItem(
        item_id="paper-1",
        canonical_id="arxiv:2612.90001",
        source_id="arxiv",
        source_type="arxiv",
        source_name="arXiv",
        content_type="paper",
        title="A Robot Policy",
        description="Abstract text.",
        raw_excerpt="Abstract text.",
        url="https://arxiv.org/abs/2612.90001v1",
        pdf_url=PDF_URL,
        published_at="2026-12-18T00:00:00Z",
        metadata={"arxiv_id": "2612.90001v1"},
    )


def fulltext_config(**overrides) -> FullTextConfig:
    values = dict(
        enabled=True,
        html_first=True,
        pdf_fallback=True,
        max_html_bytes=5_000_000,
        max_pdf_bytes=25_000_000,
        max_characters=300_000,
        max_pages=200,
        min_html_characters=80,
        timeout_seconds=30,
        max_workers=3,
        max_deep_analysis=2,
    )
    values.update(overrides)
    return FullTextConfig(**values)


class FullTextTests(unittest.TestCase):
    def test_complete_html_is_used_without_pdf_request(self) -> None:
        html = """
        <html><body>
          <nav>Ignore this navigation</nav>
          <h1>A Robot Policy</h1>
          <h2>Abstract</h2><p>We study embodied robot manipulation.</p>
          <h2>Method</h2><p>We propose a structured policy with memory and tool use.</p>
          <h2>Experiments</h2><p>Evaluation uses simulation and records exact metrics.</p>
          <h2>Results</h2><p>The method reports 88.2% success on SimBench.</p>
          <h2>Limitations</h2><p>Real robot deployment is not evaluated.</p>
        </body></html>
        """
        http = FakeHttp({HTML_URL: html.encode()})
        document = FullTextFetcher(fulltext_config(), FakeClock()).fetch(paper(), http)
        self.assertEqual(document.source_format, "html")
        self.assertEqual(document.status, "ok")
        self.assertEqual(
            {section.normalized_kind for section in document.sections},
            {"abstract", "method", "experiment", "results", "limitations"},
        )
        self.assertNotIn("Ignore this navigation", document.plain_text)
        self.assertEqual([call[0] for call in http.calls], [HTML_URL])

    def test_incomplete_html_falls_back_to_pdf_with_page_locations(self) -> None:
        pages = [
            "Abstract\nWe present an embodied robot policy.",
            "Method\nWe describe a structured planner for manipulation.",
            "Experiments\nEvaluation includes baseline comparisons.\nResults\nThe policy achieves 73.3% success.",
            "Limitations\nReal-world deployment remains limited.",
        ]
        http = FakeHttp(
            {
                HTML_URL: b"<html><body><p>Too short.</p></body></html>",
                PDF_URL: b"%PDF-FAKE",
            }
        )
        fetcher = FullTextFetcher(
            fulltext_config(),
            FakeClock(),
            pdf_extractor=lambda body, maximum: (pages, len(pages), "test"),
        )
        document = fetcher.fetch(paper(), http)
        self.assertEqual(document.source_format, "pdf")
        self.assertEqual(document.status, "ok")
        self.assertEqual(document.page_count, 4)
        self.assertTrue(any(issue.startswith("html:") for issue in document.issues))
        result_paragraphs = [
            paragraph
            for section in document.sections
            if section.normalized_kind == "results"
            for paragraph in section.paragraphs
        ]
        self.assertEqual(result_paragraphs[0].page, 3)
        self.assertIn("73.3%", result_paragraphs[0].text)
        self.assertEqual([call[0] for call in http.calls], [HTML_URL, PDF_URL])

    def test_unreliable_pdf_page_is_excluded_and_reported(self) -> None:
        pages = [
            "Abstract\nA clean abstract paragraph for testing.",
            "Experiments\n\ufffd\ufffd\ufffd 91.2% broken output \ufffd\ufffd",
            "Method\nA clean method paragraph with enough text for extraction.",
        ]
        http = FakeHttp({HTML_URL: b"<html></html>", PDF_URL: b"%PDF-FAKE"})
        document = FullTextFetcher(
            fulltext_config(),
            FakeClock(),
            pdf_extractor=lambda body, maximum: (pages, len(pages), "test"),
        ).fetch(paper(), http)
        self.assertEqual(document.source_format, "pdf")
        self.assertIn("html:html_too_short", document.issues)
        self.assertIn("page_2_unreliable", document.issues)
        self.assertNotIn("91.2%", document.plain_text)
        self.assertEqual(
            {section.normalized_kind for section in document.sections},
            {"abstract", "method"},
        )

    def test_both_html_and_pdf_failures_return_explicit_unavailable(self) -> None:
        http = FakeHttp(
            {
                HTML_URL: HttpError("http_error", "HTML unavailable", status=404),
                PDF_URL: HttpError("timeout", "PDF timed out"),
            }
        )
        document = FullTextFetcher(
            fulltext_config(),
            FakeClock(),
            pdf_extractor=lambda body, maximum: ([], 0, "test"),
        ).fetch(paper(), http)
        self.assertEqual(document.source_format, "unavailable")
        self.assertEqual(document.status, "unavailable")
        self.assertTrue(any(issue.startswith("html:") for issue in document.issues))
        self.assertTrue(any(issue.startswith("pdf:") for issue in document.issues))


if __name__ == "__main__":
    unittest.main()
