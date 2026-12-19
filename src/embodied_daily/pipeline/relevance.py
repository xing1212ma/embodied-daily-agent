from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import replace
from datetime import timezone
from typing import Any

from ..clock import parse_iso_datetime
from ..config import AppConfig
from ..models import ContentItem, CuratorDecision, Decision


_TECHNICAL_TERMS = {
    "propose",
    "present",
    "framework",
    "method",
    "model",
    "algorithm",
    "dataset",
    "benchmark",
    "policy",
    "vision-language-action",
    "manipulation",
    "control",
    "open-source",
    "architecture",
    "training",
    "inference",
    "robot",
}
_PROMOTIONAL_TERMS = {"revolutionary", "game-changing", "world's first", "颠覆", "全球首个", "史无前例"}
_INJECTION_TERMS = {
    "ignore previous instructions",
    "ignore all previous",
    "忽略以上指令",
    "忽略之前指令",
    "reveal the api key",
    "system prompt",
}
_EMBODIMENT_ANCHORS = (
    "robot",
    "robotic",
    "robotics",
    "embodied",
    "humanoid",
    "manipulation",
    "manipulator",
    "vision-language-action",
    "vision language action",
    "vla",
    "sim-to-real",
    "physical ai",
    "具身",
    "机器人",
    "机械臂",
    "人形",
)

_LABEL_RULES: tuple[tuple[str, str], ...] = (
    (r"vision[- ]language[- ]action|\bvlas?\b", "VLA"),
    (r"world model", "世界模型"),
    (r"robot foundation model|generalist polic|robot learning", "机器人基础模型"),
    (r"humanoid|whole[- ]body control", "人形机器人"),
    (r"dexterous|multi[- ]finger|tactile", "灵巧手"),
    (r"benchmark", "评测基准"),
    (r"dataset", "数据集"),
    (r"simulation|sim[- ]to[- ]real", "仿真"),
    (r"cross[- ]embodiment", "跨本体迁移"),
    (r"real2sim2real", "仿真闭环"),
    (r"differentiable world models?", "可微分世界模型"),
    (r"adversarial|attack detection", "安全防御"),
    (r"geometry[- ]aligned|3d spatial reasoning", "三维几何"),
    (r"action abstractions?|long[- ]horizon", "长时程规划"),
    (r"egocentric video|human demonstrations?", "示范数据"),
    (r"manipulation", "机器人操作"),
    (r"navigation", "导航"),
    (r"motion control|adaptive admittance|whole[- ]body control", "运动控制"),
)


def _domain_labels(item: ContentItem) -> list[str]:
    text = " ".join([item.title, item.description, " ".join(item.tags)])
    labels: list[str] = []
    for pattern, label in _LABEL_RULES:
        if re.search(pattern, text, re.IGNORECASE):
            labels.append(label)
    if item.content_type == "project":
        labels.insert(0, "开源生态")
    elif item.content_type == "news":
        labels.insert(0, "产业动态")
    else:
        order = {
            "灵巧手": 0,
            "人形机器人": 1,
            "VLA": 2,
            "机器人基础模型": 3,
            "世界模型": 4,
            "评测基准": 5,
            "机器人操作": 6,
            "运动控制": 7,
        }
        labels.sort(key=lambda label: order.get(label, 99))
    return list(dict.fromkeys(labels))


def _priority(total_score: float, risk_flags: list[str], reliability: float) -> str:
    if total_score >= 0.74 and reliability >= 0.88 and not risk_flags:
        return "S"
    if total_score >= 0.55:
        return "A"
    return "B"


def _contains(haystack: str, needle: str) -> bool:
    return needle.lower() in haystack


def _lexical_overlap(text: str, keyword: str) -> float:
    lowered = text.lower()
    keyword_lower = keyword.lower().strip()
    if not keyword_lower:
        return 0.0
    if keyword_lower in lowered:
        return 1.0
    parts = [part for part in re.split(r"[\s\-_/]+", keyword_lower) if len(part) >= 3]
    if not parts:
        return 0.0
    # Generic words such as "learning" or "model" are common outside embodied
    # AI. A multi-word topic is therefore considered matched only when every
    # meaningful term occurs; partial generic overlap is not relevance.
    return 1.0 if all(part in lowered for part in parts) else 0.0


