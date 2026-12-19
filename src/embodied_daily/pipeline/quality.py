from __future__ import annotations

import os
import re
import urllib.parse
from collections import Counter
from pathlib import Path

from ..config import AppConfig
from ..llm import ModelClient, numbers_supported
from ..models import (
    AnalysisResult,
    AuditIssue,
    AuditSeverity,
    ContentItem,
    CuratorDecision,
    Decision,
    GateResult,
)
from ..repository import content_hash


_CITATION_RE = re.compile(r"\[S:([A-Za-z0-9_-]+)\]")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_TEMPLATE_RE = re.compile(r"\$\{[^}]+\}|\{\{[^}]+\}\}")
_SCRIPT_RE = re.compile(
    r"<\s*(script|iframe|object|embed|form|style)\b",
    re.IGNORECASE,
)
_INJECTION_RE = re.compile(
    r"(ignore\s+(?:all\s+)?previous\s+instructions|忽略(?:以上|之前)指令|reveal\s+the\s+api\s+key)",
    re.IGNORECASE,
)
_NEWS_ATTRIBUTION = ("发布方", "官方", "声称", "宣称", "表示", "自述", "转述")


class QualityGate:
    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root)

    @staticmethod
    def _issue(
        code: str,
        message: str,
        *,
        section: str = "",
        blocking: bool = True,
        suggested_action: str = "",
        evidence_ids: tuple[str, ...] = (),
    ) -> AuditIssue:
        return AuditIssue(
            code=code,
            severity=AuditSeverity.BLOCKING if blocking else AuditSeverity.WARNING,
            message=message,
            section=section,
            evidence_ids=evidence_ids,
            suggested_action=suggested_action,
        )

    @staticmethod
    def _visible_text(line: str) -> str:
        text = _LINK_RE.sub(lambda match: match.group(1), line)
        text = _CITATION_RE.sub("", text)
        return text.strip()

    @staticmethod
    def _item_sections(markdown: str, items: dict[str, ContentItem]) -> list[tuple[str, str, ContentItem | None]]:
        url_to_item = {item.url: item for item in items.values()}
        pattern = re.compile(r"^### \[([^\]]+)\]\(([^)]+)\)\s*$", re.MULTILINE)
        matches = list(pattern.finditer(markdown))
        sections: list[tuple[str, str, ContentItem | None]] = []
        for index, match in enumerate(matches):
            start = match.start()
            end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
            section = markdown[start:end]
            section = section.split("\n## ", 1)[0]
            sections.append((match.group(1), section, url_to_item.get(match.group(2))))
        return sections

    def _model_review(
        self,
        *,
        title: str,
        markdown: str,
        config: AppConfig,
        model: ModelClient,
    ) -> tuple[list[AuditIssue], bool]:
        system_prompt = ModelClient.load_prompt("quality_review.md", self.project_root)
        result = model.complete_json(
            purpose="quality_review",
            system_prompt=system_prompt,
            payload={"title": title, "markdown": markdown[: config.model.max_input_chars]},
            required_fields=("issues",),
        )
        if result.status != "ok":
            return [], False
        raw_issues = result.data.get("issues", [])
        if not isinstance(raw_issues, list):
            return [], False
        issues: list[AuditIssue] = []
        for raw in raw_issues[:20]:
            if not isinstance(raw, dict):
                continue
            message = raw.get("message")
            severity = raw.get("severity")
            if not isinstance(message, str) or severity not in {"blocking", "warning"}:
                continue
            issues.append(
                AuditIssue(
                    code="MODEL_REVIEW",
                    severity=AuditSeverity(severity),
                    message=message[:500],
                    section=str(raw.get("section", ""))[:100],
                    suggested_action=str(raw.get("suggested_action", "请人工复核对应段落"))[:300],
                )
            )
        return issues, True

    def audit(
        self,
        *,
        version: int,
        title: str,
        markdown: str,
        items: list[ContentItem],
        decisions: list[CuratorDecision],
        analyses: list[AnalysisResult],
        config: AppConfig,
        model: ModelClient | None = None,
    ) -> GateResult:
        blocking: list[AuditIssue] = []
        warnings: list[AuditIssue] = []
        item_by_id = {item.item_id: item for item in items}
        selected_ids = {
            entry.item_id for entry in decisions if entry.decision == Decision.SELECT
        }
        analysis_by_id = {analysis.item_id: analysis for analysis in analyses}

        if not title.strip() or not markdown.strip():
            blocking.append(
                self._issue("EMPTY_ARTICLE", "标题或正文为空", suggested_action="补充标题和正文")
            )
        if not re.search(r"^# .+", markdown, re.MULTILINE):
            blocking.append(
                self._issue("MISSING_TITLE_HEADING", "正文缺少一级标题", suggested_action="恢复一级标题")
            )
        if _TEMPLATE_RE.search(markdown):
            blocking.append(
                self._issue("UNRESOLVED_TEMPLATE", "正文存在未替换模板变量", suggested_action="替换为实际值")
            )
        if _SCRIPT_RE.search(markdown):
            blocking.append(
                self._issue("ACTIVE_CONTENT", "正文包含脚本或嵌入标签", suggested_action="移除标签并转义为文本")
            )
        injection = _INJECTION_RE.search(markdown)
        if injection:
            blocking.append(
                self._issue(
                    "PROMPT_INJECTION_TEXT",
                    "正文包含疑似提示词注入指令",
                    suggested_action="删除外部指令文本，只保留经核实的事实",
                )
            )

        for label, target in _LINK_RE.findall(markdown):
            parsed = urllib.parse.urlsplit(target.strip())
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                blocking.append(
                    self._issue(
                        "UNSAFE_LINK",
                        f"链接“{label}”不是可解析的 HTTP(S) 地址",
                        suggested_action="恢复原始 HTTP(S) 链接",
                    )
                )
        if "]( " in markdown or re.search(r"\]\([^)]*$", markdown, re.MULTILINE):
            blocking.append(
                self._issue("BROKEN_MARKDOWN_LINK", "正文存在损坏的 Markdown 链接", suggested_action="修复链接语法")
            )

        citations = _CITATION_RE.findall(markdown)
        unknown = sorted(set(citations) - set(item_by_id))
        if unknown:
            blocking.append(
                self._issue(
                    "UNKNOWN_CITATION",
                    "正文引用了本次输入中不存在的内容标识：" + "、".join(unknown[:5]),
                    suggested_action="删除未知引用或恢复对应原始内容",
                )
            )
        source_heading_match = re.search(
            r"^## [^\n]*来源与说明[^\n]*$",
            markdown,
            re.MULTILINE,
        )
        source_split_at = source_heading_match.start() if source_heading_match else len(markdown)
        body_before_sources = markdown[:source_split_at]
        body_ids = set(_CITATION_RE.findall(body_before_sources))
        missing = sorted(selected_ids - body_ids)
        if missing:
            warnings.append(
                self._issue(
                    "MISSING_CITATION",
                    "以下入选项未在正文中保留来源标识：" + "、".join(missing[:5]),
                    blocking=False,
                    suggested_action="为每条主要内容补充来源标识",
                )
            )

        sections = self._item_sections(markdown, item_by_id)
        seen_urls: Counter[str] = Counter()
        for section_title, section_text, item in sections:
            links = _LINK_RE.findall(section_text)
            if links:
                seen_urls[links[0][1]] += 1
            if item is None:
                blocking.append(
                    self._issue(
                        "UNMAPPED_ITEM_SECTION",
                        f"章节“{section_title}”无法对应到本次输入",
                        section=section_title,
                        suggested_action="恢复为入选内容或其原始链接",
                    )
                )
                continue
            section_ids = set(_CITATION_RE.findall(section_text))
            if item.item_id not in section_ids:
                blocking.append(
                    self._issue(
                        "MISSING_SECTION_CITATION",
                        f"内容“{section_title}”缺少自身来源标识",
                        section=section_title,
                        evidence_ids=tuple(entry.evidence_id for entry in item.evidence[:2]),
                        suggested_action="补充该内容对应的来源标识",
                    )
                )
            evidence_text = " ".join(
                [
                    item.title,
                    *(entry.quote for entry in item.evidence),
                    *item.authors,
                    item.published_at,
                    item.updated_at,
                    item.collected_at,
                    str(item.metadata.get("repository_created_at", "")),
                    str(item.metadata.get("pushed_at", "")),
                    str(item.metadata),
                ]
            )
            for line in section_text.splitlines():
                visible = self._visible_text(line)
                system_visible = visible.lstrip("* ")
                if system_visible.startswith(
                    (
                        "- 原文发布时间：",
                        "原文发布时间：",
                        "- 来源记录最近更新：",
                        "- 仓库创建时间：",
                        "- 最近代码推送：",
                        "- 系统采集时间：",
                        "- 论文证据：",
                    )
                ):
                    # These values are rendered from verified metadata fields,
                    # not model claims; their source values are checked by the
                    # verification stage and displayed in the item record.
                    continue
                if visible and not numbers_supported(visible, evidence_text):
                    blocking.append(
                        self._issue(
                            "UNSUPPORTED_NUMBER",
                            f"内容“{section_title}”包含证据中找不到的数字或日期：{visible[:100]}",
                            section=section_title,
                            evidence_ids=tuple(entry.evidence_id for entry in item.evidence[:3]),
                            suggested_action="删除该数字，或补充能逐字支持的证据",
                        )
                    )
                    break
            if item.content_type == "news":
                analysis = analysis_by_id.get(item.item_id)
                if analysis and analysis.claims and not any(
                    term in section_text for term in _NEWS_ATTRIBUTION
                ):
                    blocking.append(
                        self._issue(
                            "UNATTRIBUTED_NEWS",
                            f"官方动态“{section_title}”没有保留发布方归因",
                            section=section_title,
                            suggested_action="明确标注发布方声称或表示，避免写成独立验证结论",
                        )
                    )

        duplicated = [url for url, count in seen_urls.items() if count > 1]
        if duplicated:
            blocking.append(
                self._issue(
                    "DUPLICATE_ITEM",
                    "同一原始链接在主要内容中出现多次",
                    suggested_action="保留一条内容并合并来源证据",
                )
            )

        abstract = markdown[source_split_at + len(source_heading_match.group(0)) :] if source_heading_match else ""
        active_invisible = _INJECTION_RE.search(abstract)
        if active_invisible:
            warnings.append(
                self._issue(
                    "SOURCE_NOTE_INJECTION_TEXT",
                    "来源说明含指令注入特征文本",
                    blocking=False,
                    suggested_action="确认其仅作为隔离的原始证据",
                )
            )

        secret_names = [config.model.api_key_env, "EMBODIED_DAILY_GITHUB_TOKEN"]
        secrets = [os.environ.get(name, "") for name in secret_names]
        for source in config.sources:
            token_env = source.options.get("token_env")
            if isinstance(token_env, str):
                secrets.append(os.environ.get(token_env, ""))
        for secret in secrets:
            if len(secret) >= 4 and secret in markdown:
                blocking.append(
                    self._issue(
                        "SECRET_LEAK",
                        "正文包含环境中的访问密钥",
                        suggested_action="立即删除密钥并轮换，不要放入审核文本",
                    )
                )
                break

        model_used = False
        if model is not None and config.model.enabled:
            model_issues, model_used = self._model_review(
                title=title,
                markdown=markdown,
                config=config,
                model=model,
            )
            for issue in model_issues:
                if issue.severity == AuditSeverity.BLOCKING:
                    blocking.append(issue)
                else:
                    warnings.append(issue)

        blocking = list(dict.fromkeys(blocking))
        warnings = list(dict.fromkeys(warnings))
        return GateResult(
            version=version,
            passed=not blocking,
            blocking=tuple(blocking),
            warnings=tuple(warnings),
            model_used=model_used,
            gate_version="v1",
            content_hash=content_hash(title, markdown),
        )
