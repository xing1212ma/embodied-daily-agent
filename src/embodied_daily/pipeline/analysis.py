from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..llm import ModelClient, numbers_supported, quote_supported
from ..models import (
    AnalysisResult,
    Claim,
    ContentItem,
    CuratorDecision,
    Decision,
    Evidence,
    FullTextDocument,
    ModelResult,
)
from .presentation import (
    concepts,
    concepts_from_text,
    plain_summary,
    translated_fact_records,
)


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def _sentence_evidence(item: ContentItem) -> list[Evidence]:
    return [entry for entry in item.evidence if entry.kind != "title" and entry.quote.strip()]


def _choose_quote(item: ContentItem) -> Evidence | None:
    evidence = _sentence_evidence(item)
    if not evidence:
        return None
    keywords = {"propose", "present", "model", "framework", "method", "policy", "robot", "manipulation"}
    return max(
        evidence,
        key=lambda entry: sum(1 for keyword in keywords if keyword in entry.quote.lower()),
    )


def _missing_fields(item: ContentItem) -> list[str]:
    missing = []
    if not item.authors:
        missing.append("作者或维护者")
    if not item.published_at:
        missing.append("首次发布时间")
    if not (
        item.metadata.get("doi")
        or item.metadata.get("full_name")
        or item.metadata.get("arxiv_id")
        or item.metadata.get("guid")
    ):
        missing.append("稳定来源标识")
    return missing


def _metadata_evidence(item: ContentItem) -> list[Evidence]:
    metadata = item.metadata
    created: list[Evidence] = []
    if item.content_type == "project":
        pairs = [
            ("stargazers_count", "Star 数", metadata.get("stargazers_count")),
            ("forks_count", "Fork 数", metadata.get("forks_count")),
            ("language", "主要语言", metadata.get("language")),
            ("license", "许可证", metadata.get("license")),
        ]
        for key, label, value in pairs:
            if value not in {None, "", 0}:
                created.append(
                    Evidence(
                        evidence_id=f"{item.item_id}-meta-{key}",
                        item_id=item.item_id,
                        kind="metadata",
                        locator=f"metadata.{key}",
                        quote=f"{label}：{value}",
                        url=item.url,
                    )
                )
    existing = {entry.evidence_id for entry in item.evidence}
    for entry in created:
        if entry.evidence_id not in existing:
            item.evidence.append(entry)
    return created


def _fulltext_evidence_id(
    document: FullTextDocument,
    section_index: int,
    section,
    paragraph,
) -> str:
    if document.source_format == "pdf":
        return f"{document.item_id}-ft-page{paragraph.page or 0}-p{paragraph.index}"
    return f"{document.item_id}-ft-s{section_index}-p{paragraph.index}"


def _compact_json_length(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))