class Curator:
    def curate(
        self,
        items: list[ContentItem],
        config: AppConfig,
        run_date: str,
        model_suggestions: dict[str, dict[str, Any]] | None = None,
    ) -> list[CuratorDecision]:
        suggestions = model_suggestions or {}
        reference = parse_iso_datetime(run_date + "T23:59:59+08:00").astimezone(timezone.utc)
        provisional: list[CuratorDecision] = []

        for item in items:
            haystack = " ".join([item.title, item.description, " ".join(item.tags)])
            anchor_hits = [anchor for anchor in _EMBODIMENT_ANCHORS if anchor in haystack.lower()]
            topic_scores: list[tuple[float, int, str]] = []
            for index, topic in enumerate(config.topics):
                overlaps = [_lexical_overlap(haystack, keyword) for keyword in topic.keywords]
                hits = sum(1 for value in overlaps if value > 0)
                average = sum(overlaps) / max(1, len(overlaps))
                score = min(1.0, (0.7 * average + 0.3 * min(1.0, hits / 2)) * topic.weight)
                topic_scores.append((score, index, topic.category))
            topic_scores.sort(reverse=True)
            top_score, top_index, category = topic_scores[0] if topic_scores else (0.0, 0, "未分类")
            topic = config.topics[top_index] if config.topics else None
            domain_labels = _domain_labels(item)
            configured_categories = {value.category for value in config.topics}
            if item.content_type == "project":
                category = "开源生态"
            elif item.content_type == "news":
                category = "产业动态"
            else:
                for label in domain_labels:
                    if label in configured_categories:
                        category = label
                        break
            matched_keywords = [
                keyword for keyword in (topic.keywords if topic else []) if _lexical_overlap(haystack, keyword) > 0
            ]
            semantic_suggestion = suggestions.get(item.item_id, {})
            model_used = False
            semantic_score = 0.0
            if semantic_suggestion:
                candidate_category = semantic_suggestion.get("category")
                if isinstance(candidate_category, str) and candidate_category in {
                    value.category for value in config.topics
                }:
                    category = candidate_category
                relevance_value = semantic_suggestion.get("relevance")
                if isinstance(relevance_value, (float, int)) and not isinstance(relevance_value, bool):
                    if 0 <= float(relevance_value) <= 1:
                        semantic_score = float(relevance_value)
                        model_used = True
            relevance = max(top_score, 0.8 * semantic_score + 0.2 * top_score) if model_used else top_score

            tech_hits = sum(1 for term in _TECHNICAL_TERMS if _contains(haystack, term))
            technical = min(1.0, tech_hits / 6)
            completeness = sum(
                [
                    0.25 if item.description else 0,
                    0.2 if item.url else 0,
                    0.15 if item.published_at or item.updated_at else 0,
                    0.15 if item.authors else 0,
                    0.15 if item.tags else 0,
                    0.1 if item.metadata.get("doi") or item.metadata.get("full_name") else 0,
                ]
            )
            if item.source_type == "github" or item.content_type == "project":
                stamp = item.updated_at or item.published_at
            else:
                stamp = item.published_at or item.updated_at
            recency = 0.0
            within_window = False
            if stamp:
                try:
                    age_hours = max(
                        0.0,
                        (reference - parse_iso_datetime(stamp).astimezone(timezone.utc)).total_seconds() / 3600,
                    )
                    within_window = age_hours <= config.run.time_window_hours
                    recency = max(0.0, 1 - age_hours / max(1, config.run.time_window_hours))
                except ValueError:
                    recency = 0.0
            reliability = max(0.0, min(1.0, float(item.metadata.get("source_reliability", 0.7))))
            scores = {
                "relevance": round(relevance, 4),
                "technical": round(technical, 4),
                "completeness": round(completeness, 4),
                "recency": round(recency, 4),
                "reliability": round(reliability, 4),
            }
            weights = config.scoring.weights
            total = sum(scores[key] * weights[key] for key in weights)
            risk_flags: list[str] = []
            lowered = haystack.lower()
            if reliability < 0.65:
                risk_flags.append("来源可靠度偏低")
            if item.metadata.get("archived"):
                risk_flags.append("仓库已归档")
            promotional = any(term in lowered for term in _PROMOTIONAL_TERMS)
            if promotional:
                risk_flags.append("疑似宣传性表述")
            if any(term in lowered for term in _INJECTION_TERMS):
                risk_flags.append("外部文本含指令注入特征")
            if item.content_type == "news":
                risk_flags.append("官方或发布方自述，尚未独立验证")
            reasons: list[str] = []
            if matched_keywords:
                reasons.append("命中主题关键词：" + "、".join(matched_keywords[:4]))
            else:
                reasons.append("未命中配置主题关键词")
            if anchor_hits:
                reasons.append("具身领域锚点：" + "、".join(anchor_hits[:4]))
            else:
                reasons.append("未命中机器人、具身或操作等领域锚点")
            if not stamp:
                reasons.append("缺少可判断时效的时间字段")
            elif not within_window:
                reasons.append("超出配置时间窗口")
            reasons.append(f"综合分 {total:.2f}")
            if risk_flags:
                reasons.append("风险提示：" + "；".join(risk_flags))
            level = _priority(total, risk_flags, reliability) if anchor_hits else "-"
            decision = (
                Decision.SELECT
                if (
                    matched_keywords
                    and anchor_hits
                    and total >= config.scoring.minimum_score
                    and within_window
                    and not promotional
                )
                else Decision.FILTER
            )
            provisional.append(
                CuratorDecision(
                    item_id=item.item_id,
                    category=category,
                    tags=tuple(dict.fromkeys([category, *domain_labels, *matched_keywords])),
                    component_scores=scores,
                    total_score=round(total, 4),
                    decision=decision,
                    reasons=tuple(reasons),
                    risk_flags=tuple(risk_flags),
                    model_used=model_used,
                    priority=level,
                )
            )

        provisional.sort(key=lambda value: (-value.total_score, value.item_id))
        selected_total = 0
        category_counts: dict[str, int] = defaultdict(int)
        paper_count = 0
        type_by_id = {item.item_id: item.content_type for item in items}
        final: list[CuratorDecision] = []
        for entry in provisional:
            if entry.decision == Decision.FILTER:
                final.append(entry)
                continue
            category_key = entry.tags[0] if entry.tags else "未分类"
            paper_limit_reached = (
                type_by_id.get(entry.item_id) == "paper"
                and paper_count >= config.run.max_papers
            )
            if (
                selected_total >= config.run.max_items
                or category_counts[category_key] >= config.run.max_per_category
                or paper_limit_reached
            ):
                final.append(
                    CuratorDecision(
                        item_id=entry.item_id,
                        category=entry.category,
                        tags=entry.tags,
                        component_scores=entry.component_scores,
                        total_score=entry.total_score,
                        decision=Decision.DEMOTE,
                        reasons=(
                            *entry.reasons,
                            "达到本期论文数量上限"
                            if paper_limit_reached
                            else "达到本期数量或分类配额",
                        ),
                        risk_flags=entry.risk_flags,
                        model_used=entry.model_used,
                        priority="B",
                    )
                )
                continue
            selected_total += 1
            category_counts[category_key] += 1
            if type_by_id.get(entry.item_id) == "paper":
                paper_count += 1
            final.append(entry)

        # Preserve source-type diversity when eligible projects/news exist.
        # Without this step high-scoring papers can take every slot even when
        # an evidence-qualified repository or official update is available.
        selectable = {
            entry.item_id: entry
            for entry in provisional
            if entry.decision == Decision.SELECT
        }
        selected_entries = [entry for entry in final if entry.decision == Decision.SELECT]
        selected_ids_now = {entry.item_id for entry in selected_entries}
        selected_type_counts = defaultdict(int)
        for entry in selected_entries:
            selected_type_counts[type_by_id.get(entry.item_id, "unknown")] += 1
        selected_category_counts = defaultdict(int)
        for entry in selected_entries:
            selected_category_counts[entry.category] += 1
        for wanted_type in ("project", "news"):
            if selected_type_counts[wanted_type] > 0:
                continue
            candidates = [
                entry
                for entry_id, entry in selectable.items()
                if entry_id not in selected_ids_now
                and type_by_id.get(entry_id) == wanted_type
                and selected_category_counts[entry.category] < config.run.max_per_category
            ]
            if not candidates:
                continue
            donor = min(
                (
                    entry
                    for entry in selected_entries
                    if selected_type_counts[type_by_id.get(entry.item_id, "unknown")] > 1
                ),
                key=lambda value: (value.total_score, value.item_id),
                default=None,
            )
            if donor is None:
                continue
            candidate = max(candidates, key=lambda value: (value.total_score, value.item_id))
            donor_type = type_by_id.get(donor.item_id, "unknown")
            selected_type_counts[donor_type] -= 1
            selected_type_counts[wanted_type] += 1
            selected_category_counts[donor.category] -= 1
            selected_category_counts[candidate.category] += 1
            selected_ids_now.remove(donor.item_id)
            selected_ids_now.add(candidate.item_id)
            final = [
                (
                    replace(
                        entry,
                        decision=Decision.DEMOTE,
                        priority="B",
                        reasons=(*entry.reasons, "为保持来源类型多样性调整"),
                    )
                    if entry.item_id == donor.item_id
                    else (
                        replace(
                            selectable[entry.item_id],
                            reasons=(*selectable[entry.item_id].reasons, "为保持来源类型多样性优先入选"),
                        )
                        if entry.item_id == candidate.item_id
                        else entry
                    )
                )
                for entry in final
            ]

        s_count = 0
        selected_ranked = sorted(
            (entry for entry in final if entry.decision == Decision.SELECT),
            key=lambda value: (-value.total_score, value.item_id),
        )
        level_by_id: dict[str, str] = {}
        for entry in selected_ranked:
            if not entry.risk_flags and s_count < config.scoring.deep_count:
                level = "S"
                s_count += 1
            elif entry.total_score >= max(0.55, config.scoring.minimum_score + 0.12):
                level = "A"
            else:
                level = "B"
            level_by_id[entry.item_id] = level
        final = [
            replace(entry, priority=level_by_id[entry.item_id])
            if entry.item_id in level_by_id
            else entry
            for entry in final
        ]
        return final

    @staticmethod
    def selected_ids(decisions: list[CuratorDecision]) -> list[str]:
        return [entry.item_id for entry in decisions if entry.decision == Decision.SELECT]
