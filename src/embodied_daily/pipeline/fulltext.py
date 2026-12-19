from __future__ import annotations

import hashlib
import io
import re
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser

from ..clock import Clock, to_utc_iso
from ..config import FullTextConfig
from ..http import HttpClient, HttpError
from ..models import (
    ContentItem,
    FullTextDocument,
    FullTextParagraph,
    FullTextSection,
)


_SECTION_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"^abstract$", "abstract"),
    (r"\b(introduction|background|motivation)\b", "background"),
    (r"\brelated work\b", "related_work"),
    (
        r"\b(method|methods|approach|methodology|architecture|model architecture|"
        r"model training|training objectives|training pipeline|flow[- ]matching training|"
        r"rolling denoising|conditioning information|real-time deployment|inference|"
        r"framework|pipeline)\b",
        "method",
    ),
    (
        r"\b(experiment|experiments|experimental setup|evaluation|benchmark|"
        r"ablation|protocol)\b",
        "experiment",
    ),
    (r"\b(result|results|performance|metrics?)\b", "results"),
    (r"\b(limitation|limitations|discussion|threats to validity)\b", "limitations"),
    (r"\b(conclusion|conclusions|conclusion and future work)\b", "conclusion"),
    (r"\b(reference|references|bibliography)\b", "references"),
)


def _clean(value: str) -> str:
    value = value.replace("\u200b", " ").replace("\xa0", " ")
    return re.sub(r"\s+", " ", value).strip()


def _section_kind(heading: str) -> str:
    normalized = _clean(heading).lower().strip("0123456789. :：")
    for pattern, kind in _SECTION_PATTERNS:
        if re.search(pattern, normalized):
            return kind
    return "other"


def _looks_like_heading(line: str) -> bool:
    cleaned = re.sub(r"^\s*\d+[.)]?\s*", "", _clean(line)).strip()
    if not cleaned or len(cleaned) > 90:
        return False
    if cleaned.endswith((".", "!", "?", ";", ",")):
        return False
    if _section_kind(cleaned) != "other":
        return True
    return bool(re.match(r"^[A-Z][A-Za-z0-9 ,/&()-]{3,80}$", cleaned)) and len(cleaned.split()) <= 9


def _chunks(text: str, maximum: int = 2500) -> list[str]:
    cleaned = _clean(text)
    if not cleaned:
        return []
    if len(cleaned) <= maximum:
        return [cleaned]
    sentences = re.split(r"(?<=[.!?。！？])\s+", cleaned)
    chunks: list[str] = []
    buffer = ""
    for sentence in sentences:
        if len(sentence) > maximum:
            if buffer:
                chunks.append(buffer)
                buffer = ""
            chunks.extend(
                sentence[start : start + maximum]
                for start in range(0, len(sentence), maximum)
            )
            continue
        if buffer and len(buffer) + 1 + len(sentence) > maximum:
            chunks.append(buffer)
            buffer = sentence
        else:
            buffer = (buffer + " " + sentence).strip()
    if buffer:
        chunks.append(buffer)
    return chunks