def sample_head_mid_tail(text: str, limit: int) -> str:
    """将长文本压缩为开头、中间、结尾三段，总长度不超过 limit。"""
    cleaned = text.strip()
    if not cleaned or limit <= 0:
        return ""
    if len(cleaned) <= limit:
        return cleaned
    part = max(1, limit // 3)
    head = cleaned[:part]
    tail = cleaned[-part:]
    middle_center = len(cleaned) // 2
    middle_start = max(0, middle_center - part // 2)
    middle_end = min(len(cleaned), middle_start + part)
    middle = cleaned[middle_start:middle_end]
    return (
        head
        + "\n…（中间内容已抽样）…\n"
        + middle
        + "\n…（尾部内容已抽样）…\n"
        + tail
    )


def _shrink_payload_to_budget(
    payload: dict[str, Any],
    budget: int,
) -> dict[str, Any]:
    """如果 payload 超出预算，依次压缩 description、evidence.quote、metadata 中的长文本。"""
    if _compact_json_length(payload) <= budget:
        return payload

    compacted = dict(payload)

    description = compacted.get("description")
    if isinstance(description, str) and description:
        compacted["description"] = sample_head_mid_tail(description, max(300, budget // 8))

    evidence = compacted.get("evidence")
    if isinstance(evidence, list):
        remaining = max(500, budget // 2)
        per_entry = max(200, remaining // max(1, len(evidence)))
        new_evidence = []
        for entry in evidence:
            if not isinstance(entry, dict):
                continue
            copied = dict(entry)
            quote = copied.get("quote")
            if isinstance(quote, str) and len(quote) > per_entry:
                copied["quote"] = sample_head_mid_tail(quote, per_entry)
            new_evidence.append(copied)
        compacted["evidence"] = new_evidence

    metadata = compacted.get("metadata")
    if isinstance(metadata, dict):
        new_metadata = {}
        for key, value in metadata.items():
            if isinstance(value, str) and len(value) > 400:
                new_metadata[key] = sample_head_mid_tail(value, 400)
            else:
                new_metadata[key] = value
        compacted["metadata"] = new_metadata

    while _compact_json_length(compacted) > budget:
        evidence = compacted.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            break
        reduced = False
        for entry in evidence:
            if not isinstance(entry, dict):
                continue
            quote = entry.get("quote")
            if isinstance(quote, str) and len(quote) > 80:
                entry["quote"] = sample_head_mid_tail(quote, max(60, len(quote) // 2))
                reduced = True
        if not reduced:
            break

    return compacted


def _fulltext_window_quotes(text: str, budget: int) -> list[tuple[str, int, int, str]]:
    """Return non-overlapping opening, middle, and ending excerpts."""
    text = text.strip()
    if not text or budget <= 0:
        return []

    if len(text) <= budget:
        cuts = (0, len(text) // 3, (2 * len(text)) // 3, len(text))
        labels = ("opening", "middle", "ending")
        windows: list[tuple[str, int, int, str]] = []
        for index, label in enumerate(labels):
            start, end = cuts[index], cuts[index + 1]
            if end > start:
                windows.append((label, start, end, text[start:end]))
        return windows

    sizes = [budget // 3] * 3
    for index in range(budget % 3):
        sizes[index] += 1
    middle_start = (len(text) - sizes[1]) // 2
    windows = [
        ("opening", 0, sizes[0]),
        ("middle", middle_start, middle_start + sizes[1]),
        ("ending", len(text) - sizes[2], len(text)),
    ]
    return [
        (label, start, end, text[start:end])
        for label, start, end in windows
        if sizes[("opening", "middle", "ending").index(label)] > 0
    ]


def _fulltext_window_evidence(
    document: FullTextDocument,
    *,
    max_input_chars: int,
    base_payload: dict[str, Any],
    base_evidence: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Fit opening, middle, and ending excerpts into the configured payload budget."""
    text = document.plain_text.strip()
    if not text:
        text = "\n\n".join(
            paragraph.text
            for section in document.sections
            for paragraph in section.paragraphs
            if paragraph.text.strip()
        )
    if not text:
        return []

    budget_limit = max(1000, max_input_chars - 2000)

    def entries_for(budget: int) -> tuple[list[dict[str, Any]], int]:
        entries: list[dict[str, Any]] = []
        for label, start, end, quote in _fulltext_window_quotes(text, budget):
            entries.append(
                {
                    "id": f"{document.item_id}-ft-window-{label}",
                    "kind": f"fulltext_{document.source_format}",
                    "locator": f"fulltext {label} / chars {start}-{end}",
                    "quote": quote,
                }
            )
        payload = dict(base_payload)
        payload["evidence"] = [*base_evidence, *entries]
        return entries, _compact_json_length(payload)

    low, high = 0, min(len(text), budget_limit)
    best: list[dict[str, Any]] = []
    while low <= high:
        middle = (low + high) // 2
        entries, size = entries_for(middle)
        if size <= budget_limit:
            best = entries
            low = middle + 1
        else:
            high = middle - 1
    return best


def _fulltext_claim(
    item: ContentItem,
    document: FullTextDocument,
    section_index: int,
    section,
    paragraph,
    *,
    aspect: str,
    text: str,
    index: int,
) -> Claim:
    locator = (
        f"page {paragraph.page or section.page_start or 0} / paragraph {paragraph.index}"
        if document.source_format == "pdf"
        else f"{section.heading} / paragraph {paragraph.index}"
    )
    return Claim(
        claim_id=f"{item.item_id}-fulltext-{aspect}-{index}",
        text_zh=text,
        evidence_ids=(
            _fulltext_evidence_id(document, section_index, section, paragraph),
        ),
        confidence_basis=f"aspect:{aspect}",
        quote=paragraph.text[:4000],
    )


def _metric_label(text: str) -> str:
    lowered = text.lower()
    if "success rate" in lowered or "success" in lowered or re.search(r"\bsr\b", lowered):
        return "任务成功率"
    if "accuracy" in lowered or re.search(r"\bacc\b", lowered):
        return "准确率"
    if "f1" in lowered:
        return "F1 指标"
    return "成绩"


def _numeric_result_text(text: str, heading: str = "") -> str | None:
    gain = re.search(
        r"(?:improve|increase|raise|boost)\w*.{0,120}?from\s+"
        r"(\d+(?:\.\d+)?)%\s+to\s+(\d+(?:\.\d+)?)%",
        text,
        re.IGNORECASE,
    )
    if gain:
        return (
            f"论文全文报告：{_metric_label(text)}从 {gain.group(1)}% "
            f"提升到 {gain.group(2)}%。"
        )
    achieved = re.search(
        r"(?:achiev|obtain|reach)\w*.{0,80}?(\d+(?:\.\d+)?)%.{0,80}?"
        r"(?:on|in)\s+([A-Za-z0-9 .+-]{2,60})",
        text,
        re.IGNORECASE,
    )
    if achieved:
        target = achieved.group(2).strip(" ,.;")
        target = target.replace("official ", "官方 ")
        target = re.sub(
            r"(\d+(?:\.\d+)?K?)\s*hours?\s+of\s+data",
            r"\1 小时数据",
            target,
            flags=re.IGNORECASE,
        )
        placement = (
            f"在使用 {target} 的设置下"
            if "数据" in target or "training" in target.lower()
            else f"在{target}上"
        )
        return (
            f"论文全文报告：{placement}取得 "
            f"{achieved.group(1)}% 的{_metric_label(text)}。"
        )
    percentages = re.findall(r"\b\d+(?:\.\d+)?%", text)
    if percentages:
        location = f"在“{heading}”相关结果中，" if heading else ""
        return (
            "论文全文"
            + location
            + "报告了数值："
            + "、".join(percentages[:6])
            + "。对应 Baselines 与设置需结合证据段落核对。"
        )
    return None


def _heading_topics(
    document: FullTextDocument,
    normalized_kind: str,
) -> list[str]:
    topic_rules = (
        (r"architecture|model", "模型架构"),
        (r"training|objective|loss", "训练目标"),
        (r"flow|denoising|diffusion", "生成式动作建模"),
        (r"multi-horizon|rolling", "多时间跨度与滚动执行"),
        (r"inference|deploy|real-time", "实时推理与部署"),
        (r"condition|memory", "条件信息与记忆"),
        (r"pipeline|data|representation|supervision", "数据与表示流程"),
        (r"manipulation|policy|action", "策略与动作生成"),
    )
    topics: list[str] = []
    for section in document.sections:
        if section.normalized_kind != normalized_kind:
            continue
        heading = section.heading.lower()
        for pattern, label in topic_rules:
            if re.search(pattern, heading) and label not in topics:
                topics.append(label)
    return topics


def _fulltext_claims(
    item: ContentItem,
    document: FullTextDocument,
) -> tuple[list[Claim], list[str]]:
    if document.status != "ok" or not document.sections:
        return [], []
    claims: list[Claim] = []
    counter = 1
    sections_by_kind: dict[str, list[tuple[int, object]]] = {}
    for section_index, section in enumerate(document.sections, start=1):
        sections_by_kind.setdefault(section.normalized_kind, []).append(
            (section_index, section)
        )

    def first_paragraph(kinds: tuple[str, ...], predicate=None):
        for kind in kinds:
            for section_index, section in sections_by_kind.get(kind, []):
                for paragraph in section.paragraphs:
                    if predicate is None or predicate(paragraph.text):
                        return section_index, section, paragraph
        return None

    background = first_paragraph(
        ("background",),
        lambda text: bool(
            re.search(
                r"however|challenge|existing|remain|limit|difficult|require|gap",
                text,
                re.IGNORECASE,
            )
        ),
    ) or first_paragraph(("background",))
    if background:
        section_index, section, paragraph = background
        labels = concepts_from_text(paragraph.text)
        text = (
            "研究背景章节指出现有工作在"
            + "、".join(labels[:4])
            + "相关方面仍存在不足或挑战。"
            if labels
            else "论文设置了研究背景/引言章节，用来说明研究动机和现有工作的不足。"
        )
        claims.append(
            _fulltext_claim(
                item,
                document,
                section_index,
                section,
                paragraph,
                aspect="problem",
                text=text,
                index=counter,
            )
        )
        counter += 1

    method = first_paragraph(
        ("method",),
        lambda text: bool(
            re.search(r"we propose|we present|framework|architecture|algorithm", text, re.I)
        ),
    ) or first_paragraph(("method",))
    if method:
        section_index, section, paragraph = method
        labels = concepts_from_text(paragraph.text)
        method_topics = _heading_topics(document, "method")
        if labels:
            text = (
                "方法章节明确讨论了"
                + "、".join(labels[:5])
                + "；具体机制以该段原文证据为准。"
            )
        elif method_topics:
            text = (
                "方法章节主要覆盖"
                + "、".join(method_topics[:6])
                + "等部分；具体实现细节绑定至原文证据。"
            )
        else:
            text = "论文设有独立的方法/方案章节，对模型或流程设计进行说明。"
        claims.append(
            _fulltext_claim(
                item,
                document,
                section_index,
                section,
                paragraph,
                aspect="method",
                text=text,
                index=counter,
            )
        )
        counter += 1

    result_candidates = []
    for kind in ("results", "experiment"):
        for section_index, section in sections_by_kind.get(kind, []):
            for paragraph in section.paragraphs:
                chinese = _numeric_result_text(paragraph.text, section.heading)
                if chinese:
                    result_candidates.append(
                        (section_index, section, paragraph, chinese)
                    )
                    break
    for section_index, section, paragraph, chinese in result_candidates[:2]:
        claims.append(
            _fulltext_claim(
                item,
                document,
                section_index,
                section,
                paragraph,
                aspect="results",
                text=chinese,
                index=counter,
            )
        )
        counter += 1

    limitation = first_paragraph(("limitations",))
    if limitation:
        section_index, section, paragraph = limitation
        labels = concepts_from_text(paragraph.text)
        text = (
            "局限性/讨论章节重点涉及"
            + "、".join(labels[:4])
            + "等边界，具体限制以该段原文为准。"
            if labels
            else "论文设置了局限性或讨论章节，说明适用范围与尚未解决的问题。"
        )
        claims.append(
            _fulltext_claim(
                item,
                document,
                section_index,
                section,
                paragraph,
                aspect="limitation",
                text=text,
                index=counter,
            )
        )

    missing: list[str] = []
    if not background:
        missing.append("研究背景章节（全文解析未能稳定识别）")
    if not method:
        missing.append("方法章节（全文解析未能稳定识别）")
    if not result_candidates:
        missing.append("可量化的实验结果（已读取全文，但抽取文本未识别到可核对指标）")
    if not limitation:
        missing.append("局限性或讨论章节（全文解析未能稳定识别）")
    return claims, missing


def _fallback_claims(item: ContentItem) -> tuple[list[Claim], list[Evidence]]:
    selected = _choose_quote(item)
    if selected is None:
        return [], []
    claims = [
        Claim(
            claim_id=f"{item.item_id}-claim-1",
            text_zh=plain_summary(item),
            evidence_ids=(selected.evidence_id,),
            confidence_basis="plain_language_summary",
            quote=selected.quote,
        )
    ]
    labels = concepts(item)
    if labels:
        claims.append(
            Claim(
                claim_id=f"{item.item_id}-glossary",
                text_zh="文中出现的专业概念：" + "、".join(labels[:5]) + "。",
                evidence_ids=(selected.evidence_id,),
                confidence_basis="term_glossary",
                quote=selected.quote,
            )
        )
    aspect_claims: list[Claim] = []
    seen: set[tuple] = set()
    for evidence in item.evidence:
        if evidence.kind not in {"description", "readme"}:
            continue
        for aspect, label in translated_fact_records(evidence.quote):
            if item.content_type == "news" and aspect in {"method", "innovation"}:
                aspect = "official_claim"
            key = (aspect, evidence.evidence_id)
            if key in seen:
                continue
            seen.add(key)
            aspect_claims.append(
                Claim(
                    claim_id=f"{item.item_id}-{aspect}-{evidence.evidence_id}",
                    text_zh=label + "。",
                    evidence_ids=(evidence.evidence_id,),
                    confidence_basis=f"aspect:{aspect}",
                    quote=evidence.quote,
                )
            )
    if item.content_type == "paper" and not any(
        claim.confidence_basis in {"aspect:method", "aspect:innovation"}
        for claim in aspect_claims
    ):
        action_patterns = (
            (r"\bwe propose\b|this paper proposes", "作者在摘要中明确提出了一种新方法。"),
            (r"\bwe present\b|this paper presents", "作者在摘要中明确介绍了所提出的方法、框架或资源。"),
            (r"\bwe study\b", "作者在摘要中将该工作界定为一项研究分析。"),
            (r"\bwe formulate\b", "作者在摘要中定义了一个新的问题设定或研究形式。"),
        )
        for evidence in item.evidence:
            if evidence.kind != "description":
                continue
            for pattern, text in action_patterns:
                if re.search(pattern, evidence.quote, re.IGNORECASE):
                    aspect_claims.append(
                        Claim(
                            claim_id=f"{item.item_id}-generic-method-{len(aspect_claims)}",
                            text_zh=text,
                            evidence_ids=(evidence.evidence_id,),
                            confidence_basis="aspect:method",
                            quote=evidence.quote,
                        )
                    )
                    break
            if any(
                claim.confidence_basis == "aspect:method"
                for claim in aspect_claims
            ):
                break
    if item.content_type == "project":
        readme_patterns = (
            (r"pip install|python -m pip", "run", "README 给出了 Python 包安装命令"),
            (r"requirements\.txt|pyproject\.toml|environment\.ya?ml|conda", "environment", "README 提供了依赖环境相关文件或工具线索"),
            (r"dockerfile|docker compose|docker run", "environment", "README 提供了容器化运行线索"),
            (r"checkpoint|pretrained|pre-trained|model zoo|weights", "models", "README 提及预训练模型、权重或模型资源"),
            (r"dataset|benchmark", "models", "README 提及数据集或评测资源"),
            (r"example|demo|python scripts/|python examples/", "demo", "README 提及示例、演示或可直接参考的运行入口"),
            (r"cuda|gpu|nvidia|rtx|robot hardware|real robot", "environment", "README 提及 GPU、CUDA 或真实机器人硬件要求"),
            (r"limitation|known issue|not supported|cannot", "reproducibility", "README 明确提到限制、已知问题或不支持项"),
        )
        for evidence in item.evidence:
            if evidence.kind != "readme":
                continue
            quote = evidence.quote
            plain_quote = re.sub(r"\*\*|&nbsp;", " ", quote)
            built_on = re.search(
                r"\bbuilt on\s+(?:the\s+)?([A-Za-z0-9π_.-]+(?:\s+v?\d+(?:\.\d+)+)?)",
                plain_quote,
                re.IGNORECASE,
            )
            if built_on:
                aspect_claims.append(
                    Claim(
                        claim_id=f"{item.item_id}-architecture-base-{len(aspect_claims)}",
                        text_zh=f"项目 README 说明该实现基于 {built_on.group(1)}。",
                        evidence_ids=(evidence.evidence_id,),
                        confidence_basis="aspect:architecture",
                        quote=quote,
                    )
                )
            result_pair = re.search(
                r"achieves\s+(\d+(?:\.\d+)?)%\s+success on\s+(.+?)\s+and\s+"
                r"(\d+(?:\.\d+)?)%\s+on\s+([A-Za-z0-9 .+-]+?)(?:,|\.)",
                plain_quote,
                re.IGNORECASE,
            )
            if result_pair:
                aspect_claims.append(
                    Claim(
                        claim_id=f"{item.item_id}-results-benchmark-{len(aspect_claims)}",
                        text_zh=(
                            f"项目 README 声称，在 {result_pair.group(2).strip()} 上取得 "
                            f"{result_pair.group(1)}% 成功率，在 {result_pair.group(4).strip()} 上取得 "
                            f"{result_pair.group(3)}% 成功率。这些是项目方公开结果，尚无本流程独立复现。"
                        ),
                        evidence_ids=(evidence.evidence_id,),
                        confidence_basis="aspect:results",
                        quote=quote,
                    )
                )
            result_gain = re.search(
                r"improves the average success rate of\s+([A-Za-z0-9π_.-]+)\s+from\s+"
                r"(\d+(?:\.\d+)?)%\s+to\s+(\d+(?:\.\d+)?)%",
                plain_quote,
                re.IGNORECASE,
            )
            if result_gain:
                aspect_claims.append(
                    Claim(
                        claim_id=f"{item.item_id}-results-real-{len(aspect_claims)}",
                        text_zh=(
                            f"项目 README 声称，在真实机器人操作任务中，{result_gain.group(1)} 的平均成功率"
                            f"从 {result_gain.group(2)}% 提升到 {result_gain.group(3)}%。"
                            "该结果由项目方报告，尚未经过本流程复现。"
                        ),
                        evidence_ids=(evidence.evidence_id,),
                        confidence_basis="aspect:results",
                        quote=quote,
                    )
                )
            if re.search(
                r"unifies latent planning, future prediction, and action generation",
                plain_quote,
                re.IGNORECASE,
            ):
                aspect_claims.append(
                    Claim(
                        claim_id=f"{item.item_id}-architecture-{len(aspect_claims)}",
                        text_zh="README 将潜在规划、未来预测和动作生成统一到同一执行框架。",
                        evidence_ids=(evidence.evidence_id,),
                        confidence_basis="aspect:architecture",
                        quote=quote,
                    )
                )
            for arxiv_id in dict.fromkeys(
                re.findall(
                    r"(?:arxiv(?:\.org)?/(?:abs|pdf)/|arxiv[:\s]+)(\d{4}\.\d{4,5})(?:v\d+)?",
                    quote,
                    re.IGNORECASE,
                )
            ):
                aspect_claims.append(
                    Claim(
                        claim_id=f"{item.item_id}-arxiv-mention-{len(aspect_claims)}",
                        text_zh=(
                            f"README 提及论文 arXiv:{arxiv_id}。本流程只确认 README 中存在该引用，"
                            "未把这篇论文计作本次已独立核验的来源。"
                        ),
                        evidence_ids=(evidence.evidence_id,),
                        confidence_basis="aspect:function",
                        quote=quote,
                    )
                )
            for pattern, aspect, label in readme_patterns:
                key = (aspect, evidence.evidence_id, pattern)
                if re.search(pattern, quote, re.IGNORECASE) and key not in seen:
                    seen.add(key)
                    aspect_claims.append(
                        Claim(
                            claim_id=f"{item.item_id}-{aspect}-{evidence.evidence_id}-{len(aspect_claims)}",
                            text_zh=label + "。",
                            evidence_ids=(evidence.evidence_id,),
                            confidence_basis=f"aspect:{aspect}",
                            quote=quote,
                        )
                    )
    unique_aspect_claims: list[Claim] = []
    seen_aspect_text: set[tuple[str, str]] = set()
    for claim in aspect_claims:
        key = (claim.confidence_basis, claim.text_zh)
        if key not in seen_aspect_text:
            seen_aspect_text.add(key)
            unique_aspect_claims.append(claim)
    claims.extend(unique_aspect_claims)
    metadata_evidence = _metadata_evidence(item)
    if metadata_evidence and item.content_type == "project":
        values = "；".join(f"{entry.quote}" for entry in metadata_evidence)
        claims.append(
            Claim(
                claim_id=f"{item.item_id}-claim-2",
                text_zh=f"采集时的公开元数据显示：{values}。这些指标只说明仓库当时状态，不等同于技术质量结论。",
                evidence_ids=tuple(entry.evidence_id for entry in metadata_evidence),
                confidence_basis="collected_metadata",
                quote=" | ".join(entry.quote for entry in metadata_evidence),
            )
        )
    return claims, [selected, *metadata_evidence]


class Analyst:
    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root)
        self.diagnostics: list[dict[str, Any]] = []

    def _prompt_name(self, content_type: str) -> str:
        return {
            "paper": "analyze_paper.md",
            "project": "analyze_project.md",
            "news": "analyze_news.md",
        }.get(content_type, "analyze_news.md")

    def _model_analysis(
        self,
        item: ContentItem,
        model: ModelClient,
        fulltext: FullTextDocument | None = None,
        max_input_chars: int = 12_000,
    ) -> tuple[list[Claim], list[str], ModelResult]:
        prompt = ModelClient.load_prompt(self._prompt_name(item.content_type), self.project_root)
        model_evidence: list[dict[str, Any]] = [
            {
                "id": entry.evidence_id,
                "kind": entry.kind,
                "locator": entry.locator,
                "quote": entry.quote,
            }
            for entry in item.evidence
            if entry.kind not in {"fulltext_html", "fulltext_pdf"}
        ]
        payload = {
            "item_id": item.item_id,
            "content_type": item.content_type,
            "source_name": item.source_name,
            "title": item.title,
            "description": item.description,
            "url": item.url,
            "metadata": item.metadata,
            "evidence_level": (
                "fulltext"
                if fulltext is not None and fulltext.status == "ok"
                else "abstract"
            ),
            "evidence": model_evidence,
        }
        if fulltext is not None and fulltext.status == "ok":
            model_evidence = [
                *model_evidence,
                *_fulltext_window_evidence(
                    fulltext,
                    max_input_chars=max_input_chars,
                    base_payload=payload,
                    base_evidence=model_evidence,
                ),
            ]
            payload["evidence"] = model_evidence
        payload = _shrink_payload_to_budget(payload, max_input_chars)
        result = model.complete_json(
            purpose=f"analyze_{item.content_type}",
            system_prompt=prompt,
            payload=payload,
            required_fields=("claims", "limitations"),
            max_output_tokens=3500 if item.content_type == "paper" else None,
        )
        if result.status != "ok":
            return [], [], result
        candidates = result.data.get("claims")
        if not isinstance(candidates, list):
            return [], [], ModelResult(
                status="invalid_output",
                error_code="claims_not_list",
                model=result.model,
                elapsed_ms=result.elapsed_ms,
            )
        evidence_quotes = {entry.evidence_id: entry.quote for entry in item.evidence}
        evidence_quotes.update({entry["id"]: entry["quote"] for entry in payload.get("evidence", [])})
        allowed_aspects = {
            "paper": {"problem", "method", "innovation", "experiment", "limitation"},
            "project": {
                "function",
                "architecture",
                "environment",
                "run",
                "models",
                "demo",
                "maintenance",
                "reproducibility",
                "results",
            },
            "news": {"subject", "official_claim", "product", "metrics", "verification"},
        }.get(item.content_type, set())
        accepted: list[Claim] = []
        for index, candidate in enumerate(candidates):
            if not isinstance(candidate, dict):
                continue
            text = candidate.get("text_zh")
            ids = candidate.get("evidence_ids")
            quote = candidate.get("quote", "")
            if not isinstance(text, str) or not text.strip():
                continue
            if not isinstance(ids, list) or not ids or not all(isinstance(value, str) for value in ids):
                continue
            if any(value not in evidence_quotes for value in ids):
                continue
            if not isinstance(quote, str):
                quote = ""
            linked_quotes = [evidence_quotes[value] for value in ids]
            if not quote_supported(quote, linked_quotes):
                continue
            if not numbers_supported(text, " ".join(linked_quotes)):
                continue
            aspect = candidate.get("aspect", "")
            basis = (
                f"aspect:{aspect}"
                if isinstance(aspect, str) and aspect in allowed_aspects
                else "model_rewrite_verified_quote"
            )
            accepted.append(
                Claim(
                    claim_id=f"{item.item_id}-model-{index + 1}",
                    text_zh=text.strip()[:1200],
                    evidence_ids=tuple(ids),
                    confidence_basis=basis,
                    quote=quote.strip()[:1200],
                )
            )
        review = result.data.get("review")
        if isinstance(review, dict):
            review_claims: list[Claim] = []
            for aspect in ("background", "method", "conclusion"):
                section = review.get(aspect)
                if not isinstance(section, dict):
                    continue
                text = section.get("text")
                evidence_items = section.get("evidence")
                if not isinstance(text, str) or not text.strip() or not isinstance(evidence_items, list):
                    continue
                ids: list[str] = []
                quotes: list[str] = []
                valid = True
                for evidence_item in evidence_items:
                    if not isinstance(evidence_item, dict):
                        valid = False
                        break
                    evidence_id = evidence_item.get("evidence_id")
                    quote = evidence_item.get("quote")
                    if (
                        not isinstance(evidence_id, str)
                        or evidence_id not in evidence_quotes
                        or not isinstance(quote, str)
                        or not quote_supported(quote, [evidence_quotes[evidence_id]])
                    ):
                        valid = False
                        break
                    ids.append(evidence_id)
                    quotes.append(quote)
                if not valid or not ids or not numbers_supported(text, " ".join(quotes)):
                    continue
                review_claims.append(
                    Claim(
                        claim_id=f"{item.item_id}-review-{aspect}",
                        text_zh=text.strip()[:3000],
                        evidence_ids=tuple(ids),
                        confidence_basis=f"review:{aspect}",
                        quote=" | ".join(quotes)[:4000],
                    )
                )
            if len(review_claims) == 3:
                accepted = review_claims
        limitations_raw = result.data.get("limitations", [])
        limitations = [str(value)[:500] for value in limitations_raw if isinstance(value, str)] if isinstance(limitations_raw, list) else []
        return accepted, limitations, result
    def analyze(
        self,
        items: list[ContentItem],
        decisions: Sequence[CuratorDecision],
        config: AppConfig,
        model: ModelClient | None = None,
        fulltexts: dict[str, FullTextDocument] | None = None,
    ) -> list[AnalysisResult]:
        selected_ids = {entry.item_id for entry in decisions if entry.decision == Decision.SELECT}
        selected = [item for item in items if item.item_id in selected_ids]
        results: list[AnalysisResult] = []
        self.diagnostics = []
        for item in selected:
            fulltext = (fulltexts or {}).get(item.item_id)
            fallback_claims, _ = _fallback_claims(item)
            fulltext_missing: list[str] = []
            if item.content_type == "paper" and fulltext and fulltext.status == "ok":
                fallback_claims = [
                    (
                        Claim(
                            claim_id=claim.claim_id,
                            text_zh=claim.text_zh.replace(
                                "这里只解读公开摘要，具体实验结论仍需回到原文核对。",
                                "",
                            ),
                            evidence_ids=claim.evidence_ids,
                            confidence_basis=claim.confidence_basis,
                            quote=claim.quote,
                        )
                        if claim.confidence_basis == "plain_language_summary"
                        else claim
                    )
                    for claim in fallback_claims
                    if not claim.confidence_basis.startswith("aspect:")
                ]
                fulltext_claims, fulltext_missing = _fulltext_claims(item, fulltext)
                fallback_claims.extend(fulltext_claims)
            missing_fields = list(_missing_fields(item))
            missing_fields.extend(fulltext_missing)
            aspects = {
                claim.confidence_basis.removeprefix("aspect:")
                for claim in fallback_claims
                if claim.confidence_basis.startswith("aspect:")
            }
            if item.content_type == "news":
                limitation = "内容来自发布方提供的公开材料，本流程未作独立实验或商业验证。"
                missing_fields.append("第三方验证与独立评测（当前仅见发布方材料）")
            elif item.content_type == "project":
                limitation = "分析基于公开元数据和已获取的 README；未构建、运行或审计代码，不能保证模型权重、硬件兼容性或复现成功。"
                readme_fetched = bool(item.metadata.get("readme_excerpt"))
                if not readme_fetched:
                    missing_fields.append("完整 README、运行方式与依赖说明（未获取）")
                else:
                    if "environment" not in aspects and "run" not in aspects:
                        missing_fields.append("明确的环境依赖与运行步骤（README 未说明）")
                    if "models" not in aspects:
                        missing_fields.append("预训练模型或数据集资源（README 未说明）")
                    if "demo" not in aspects:
                        missing_fields.append("可运行示例或演示（README 未说明）")
                    if "results" not in aspects:
                        missing_fields.append("公开实验设置与效果（README 未说明）")
            else:
                if fulltext and fulltext.status == "ok":
                    format_label = "HTML" if fulltext.source_format == "html" else "PDF"
                    limitation = (
                        f"分析基于 arXiv 官方 {format_label} 本地抽取全文；"
                        "事实与数字绑定章节/段落或页码证据，无法可靠抽取的页面不会用于结论。"
                    )
                else:
                    limitation = "当前只取得标题、摘要和元数据，未获取论文全文；分析仅作为摘要级简讯。"
                    if "experiment" not in aspects:
                        missing_fields.append("实验设置、基线、指标或结果（当前摘要未提供）")
                    if "method" not in aspects:
                        missing_fields.append("可确认的方法细节（当前摘要未明确）")
            limitations = [limitation]
            claims = fallback_claims
            model_used = False
            fallback_used = True
            if model is not None and config.model.enabled:
                model_claims, model_limitations, model_result = self._model_analysis(
                    item,
                    model,
                    fulltext,
                    config.model.max_input_chars,
                )
                diagnostic = {
                    "item_id": item.item_id,
                    "status": model_result.status,
                    "error_code": model_result.error_code,
                    "accepted_claims": len(model_claims),
                }
                self.diagnostics.append(diagnostic)
                if model_claims:
                    claims = model_claims
                    limitations = list(dict.fromkeys(model_limitations + limitations))
                    model_used = True
                    fallback_used = False
                    model_aspects = {
                        claim.confidence_basis.removeprefix("aspect:")
                        for claim in claims
                        if claim.confidence_basis.startswith("aspect:")
                    }
                    if any(claim.confidence_basis == "review:background" for claim in claims):
                        model_aspects.add("problem")
                    if any(claim.confidence_basis == "review:method" for claim in claims):
                        model_aspects.add("method")
                    if any(claim.confidence_basis == "review:conclusion" for claim in claims):
                        model_aspects.update({"results", "experiment"})
                    if (
                        item.content_type == "paper"
                        and "experiment" not in model_aspects
                        and "results" not in model_aspects
                    ):
                        missing_fields.append("实验设置、基线、指标或结果（当前材料未提供）")
            evidence_level = "abstract_only"
            if item.content_type == "paper" and fulltext and fulltext.status == "ok":
                evidence_level = (
                    "fulltext_html"
                    if fulltext.source_format == "html"
                    else "fulltext_pdf"
                )
            results.append(
                AnalysisResult(
                    item_id=item.item_id,
                    content_type=item.content_type,
                    claims=tuple(claims),
                    limitations=tuple(limitations),
                    missing_fields=tuple(dict.fromkeys(missing_fields)),
                    model_used=model_used,
                    fallback_used=fallback_used,
                    analysis_version="v1",
                    evidence_level=evidence_level,
                )
            )
        return results