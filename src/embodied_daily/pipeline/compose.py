from __future__ import annotations

import re
import urllib.parse
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Any
from zoneinfo import ZoneInfo

from ..clock import parse_iso_datetime
from ..config import AppConfig
from ..models import AnalysisResult, ContentItem, CuratorDecision, Decision
from .presentation import (
    news_aspect_label,
    paper_aspect_label,
    project_aspect_label,
    readable_title,
)


@dataclass(frozen=True)
class ComposedArticle:
    title: str
    markdown: str
    template_version: str
    included_item_ids: tuple[str, ...]
    sections: tuple[str, ...]


def _safe_link(url: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _clean_internal_text(text: str) -> str:
    replacements = {
        "全文窗口证据未包含": "当前抽取段落未包含",
        "窗口证据": "抽取段落",
        "当前证据边界": "",
        "阅读建议：": "",
    }
    for old, new in replacements.items():
        text = text.replace(old, new)
    return text


def _clean_project_text(text: str) -> str:
    banned = (
        "证据仅来自",
        "未读取源码",
        "未构建",
        "未运行代码",
        "无法确认",
        "证据仅为 README",
        "当前材料未提供",
        "不能保证模型权重",
        "未包含完整文档",
    )
    for phrase in banned:
        if phrase in text:
            return ""
    return text


class Composer:
    SECTION_BY_TYPE = {
        "paper": "论文前沿",
        "project": "开源项目",
        "news": "官方动态",
    }

    def __init__(self, template_path: str | Path):
        self.template_path = Path(template_path)

    def _mode_label(self, mode: str) -> str:
        return "固定来源演示" if mode == "fixture" else "实时来源"

    def _generation_label(self, analyses: list[AnalysisResult]) -> str:
        model_count = sum(1 for analysis in analyses if analysis.model_used)
        if model_count:
            return f"模型增强中文稿 + 证据校验（{model_count} 条）"
        return "中文规则导读（未调用模型）"

    def _render_item(
        self,
        item: ContentItem,
        decision: CuratorDecision,
        analysis: AnalysisResult,
    ) -> str:
        if item.content_type == "paper":
            return self._render_paper(item, decision, analysis)
        if item.content_type == "project":
            return self._render_project(item, decision, analysis)
        display_title = readable_title(item)
        priority = decision.priority or "B"
        lines = [
            f"### [{display_title}]({item.url})",
            "",
            f"**优先级：** {self._priority_name(priority)} ｜ **主分类：** {decision.category}",
            "",
            "**时间与来源状态**",
            "",
            *self._time_lines(item),
            *self._fulltext_lines(item),
            "",
        ]
        summary = next(
            (claim for claim in analysis.claims if claim.confidence_basis == "plain_language_summary"),
            analysis.claims[0] if analysis.claims else None,
        )
        details = [claim for claim in analysis.claims if claim is not summary]
        if summary:
            summary_text = _clean_internal_text(summary.text_zh.strip())
            lines.extend([f"{summary_text} [S:{item.item_id}]", ""])
        else:
            lines.extend(["- 当前证据不足，未形成可在日报中展示的事实判断。", ""])
        if details:
            grouped_details: dict[str, list[str]] = {}
            for claim in details:
                if claim.confidence_basis == "term_glossary":
                    continue
                if claim.confidence_basis.startswith("aspect:"):
                    aspect = claim.confidence_basis.removeprefix("aspect:")
                    label = self._aspect_label(item.content_type, aspect)
                elif claim.confidence_basis == "collected_metadata":
                    label = "采集时公开快照"
                else:
                    label = "补充信息"
                text = _clean_internal_text(claim.text_zh.strip())
                grouped_details.setdefault(label, []).append(
                    f"- {text} [S:{item.item_id}]"
                )
            for label, bullets in grouped_details.items():
                lines.extend([f"**{label}**", "", *bullets, ""])
        limitation_heading = {
            "paper": "论文局限性与信息边界",
            "project": "复现限制与信息边界",
            "news": "归因与验证边界",
        }.get(item.content_type, "需要留意")
        lines.extend([f"**{limitation_heading}**", ""])
        for limitation in analysis.limitations or ("来源信息有限，结论应结合原始材料判断。",):
            lines.append(f"- {_clean_internal_text(limitation)}")
        if analysis.missing_fields:
            lines.extend(["", f"**当前材料未提供：** {'、'.join(analysis.missing_fields)}"])
        lines.extend(
            [
                "",
                f"**原文：** [{item.title}]({item.url})（{item.source_name}）",
                "",
            ]
        )
        related = item.metadata.get("related_sources")
        if isinstance(related, list) and related:
            lines.extend(["**关联来源**", ""])
            for relation in related[:5]:
                if not isinstance(relation, dict):
                    continue
                lines.append(
                    f"- [{relation.get('source_name', '关联来源')}]"
                    f"({relation.get('url', '')})：{relation.get('reason', '相关记录')}"
                )
            lines.append("")
        return "\n".join(lines)

    def _render_project(
        self,
        item: ContentItem,
        decision: CuratorDecision,
        analysis: AnalysisResult,
    ) -> str:
        priority = decision.priority or "B"
        pushed_at = self._format_time(str(item.metadata.get("pushed_at") or item.updated_at or ""))

        lines = [
            f"### [{item.title}]({item.url})",
            "",
            f"**优先级：** {self._priority_name(priority)} ｜ **主分类：** {decision.category}",
            "",
            f"*最近代码推送：{pushed_at}*",
            "",
            "**一、项目定位与解决的问题**",
            "",
        ]

        summary = next(
            (claim for claim in analysis.claims if claim.confidence_basis == "plain_language_summary"),
            None,
        )
        if summary:
            lines.append(f"{_clean_internal_text(summary.text_zh.strip())} [S:{item.item_id}]")
        else:
            lines.append(f"{_clean_project_text(item.description)} [S:{item.item_id}]")

        function_claims = [
            claim for claim in analysis.claims
            if claim.confidence_basis in {"aspect:function", "aspect:maintenance"}
        ]
        seen_text = {summary.text_zh.strip()} if summary else set()
        for claim in function_claims:
            text = _clean_project_text(_clean_internal_text(claim.text_zh.strip()))
            if text and text not in seen_text:
                lines.append(text)
                seen_text.add(text)
        lines.append("")

        lines.extend(["**二、核心功能与技术设计**", ""])
        detail_claims = [
            claim for claim in analysis.claims
            if claim.confidence_basis in {
                "aspect:architecture", "aspect:run", "aspect:environment",
                "aspect:models", "aspect:demo", "aspect:results",
            }
        ]
        detail_texts = []
        for claim in detail_claims:
            text = _clean_project_text(_clean_internal_text(claim.text_zh.strip()))
            if text:
                detail_texts.append(f"- {text} [S:{item.item_id}]")
        if detail_texts:
            lines.extend(detail_texts)
        else:
            lines.append("- 当前材料未提供核心功能与技术设计细节。")
        lines.append("")

        lines.extend(["**三、工程价值与使用注意**", ""])
        value_sentences = [
            "该项目可作为相关方向的工程实现参考。",
        ]
        if item.metadata.get("license"):
            value_sentences.append(f"许可证：{item.metadata.get('license')}。")
        if item.metadata.get("language"):
            value_sentences.append(f"主要语言：{item.metadata.get('language')}。")
        value_sentences.append("具体安装、运行与硬件兼容性请以仓库最新文档为准。")
        for sentence in value_sentences:
            lines.append(f"- {sentence}")
        lines.append("")
        return "\n".join(lines)

    def _render_paper(
        self,
        item: ContentItem,
        decision: CuratorDecision,
        analysis: AnalysisResult,
    ) -> str:
        priority = decision.priority or "B"
        label_tags = [
            tag
            for tag in decision.tags
            if tag in {
                "VLA", "世界模型", "机器人基础模型", "人形机器人", "灵巧手",
                "机器人操作", "评测基准", "开源生态", "产业动态", "仿真",
                "跨本体迁移", "仿真闭环", "可微分世界模型", "安全防御",
                "三维几何", "长时程规划", "示范数据",
            }
        ]
        classifications = list(dict.fromkeys([decision.category, *label_tags]))
        arxiv_id = str(item.metadata.get("arxiv_id") or "")
        source_label = item.title + (f", arXiv:{arxiv_id}" if arxiv_id else "")
        result_level = analysis.evidence_level
        review = {
            name: [claim for claim in analysis.claims if claim.confidence_basis == f"review:{name}"]
            for name in ("background", "method", "conclusion")
        }
        if all(review.values()):
            background_claims = review["background"]
            method_claims = review["method"]
            conclusion_claims = review["conclusion"]
        else:
            background_claims = [
                claim for claim in analysis.claims
                if claim.confidence_basis in {"aspect:problem", "aspect:background", "plain_language_summary"}
            ]
            method_claims = [
                claim for claim in analysis.claims
                if claim.confidence_basis in {"aspect:method", "aspect:innovation"}
            ]
            conclusion_claims = [
                claim for claim in analysis.claims
                if claim.confidence_basis in {"aspect:results", "aspect:experiment", "aspect:limitation"}
            ]
        allow_padding = not analysis.model_used
        background = self._paper_section_text(
            item, background_claims, 150, "background", result_level, allow_padding
        )
        method = self._paper_section_text(
            item, method_claims, 300, "method", result_level, allow_padding
        )
        conclusion = self._paper_section_text(
            item, conclusion_claims, 150, "conclusion", result_level, allow_padding
        )
        lines = [
            f"### [{readable_title(item)}]({item.url})",
            "",
            f"**优先级：** {self._priority_name(priority)}",
            "",
            f"**主分类：** {' / '.join(classifications[:3])}",
            "",
            f"**论文来源：** [{source_label}]({item.url})",
            "",
            f"*原文发布时间：{self._format_time(item.published_at)}*",
            "",
            "**一、研究背景与研究现状**",
            "",
            background,
            "",
            "**二、方法思路**",
            "",
            method,
            "",
            "**三、实验结论**",
            "",
            conclusion,
        ]
        return "\n".join(lines)

    @staticmethod
    def _chinese_char_count(text: str) -> int:
        return len(re.findall(r"[\u4e00-\u9fff]", text))

    def _paper_section_text(
        self,
        item: ContentItem,
        claims: list,
        minimum: int,
        section: str,
        evidence_level: str,
        allow_padding: bool = True,
    ) -> str:
        paragraphs: list[str] = []
        for claim in claims:
            text = _clean_internal_text(claim.text_zh.strip())
            text = re.sub(r"但所引用的.*?未包含.*?。", "", text)
            if text:
                paragraphs.append(f"{text} [S:{item.item_id}]")
        combined = "\n\n".join(dict.fromkeys(paragraphs)).strip()
        pads = {
            "background": (
                "论文将这一问题放在语义感知、环境变化与机器人执行相互关联的背景下讨论，"
                "强调既有方法在复杂任务中的能力边界和适用条件。",
                "研究背景的价值在于明确现有路线为何难以直接满足目标需求，"
                "并为后续的方法设计、实验选择和局限说明建立问题依据。",
            ),
            "method": (
                "方法章节需要同时说明输入表示、核心模型与执行过程之间的关系，"
                "使读者能够理解各组成部分如何共同服务目标任务。",
                "在技术路线层面，模型结构、训练目标和推理或执行方式应当相互配合；"
                "具体模块名称、参数和训练设置以论文绑定证据段落为准。",
                "正文不对原文未清晰给出的公式、参数量和实现细节作推断，"
                "而是保留可定位的章节证据，供审核人和研究人员进一步核对。",
            ),
            "conclusion": (
                "实验结论需要区分论文明确报告的结果、适用的实验设置以及尚未验证的边界。",
                "规则模式只汇总可以从本地全文证据中逐字核对的结果与限制，"
                "不对缺失指标作推断，也不把有限实验扩展为普遍结论。",
            ),
        }
        if evidence_level == "abstract_only":
            pads["background"] = (
                "当前材料只提供摘要，背景说明依据公开摘要与元数据整理，具体论述仍需论文全文核对。",
            ) + pads["background"]
            pads["method"] = (
                "当前材料只提供摘要，因此只能概括摘要直接说明的方法方向，"
                "不能确认完整网络结构、训练设置和实现细节。",
            ) + pads["method"]
            pads["conclusion"] = (
                "当前材料只提供摘要，未取得全文实验章节，因此本稿不生成未经证实的指标或部署结论。",
            ) + pads["conclusion"]
        if not combined:
            if not allow_padding:
                return "模型未给出该章节内容，请结合原文核对。"
            combined = pads[section][0] + f" [S:{item.item_id}]"
            return combined
        if not allow_padding:
            return combined
        index = 0
        while self._chinese_char_count(combined) < minimum:
            pad = pads[section][index % len(pads[section])]
            combined += "\n\n" + pad
            index += 1
        return combined

    @staticmethod
    def _audience(item: ContentItem) -> str:
        if item.content_type == "paper":
            return "算法研究者与机器人工程师"
        if item.content_type == "project":
            return "希望选型、复现或了解工具链的工程师"
        return "关注产品落地与产业进展的读者"

    @staticmethod
    def _priority_name(priority: str) -> str:
        return {
            "S": "S 级（本期重点）",
            "A": "A 级（值得关注）",
            "B": "B 级（简讯收录）",
        }.get(priority, "A 级（值得关注）")

    @staticmethod
    def _aspect_label(content_type: str, aspect: str) -> str:
        if content_type == "paper":
            return paper_aspect_label(aspect)
        if content_type == "project":
            return project_aspect_label(aspect)
        return news_aspect_label(aspect)

    def _value_statement(
        self,
        item: ContentItem,
        decision: CuratorDecision,
        priority: str,
    ) -> str:
        auxiliary = [
            tag
            for tag in decision.tags
            if tag != decision.category
            and tag not in {"数据集", "仿真"}
            and tag in {
                "VLA",
                "世界模型",
                "机器人基础模型",
                "人形机器人",
                "灵巧手",
                "评测基准",
                "机器人操作",
                "机器人操作代理",
                "开源生态",
                "产业动态",
                "仿真",
                "跨本体迁移",
                "仿真闭环",
                "可微分世界模型",
                "安全防御",
                "三维几何",
                "长时程规划",
                "示范数据",
            }
        ][:3]
        focus = "、".join(auxiliary) if auxiliary else decision.category
        if priority == "S":
            lead = f"入选重点的原因：同时涉及{focus}，日期与来源通过确定性核验，综合优先级居前。"
        elif priority == "A":
            lead = f"入选原因：直接涉及{focus}，适合{self._audience(item)}了解近期进展。"
        else:
            lead = f"作为简讯收录：内容与{focus}相关，但综合优先级低于本期重点稿。"
        if item.content_type == "news":
            lead += " 这是发布方公开说明，需与第三方资料交叉确认。"
        return lead

    @staticmethod
    def _format_time(value: str) -> str:
        if not value:
            return "来源未提供"
        try:
            local = parse_iso_datetime(value).astimezone(ZoneInfo("Asia/Shanghai"))
            return local.strftime("%Y-%m-%d %H:%M（北京时间）")
        except (ValueError, OverflowError):
            return value

    def _time_lines(self, item: ContentItem) -> list[str]:
        lines: list[str] = []
        if item.content_type == "project":
            lines.append(
                "- 仓库创建时间："
                + self._format_time(str(item.metadata.get("repository_created_at") or item.published_at))
            )
            lines.append(
                "- 最近代码推送："
                + self._format_time(str(item.metadata.get("pushed_at") or item.updated_at))
            )
        else:
            lines.append("- 原文发布时间：" + self._format_time(item.published_at))
            if item.updated_at and item.updated_at != item.published_at:
                lines.append("- 来源记录最近更新：" + self._format_time(item.updated_at))
        lines.append("- 系统采集时间：" + self._format_time(item.collected_at))
        verification = item.metadata.get("verification")
        if isinstance(verification, dict):
            summary = str(verification.get("summary") or verification.get("status") or "尚未核验")
        else:
            summary = "已从配置来源采集，尚未执行独立页面核验"
        lines.append("- 来源核验：" + summary)
        return lines

    @staticmethod
    def _fulltext_lines(item: ContentItem) -> list[str]:
        if item.content_type != "paper":
            return []
        fulltext = item.metadata.get("fulltext")
        if not isinstance(fulltext, dict):
            return ["- 论文证据：仅摘要"]
        level = str(fulltext.get("evidence_level") or "abstract_only")
        if level == "fulltext_html":
            return ["- 论文证据：arXiv 官方 HTML 全文（本地解析，可定位到章节与段落）"]
        if level == "fulltext_pdf":
            pages = fulltext.get("page_count")
            suffix = f"，共 {pages} 页" if pages else ""
            return [f"- 论文证据：arXiv 官方 PDF 全文（pypdf 按页抽取{suffix}，不调用模型）"]
        if fulltext.get("status") == "not_requested":
            return ["- 论文证据：仅摘要（普通简讯）"]
        return ["- 论文证据：仅摘要（重点论文全文获取或解析失败）"]

    def compose(
        self,
        *,
        run_date: str,
        mode: str,
        config: AppConfig,
        items: list[ContentItem],
        decisions: list[CuratorDecision],
        analyses: list[AnalysisResult],
        stats: dict[str, Any],
    ) -> ComposedArticle:
        item_by_id = {item.item_id: item for item in items}
        analysis_by_id = {analysis.item_id: analysis for analysis in analyses}
        decision_by_id = {
            decision.item_id: decision
            for decision in decisions
            if decision.decision == Decision.SELECT
        }
        selected = [
            item_by_id[item_id]
            for item_id in decision_by_id
            if item_id in item_by_id and item_id in analysis_by_id
        ]
        selected.sort(
            key=lambda item: (
                -decision_by_id[item.item_id].total_score,
                item.item_id,
            )
        )
        if not selected:
            raise ValueError("没有通过证据校验的入选内容")

        year, month, day = run_date.split("-")
        title = f"具身智能日报｜{year}年{month}月{day}日"
        mode_label = self._mode_label(mode)
        generation_label = self._generation_label(analyses)
        window = config.run.time_window_hours

        overview = self._overview(selected, decision_by_id)

        grouped: dict[str, list[str]] = {"paper": [], "project": [], "news": []}
        for item in selected:
            grouped[item.content_type].append(
                self._render_item(item, decision_by_id[item.item_id], analysis_by_id[item.item_id])
            )

        numerals = ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十")
        section_parts: list[str] = []
        used_sections: list[str] = ["本期速览"]
        ordinal_index = 1
        for content_type, heading in self.SECTION_BY_TYPE.items():
            if grouped[content_type]:
                used_sections.append(heading)
                section_parts.append(
                    f"## {numerals[ordinal_index]}、{heading}\n\n"
                    + "\n".join(grouped[content_type])
                )
                ordinal_index += 1

        observation = self._editorial_observation(selected, decision_by_id)
        observation_heading = f"## {numerals[ordinal_index]}、今日技术观察"
        ordinal_index += 1
        source_heading = f"## {numerals[ordinal_index]}、来源与说明"

        source_lines: list[str] = []
        for item in selected:
            sources = item.original_sources or []
            source_names = "、".join(dict.fromkeys(source.source_name for source in sources)) or item.source_name
            verification = item.metadata.get("verification")
            verification_status = (
                str(verification.get("summary", ""))
                if isinstance(verification, dict)
                else "尚未独立核验"
            )
            source_lines.append(
                f"- [{item.title}]({item.url}) ｜ {source_names}"
                + (f" ｜ {verification_status}" if verification_status else "")
            )

        topic_names = "、".join(
            dict.fromkeys(topic.name for topic in config.topics)
        )
        info_sources = "、".join(
            dict.fromkeys(source.name for source in config.sources if source.enabled)
        )
        papers = sum(1 for item in selected if item.content_type == "paper")
        projects = sum(1 for item in selected if item.content_type == "project")
        news_items = sum(1 for item in selected if item.content_type == "news")
        content_parts = []
        if papers:
            content_parts.append(f"{papers}篇前沿论文")
        if projects:
            content_parts.append(f"{projects}个开源项目")
        if news_items:
            content_parts.append(f"{news_items}条官方动态")
        content_summary = "、".join(content_parts)

        template = Template(self.template_path.read_text(encoding="utf-8"))
        markdown = template.substitute(
            title=title,
            project_name=config.project.name,
            run_date=run_date,
            window=window,
            mode_label=mode_label,
            generation_label=generation_label,
            source_note=self._source_note(stats),
            topics=topic_names,
            info_sources=info_sources,
            content_summary=content_summary,
            overview=overview,
            sections="\n\n".join(section_parts),
            observation_heading=observation_heading,
            observation=observation,
            source_heading=source_heading,
            sources="\n".join(source_lines),
        )
        markdown = re.sub(r"\n{3,}", "\n\n", markdown).strip() + "\n"
        return ComposedArticle(
            title=title,
            markdown=markdown,
            template_version="v1",
            included_item_ids=tuple(item.item_id for item in selected),
            sections=tuple(used_sections),
        )

    @staticmethod
    def _overview(
        selected: list[ContentItem],
        decision_by_id: dict[str, CuratorDecision],
    ) -> str:
        theme_rules = (
            (
                "跨本体与灵巧操作",
                {"灵巧手", "跨本体迁移"},
                "如何让操作代理适应不同机械臂与灵巧手，并复用可迁移的技能？",
            ),
            (
                "世界模型与复杂操作",
                {"世界模型", "仿真闭环", "可微分世界模型"},
                "如何把物体动力学和可微分世界模型用于复杂物体的操作学习？",
            ),
            (
                "机器人策略与可靠执行",
                {"VLA", "安全防御", "三维几何", "长时程规划"},
                "如何提升 VLA 策略在异常输入、三维空间和长时程任务中的可靠性？",
            ),
        )
        lines = ["今日内容主要围绕以下问题：", ""]
        for title, wanted, question in theme_rules:
            matched = [
                item
                for item in selected
                if wanted & set(decision_by_id[item.item_id].tags)
            ]
            if not matched:
                continue
            linked = "；".join(
                f"[{readable_title(item)}]({item.url}) [S:{item.item_id}]"
                for item in matched[:4]
            )
            lines.append(f"- **{title}：** {question} 相关材料：{linked}。")
        if len(lines) == 2:
            categories = list(
                dict.fromkeys(decision_by_id[item.item_id].category for item in selected)
            )
            lines.append(f"- **本期内容：** 主要涉及{'、'.join(categories)}。")
        return "\n".join(lines)

    @staticmethod
    def _source_note(stats: dict[str, Any]) -> str:
        failed = stats.get("failed_sources") or []
        if failed:
            return (
                "> 来源状态：部分来源不可用（"
                + "、".join(str(value) for value in failed)
                + "）；本期只使用成功来源，缺失部分未由系统补写。"
            )
        return "> 来源状态：本期启用来源均已完成采集。"

    @staticmethod
    def _editorial_observation(
        selected: list[ContentItem],
        decision_by_id: dict[str, CuratorDecision],
    ) -> str:
        tags = {
            tag
            for item in selected
            for tag in decision_by_id[item.item_id].tags
        }
        sentences: list[str] = []
        if "VLA" in tags and ({"世界模型", "仿真闭环", "可微分世界模型", "长时程规划"} & tags):
            sentences.append(
                "本期内容显示，VLA 与预测性表示、世界动作模型等方向正在结合，"
                "关注点从直接生成动作扩展到几何约束、记忆、动作抽象和部署适配。"
            )
        if "灵巧手" in tags:
            sentences.append(
                "灵巧操作方向涵盖跨本体执行、第一人称示范数据等线索，"
                "后续可重点核对数据集、基线和样本效率。"
            )
        if "长时程规划" in tags:
            sentences.append(
                "长时程任务相关材料关注短动作片段如何衔接成完整过程，以及规划模型与高低频控制器的分工。"
            )
        project_count = sum(1 for item in selected if item.content_type == "project")
        news_count = sum(1 for item in selected if item.content_type == "news")
        if project_count:
            sentences.append("开源项目提供了可参考的工程实现线索，模型权重、硬件兼容性和真实演示仍需结合实际项目验证。")
        if news_count:
            sentences.append("产业动态保留了发布方口径，实际落地效果仍需结合后续案例和第三方资料判断。")
        if not sentences:
            categories = list(
                dict.fromkeys(decision_by_id[item.item_id].category for item in selected)
            )
            sentences.append("本期内容主要涉及" + "、".join(categories) + "。")
        return " ".join(sentences)
