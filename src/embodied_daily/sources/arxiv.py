from __future__ import annotations

import time
import hashlib
import urllib.parse
import xml.etree.ElementTree as ET

from ..clock import Clock
from ..config import SourceSpec
from ..http import HttpClient
from ..models import FetchResult, RawRecord
from .base import clean_text, error_result, success_result


ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"


class ArxivConnector:
    def fetch(self, spec: SourceSpec, http: HttpClient, clock: Clock) -> FetchResult:
        started = time.monotonic()
        params = {
            "search_query": spec.query or "cat:cs.RO",
            "start": "0",
            "max_results": str(spec.max_results),
            "sortBy": "submittedDate",
            "sortOrder": "descending",
        }
        url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode(params)
        try:
            response = http.request(url, headers={"Accept": "application/atom+xml"})
            root = ET.fromstring(response.text)
            records: list[RawRecord] = []
            entries = root.findall(f"{ATOM}entry")
            for entry in entries[: spec.max_results]:
                raw_id = (entry.findtext(f"{ATOM}id") or "").strip()
                arxiv_id = raw_id.rsplit("/abs/", 1)[-1] if "/abs/" in raw_id else raw_id
                title = clean_text(entry.findtext(f"{ATOM}title"), 1000)
                summary = clean_text(entry.findtext(f"{ATOM}summary"), 8000)
                authors = tuple(
                    clean_text(author.findtext(f"{ATOM}name"), 200)
                    for author in entry.findall(f"{ATOM}author")
                    if clean_text(author.findtext(f"{ATOM}name"), 200)
                )
                categories = tuple(
                    category.attrib.get("term", "")
                    for category in entry.findall(f"{ATOM}category")
                    if category.attrib.get("term")
                )
                links = {link.attrib.get("rel", ""): link.attrib.get("href", "") for link in entry.findall(f"{ATOM}link")}
                pdf_url = ""
                for link in entry.findall(f"{ATOM}link"):
                    if link.attrib.get("title") == "pdf" or "pdf" in link.attrib.get("type", ""):
                        pdf_url = link.attrib.get("href", "")
                        break
                primary = entry.find(f"{ARXIV}primary_category")
                records.append(
                    RawRecord(
                        source_id=spec.id,
                        source_type="arxiv",
                        source_name=spec.name,
                        content_type="paper",
                        original_id=arxiv_id,
                        title=title,
                        description=summary,
                        raw_excerpt=summary,
                        url=raw_id,
                        pdf_url=pdf_url or links.get("alternate", ""),
                        published_at=(entry.findtext(f"{ATOM}published") or "").strip(),
                        updated_at=(entry.findtext(f"{ATOM}updated") or "").strip(),
                        authors=authors,
                        tags=categories,
                        metadata={
                            "arxiv_id": arxiv_id,
                            "categories": list(categories),
                            "primary_category": primary.attrib.get("term", "") if primary is not None else "",
                            "doi": (entry.findtext(f"{ARXIV}doi") or "").strip(),
                            "comment": clean_text(entry.findtext(f"{ARXIV}comment"), 1000),
                            "journal_ref": clean_text(entry.findtext(f"{ARXIV}journal_ref"), 1000),
                        },
                    )
                )
            return success_result(
                spec,
                records,
                started,
                (url,),
                response.attempts,
                clock,
                hashlib.sha256(response.body).hexdigest(),
            )
        except Exception as exc:
            return error_result(spec, exc, started, (url,))
