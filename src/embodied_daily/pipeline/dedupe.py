from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from ..config import AppConfig
from ..models import ContentItem, Evidence


@dataclass(frozen=True)
class MergeDecision:
    kept_item_id: str
    merged_item_ids: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class DedupeResult:
    items: list[ContentItem]
    merges: list[MergeDecision]


def _title_tokens(title: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]{2,}", title.lower()) if len(token) >= 2}


def title_similarity(left: str, right: str) -> float:
    a = re.sub(r"\s+", " ", left.lower()).strip()
    b = re.sub(r"\s+", " ", right.lower()).strip()
    if not a or not b:
        return 0.0
    sequence = SequenceMatcher(None, a, b).ratio()
    tokens_a, tokens_b = _title_tokens(a), _title_tokens(b)
    jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b) if tokens_a | tokens_b else 0.0
    return max(sequence, jaccard)


def _identifiers(item: ContentItem) -> set[str]:
    values = set(str(value) for value in item.metadata.get("identifiers", []))
    values.add("url:" + str(item.metadata.get("normalized_url", "")))
    return values


def _completeness(item: ContentItem) -> int:
    return sum(
        [
            bool(item.description),
            bool(item.published_at),
            bool(item.updated_at),
            bool(item.authors),
            bool(item.pdf_url),
            bool(item.tags),
        ]
    )


def _primary_sort(item: ContentItem) -> tuple:
    return (
        float(item.metadata.get("source_reliability", 0.7)),
        _completeness(item),
        len(item.description),
        item.published_at,
    )


def _merge_pair(primary: ContentItem, duplicate: ContentItem) -> ContentItem:
    metadata = dict(primary.metadata)
    identifiers = list(
        dict.fromkeys(
            list(primary.metadata.get("identifiers", []))
            + list(duplicate.metadata.get("identifiers", []))
        )
    )
    metadata["identifiers"] = identifiers
    if float(duplicate.metadata.get("source_reliability", 0.0)) > float(
        primary.metadata.get("source_reliability", 0.0)
    ):
        metadata["source_reliability"] = duplicate.metadata["source_reliability"]
    evidence = list(primary.evidence)
    seen_quotes = {(entry.url, entry.quote) for entry in evidence}
    for entry in duplicate.evidence:
        if (entry.url, entry.quote) not in seen_quotes:
            evidence.append(
                Evidence(
                    evidence_id=f"{primary.item_id}-e{len(evidence) + 1}",
                    item_id=primary.item_id,
                    kind=entry.kind,
                    locator=f"{duplicate.source_id}:{entry.locator}",
                    quote=entry.quote,
                    url=entry.url,
                )
            )
            seen_quotes.add((entry.url, entry.quote))
    primary.evidence = evidence
    primary.original_sources.extend(duplicate.original_sources)
    primary.authors = list(dict.fromkeys(primary.authors + duplicate.authors))
    primary.tags = list(dict.fromkeys(primary.tags + duplicate.tags))
    primary.metadata = metadata
    if not primary.pdf_url and duplicate.pdf_url:
        primary.pdf_url = duplicate.pdf_url
    if not primary.published_at and duplicate.published_at:
        primary.published_at = duplicate.published_at
    if duplicate.updated_at and (not primary.updated_at or duplicate.updated_at > primary.updated_at):
        primary.updated_at = duplicate.updated_at
    return primary


class Deduplicator:
    def deduplicate(self, items: list[ContentItem], config: AppConfig) -> DedupeResult:
        ordered = sorted(items, key=_primary_sort, reverse=True)
        groups: list[ContentItem] = []
        merges: list[MergeDecision] = []

        for item in ordered:
            match: ContentItem | None = None
            reason = ""
            item_ids = _identifiers(item)
            for existing in groups:
                overlap = item_ids & _identifiers(existing)
                if overlap:
                    match = existing
                    reason = "stable_identifier"
                    break
                if existing.content_type == item.content_type:
                    similarity = title_similarity(existing.title, item.title)
                    if similarity >= config.scoring.near_duplicate_ratio:
                        match = existing
                        reason = f"title_similarity:{similarity:.2f}"
                        break
            if match is None:
                groups.append(item)
            else:
                merged_ids = (match.item_id, item.item_id)
                _merge_pair(match, item)
                merges.append(MergeDecision(match.item_id, tuple(dict.fromkeys(merged_ids)), reason))
        groups.sort(key=lambda value: value.item_id)
        self._attach_relations(groups)
        return DedupeResult(groups, merges)

    @staticmethod
    def _attach_relations(groups: list[ContentItem]) -> None:
        arxiv_to_paper: dict[str, ContentItem] = {}
        for item in groups:
            if item.content_type != "paper":
                continue
            arxiv_id = str(item.metadata.get("arxiv_id") or "").removeprefix("arXiv:").lower()
            arxiv_id = re.sub(r"v\d+$", "", arxiv_id).rsplit("/", 1)[-1]
            if arxiv_id:
                arxiv_to_paper[arxiv_id] = item

        links: list[tuple[ContentItem, ContentItem, str]] = []
        for item in groups:
            if item.content_type == "project":
                searchable = " ".join(
                    [
                        item.title,
                        item.description,
                        str(item.metadata.get("readme_excerpt") or ""),
                    ]
                )
                mentioned = {
                    re.sub(r"v\d+$", "", value.lower())
                    for value in re.findall(
                        r"(?:arxiv(?:\.org)?/(?:abs|pdf)/|arxiv[:\s]+)(\d{4}\.\d{4,5})(?:v\d+)?",
                        searchable,
                        re.IGNORECASE,
                    )
                }
                for arxiv_id in mentioned:
                    paper = arxiv_to_paper.get(arxiv_id)
                    if paper is not None:
                        links.append((paper, item, f"代码仓库提及 arXiv:{arxiv_id}"))
            for other in groups:
                if other.item_id == item.item_id or other.content_type == item.content_type:
                    continue
                if title_similarity(item.title, other.title) >= 0.88:
                    links.append((item, other, "标题高度相似"))

        relation_map: dict[str, list[dict[str, str]]] = {}
        for left, right, reason in links:
            for source, target in ((left, right), (right, left)):
                relation_map.setdefault(source.item_id, []).append(
                    {
                        "item_id": target.item_id,
                        "title": target.title,
                        "url": target.url,
                        "content_type": target.content_type,
                        "source_name": target.source_name,
                        "reason": reason,
                    }
                )
        for item in groups:
            relations = relation_map.get(item.item_id, [])
            if relations:
                item.metadata["related_sources"] = list(
                    {
                        value["item_id"]: value
                        for value in relations
                    }.values()
                )