class _PaperHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections: list[tuple[str, list[tuple[str, str]]]] = []
        self.current_heading = "Main text"
        self.current_items: list[tuple[str, str]] = []
        self.ignored_depth = 0
        self.capture_tag = ""
        self.capture: list[str] = []
        self.in_table = 0
        self.table_row: list[str] = []
        self.table_cell: list[str] = []
        self.capture_cell = False

    @staticmethod
    def _ignored(tag: str) -> bool:
        return tag in {"script", "style", "nav", "footer", "noscript"}

    def _flush_section(self) -> None:
        if self.current_items:
            self.sections.append((self.current_heading, self.current_items))
        self.current_items = []

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if self._ignored(tag):
            self.ignored_depth += 1
            return
        if self.ignored_depth:
            return
        if tag in {"h1", "h2", "h3", "h4"}:
            if self.capture_tag:
                return
            self.capture_tag = tag
            self.capture = []
        elif tag == "p" and not self.capture_tag:
            self.capture_tag = "p"
            self.capture = []
        elif tag == "figcaption" and not self.capture_tag:
            self.capture_tag = "figcaption"
            self.capture = []
        elif tag == "table":
            self.in_table += 1
        elif tag == "tr" and self.in_table:
            self.table_row = []
        elif tag in {"td", "th"} and self.in_table:
            self.capture_cell = True
            self.table_cell = []

    def handle_data(self, data: str) -> None:
        if self.ignored_depth:
            return
        if self.capture_tag:
            self.capture.append(data)
        if self.capture_cell:
            self.table_cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._ignored(tag):
            self.ignored_depth = max(0, self.ignored_depth - 1)
            return
        if self.ignored_depth:
            return
        if self.capture_tag == tag:
            text = _clean(" ".join(self.capture))
            if text and tag.startswith("h"):
                self._flush_section()
                self.current_heading = text
            elif text:
                self.current_items.append((tag, text))
            self.capture_tag = ""
            self.capture = []
        if tag in {"td", "th"} and self.capture_cell:
            cell = _clean(" ".join(self.table_cell))
            if cell:
                self.table_row.append(cell)
            self.capture_cell = False
            self.table_cell = []
        if tag == "tr" and self.in_table and self.table_row:
            self.current_items.append(("table", " | ".join(self.table_row)))
            self.table_row = []
        if tag == "table" and self.in_table:
            self.in_table -= 1

    def close(self) -> None:
        super().close()
        self._flush_section()


def _html_sections(text: str) -> tuple[FullTextSection, ...]:
    parser = _PaperHTMLParser()
    parser.feed(text)
    parser.close()
    sections: list[FullTextSection] = []
    paragraph_counter = 1
    for heading, items in parser.sections:
        kind = _section_kind(heading)
        paragraphs: list[FullTextParagraph] = []
        for item_kind, value in items:
            for chunk in _chunks(value):
                paragraphs.append(FullTextParagraph(paragraph_counter, chunk, None))
                paragraph_counter += 1
        if paragraphs:
            sections.append(
                FullTextSection(
                    heading=_clean(heading),
                    normalized_kind=kind,
                    paragraphs=tuple(paragraphs),
                )
            )
    return tuple(sections)


def _extract_with_pypdf(body: bytes, max_pages: int) -> tuple[list[str], int, str]:
    try:
        import pypdf
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError("pdf_parser_missing") from exc
    reader = PdfReader(io.BytesIO(body))
    total_pages = len(reader.pages)
    pages: list[str] = []
    for page_number, page in enumerate(list(reader.pages)[:max_pages], start=1):
        try:
            pages.append(page.extract_text() or "")
        except Exception:
            pages.append("")
    return pages, total_pages, str(getattr(pypdf, "__version__", "unknown"))


class FullTextFetcher:
    def __init__(
        self,
        config: FullTextConfig,
        clock: Clock,
        *,
        pdf_extractor: Callable[[bytes, int], tuple[list[str], int, str]] | None = None,
    ):
        self.config = config
        self.clock = clock
        self.pdf_extractor = pdf_extractor or _extract_with_pypdf

    @staticmethod
    def _arxiv_id(item: ContentItem) -> str:
        value = str(item.metadata.get("arxiv_id") or "").strip()
        value = value.removeprefix("arXiv:")
        if value:
            return value
        match = re.search(r"/(?:abs|pdf)/([^/?#]+)", item.url)
        return match.group(1) if match else ""

    @staticmethod
    def _official_pdf_url(item: ContentItem, arxiv_id: str) -> str:
        candidate = item.pdf_url or f"https://arxiv.org/pdf/{arxiv_id}"
        candidate = candidate.replace("http://arxiv.org/", "https://arxiv.org/", 1)
        parsed = urllib.parse.urlsplit(candidate)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (host == "arxiv.org" or host.endswith(".arxiv.org")):
            return f"https://arxiv.org/pdf/{arxiv_id}"
        return candidate

    def _html(self, item: ContentItem, arxiv_id: str, http: HttpClient) -> FullTextDocument:
        url = f"https://arxiv.org/html/{arxiv_id}"
        try:
            response = http.request(
                url,
                headers={"Accept": "text/html,application/xhtml+xml"},
                timeout=self.config.timeout_seconds,
                max_response_bytes=self.config.max_html_bytes,
            )
            sections = _html_sections(response.text)
            plain = "\n\n".join(
                paragraph.text
                for section in sections
                if section.normalized_kind != "references"
                for paragraph in section.paragraphs
            )[: self.config.max_characters]
            useful_kinds = {
                section.normalized_kind
                for section in sections
                if section.normalized_kind not in {"references", "other"}
            }
            issues: list[str] = []
            if len(plain) < self.config.min_html_characters:
                issues.append("html_too_short")
            if len(useful_kinds) < 2:
                issues.append("html_sections_incomplete")
            if issues:
                return FullTextDocument(
                    item_id=item.item_id,
                    source_format="html",
                    status="incomplete",
                    source_url=url,
                    response_sha256=hashlib.sha256(response.body).hexdigest(),
                    fetched_at=to_utc_iso(self.clock.now_utc()),
                    parser_version="arxiv-html-v1",
                    sections=sections,
                    plain_text=plain,
                    issues=tuple(issues),
                )
            return FullTextDocument(
                item_id=item.item_id,
                source_format="html",
                status="ok",
                source_url=url,
                response_sha256=hashlib.sha256(response.body).hexdigest(),
                fetched_at=to_utc_iso(self.clock.now_utc()),
                parser_version="arxiv-html-v1",
                sections=sections,
                plain_text=plain,
            )
        except Exception as exc:
            issue = exc.error_code if isinstance(exc, HttpError) else "html_parse_error"
            return FullTextDocument(
                item_id=item.item_id,
                source_format="html",
                status="parse_error",
                source_url=url,
                response_sha256="",
                fetched_at=to_utc_iso(self.clock.now_utc()),
                parser_version="arxiv-html-v1",
                sections=(),
                plain_text="",
                issues=(issue,),
            )

    def _pdf(self, item: ContentItem, arxiv_id: str, http: HttpClient) -> FullTextDocument:
        url = self._official_pdf_url(item, arxiv_id)
        try:
            response = http.request(
                url,
                headers={"Accept": "application/pdf"},
                timeout=self.config.timeout_seconds,
                max_response_bytes=self.config.max_pdf_bytes,
            )
            pages, total_pages, parser_version = self.pdf_extractor(
                response.body,
                self.config.max_pages,
            )
        except Exception as exc:
            issue = exc.error_code if isinstance(exc, HttpError) else str(exc) or "pdf_parse_error"
            return FullTextDocument(
                item_id=item.item_id,
                source_format="pdf",
                status="parse_error",
                source_url=url,
                response_sha256=hashlib.sha256(response.body).hexdigest() if "response" in locals() else "",
                fetched_at=to_utc_iso(self.clock.now_utc()),
                parser_version="pypdf",
                sections=(),
                plain_text="",
                issues=(issue,),
            )

        issues: list[str] = []
        if total_pages > self.config.max_pages:
            issues.append("pdf_page_limit_exceeded")
        section_rows: list[tuple[str, list[tuple[str, str]]]] = []
        current_heading = "Page 1"
        current_items: list[tuple[str, str]] = []
        paragraph_counter = 1
        sections: list[FullTextSection] = []
        for page_number, page_text in enumerate(pages, start=1):
            cleaned_page = page_text.replace("\xff", "").replace("\x00", "")
            replacement_ratio = (
                cleaned_page.count("\ufffd") / max(1, len(cleaned_page))
            )
            alnum_ratio = sum(
                char.isalnum() or char.isspace() or char in ".,;:()[]{}%-+/"
                for char in cleaned_page
            ) / max(1, len(cleaned_page))
            if not cleaned_page.strip():
                issues.append(f"page_{page_number}_empty")
                continue
            if replacement_ratio > 0.01 or alnum_ratio < 0.65:
                issues.append(f"page_{page_number}_unreliable")
                continue
            current_heading = current_heading if current_heading.startswith("Page ") else current_heading
            current_items = []
            page_section_heading = f"Page {page_number}"
            page_kind = "other"
            page_paragraphs: list[FullTextParagraph] = []
            lines = [line.strip() for line in cleaned_page.splitlines()]
            buffer: list[str] = []

            def flush_buffer() -> None:
                nonlocal paragraph_counter
                if not buffer:
                    return
                value = _clean(" ".join(buffer))
                for chunk in _chunks(value):
                    page_paragraphs.append(
                        FullTextParagraph(paragraph_counter, chunk, page_number)
                    )
                    paragraph_counter += 1
                buffer.clear()

            for line in lines:
                if line and _looks_like_heading(line):
                    flush_buffer()
                    candidate_kind = _section_kind(line)
                    if page_paragraphs:
                        sections.append(
                            FullTextSection(
                                heading=page_section_heading,
                                normalized_kind=page_kind,
                                paragraphs=tuple(page_paragraphs),
                                page_start=page_number,
                                page_end=page_number,
                            )
                        )
                        page_paragraphs = []
                    page_section_heading = _clean(line)
                    page_kind = candidate_kind
                    continue
                buffer.append(line)
            flush_buffer()
            if page_paragraphs:
                sections.append(
                    FullTextSection(
                        heading=page_section_heading,
                        normalized_kind=page_kind,
                        paragraphs=tuple(page_paragraphs),
                        page_start=page_number,
                        page_end=page_number,
                    )
                )

        # Merge adjacent page subsections that still carry the same heading.
        merged: list[FullTextSection] = []
        for section in sections:
            if (
                merged
                and merged[-1].heading == section.heading
                and merged[-1].normalized_kind == section.normalized_kind
                and merged[-1].page_end is not None
                and section.page_start == merged[-1].page_end + 1
            ):
                previous = merged[-1]
                merged[-1] = FullTextSection(
                    heading=previous.heading,
                    normalized_kind=previous.normalized_kind,
                    paragraphs=previous.paragraphs + section.paragraphs,
                    page_start=previous.page_start,
                    page_end=section.page_end,
                )
            else:
                merged.append(section)
        sections = merged
        plain = "\n\n".join(
            paragraph.text
            for section in sections
            if section.normalized_kind != "references"
            for paragraph in section.paragraphs
        )[: self.config.max_characters]
        if len(plain) < self.config.min_html_characters:
            issues.append("pdf_text_too_short")
        status = "ok" if plain and not any(issue == "pdf_text_too_short" for issue in issues) else "incomplete"
        return FullTextDocument(
            item_id=item.item_id,
            source_format="pdf",
            status=status,
            source_url=url,
            response_sha256=hashlib.sha256(response.body).hexdigest(),
            fetched_at=to_utc_iso(self.clock.now_utc()),
            parser_version=f"pypdf-{parser_version}",
            sections=tuple(sections),
            plain_text=plain,
            page_count=total_pages,
            issues=tuple(issues),
        )

    def fetch(self, item: ContentItem, http: HttpClient) -> FullTextDocument:
        arxiv_id = self._arxiv_id(item)
        if not arxiv_id:
            return FullTextDocument(
                item_id=item.item_id,
                source_format="unavailable",
                status="unavailable",
                source_url=item.url,
                response_sha256="",
                fetched_at=to_utc_iso(self.clock.now_utc()),
                parser_version="",
                sections=(),
                plain_text="",
                issues=("missing_arxiv_id",),
            )
        issues: list[str] = []
        if self.config.enabled and self.config.html_first:
            html = self._html(item, arxiv_id, http)
            if html.status == "ok":
                return html
            issues.extend(f"html:{issue}" for issue in html.issues)
        if self.config.enabled and self.config.pdf_fallback:
            pdf = self._pdf(item, arxiv_id, http)
            if pdf.status == "ok":
                if issues:
                    pdf = FullTextDocument(
                        item_id=pdf.item_id,
                        source_format=pdf.source_format,
                        status=pdf.status,
                        source_url=pdf.source_url,
                        response_sha256=pdf.response_sha256,
                        fetched_at=pdf.fetched_at,
                        parser_version=pdf.parser_version,
                        sections=pdf.sections,
                        plain_text=pdf.plain_text,
                        page_count=pdf.page_count,
                        issues=tuple(issues + list(pdf.issues)),
                    )
                return pdf
            issues.extend(f"pdf:{issue}" for issue in pdf.issues)
        return FullTextDocument(
            item_id=item.item_id,
            source_format="unavailable",
            status="unavailable",
            source_url=item.pdf_url or item.url,
            response_sha256="",
            fetched_at=to_utc_iso(self.clock.now_utc()),
            parser_version="",
            sections=(),
            plain_text="",
            issues=tuple(issues),
        )
