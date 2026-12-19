from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ConfigError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = tuple(errors)
        super().__init__("；".join(errors))


@dataclass(frozen=True)
class ProjectConfig:
    name: str
    default_author: str
    audience: str
    timezone: str


@dataclass(frozen=True)
class RunConfig:
    mode: str
    time_window_hours: int
    max_items: int
    max_per_category: int
    max_papers: int


@dataclass(frozen=True)
class TopicConfig:
    name: str
    keywords: tuple[str, ...]
    category: str
    weight: float = 1.0


@dataclass(frozen=True)
class ScoringConfig:
    weights: dict[str, float]
    minimum_score: float
    near_duplicate_ratio: float
    deep_count: int


@dataclass(frozen=True)
class SourceSpec:
    id: str
    type: str
    name: str
    enabled: bool
    reliability: float
    max_results: int
    query: str = ""
    url: str = ""
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ModelConfig:
    enabled: bool
    base_url_env: str
    api_key_env: str
    model_env: str
    timeout_seconds: float
    max_calls: int
    max_input_chars: int
    max_output_tokens: int
    temperature: float


@dataclass(frozen=True)
class ScheduleConfig:
    daily_at: str


@dataclass(frozen=True)
class ServerConfig:
    host: str
    port: int


@dataclass(frozen=True)
class StorageConfig:
    database_path: Path
    export_dir: Path
    fixture_dir: Path


@dataclass(frozen=True)
class FullTextConfig:
    enabled: bool
    html_first: bool
    pdf_fallback: bool
    max_html_bytes: int
    max_pdf_bytes: int
    max_characters: int
    max_pages: int
    min_html_characters: int
    timeout_seconds: int
    max_workers: int
    max_deep_analysis: int


@dataclass(frozen=True)
class EmailConfig:
    enabled: bool
    smtp_host: str
    smtp_port: int
    use_ssl: bool
    username: str
    password_env: str
    sender: str
    recipients: tuple[str, ...]
    subject_prefix: str = ""


@dataclass(frozen=True)
class FeishuConfig:
    enabled: bool
    webhook_env: str
    secret_env: str
    msg_type: str = "text"  # text 或 post


@dataclass(frozen=True)
class NotifyConfig:
    enabled: bool
    email: EmailConfig
    feishu: FeishuConfig


@dataclass(frozen=True)
class AppConfig:
    project: ProjectConfig
    run: RunConfig
    topics: tuple[TopicConfig, ...]
    scoring: ScoringConfig
    sources: tuple[SourceSpec, ...]
    model: ModelConfig
    schedule: ScheduleConfig
    server: ServerConfig
    storage: StorageConfig
    fulltext: FullTextConfig
    notify: NotifyConfig
    source_path: Path
    raw: dict[str, Any]
    config_hash: str


_TOP_FIELDS = {
    "project",
    "run",
    "topics",
    "scoring",
    "sources",
    "model",
    "schedule",
    "server",
    "storage",
    "fulltext",
    "notify",
}
_WEIGHT_KEYS = {"relevance", "technical", "completeness", "recency", "reliability"}
_SOURCE_TYPES = {"arxiv", "github", "rss", "fixture"}


def _as_object(value: Any, path: str, errors: list[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        errors.append(f"{path} 必须是对象")
        return {}
    return value


def _required_str(obj: dict[str, Any], key: str, path: str, errors: list[str]) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{path}.{key} 必须是非空字符串")
        return ""
    return value.strip()


def _number(
    value: Any,
    path: str,
    errors: list[str],
    minimum: float,
    maximum: float,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(f"{path} 必须是数字")
        return minimum
    if not minimum <= float(value) <= maximum:
        errors.append(f"{path} 必须在 {minimum} 到 {maximum} 之间")
        return minimum
    return float(value)


def _resolve_path(value: str, base_dir: Path) -> Path:
    candidate = Path(value).expanduser()
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    return candidate.resolve()


def _parse_notify(raw: dict[str, Any], errors: list[str]) -> NotifyConfig:
    notify_raw = _as_object(raw.get("notify", {}), "notify", errors)
    enabled = notify_raw.get("enabled", False)
    if not isinstance(enabled, bool):
        errors.append("notify.enabled 必须是布尔值")
        enabled = False

    email_raw = _as_object(notify_raw.get("email", {}), "notify.email", errors)
    email_enabled = email_raw.get("enabled", False)
    if not isinstance(email_enabled, bool):
        errors.append("notify.email.enabled 必须是布尔值")
        email_enabled = False

    smtp_host = str(email_raw.get("smtp_host", "")).strip()
    if email_enabled and not smtp_host:
        errors.append("notify.email.smtp_host 在启用邮件推送时必填")

    smtp_port = email_raw.get("smtp_port", 465)
    if isinstance(smtp_port, bool) or not isinstance(smtp_port, int) or not 1 <= smtp_port <= 65535:
        errors.append("notify.email.smtp_port 必须是 1 到 65535 的整数")
        smtp_port = 465

    use_ssl = email_raw.get("use_ssl", True)
    if not isinstance(use_ssl, bool):
        errors.append("notify.email.use_ssl 必须是布尔值")
        use_ssl = True

    username = str(email_raw.get("username", "")).strip()
    if email_enabled and not username:
        errors.append("notify.email.username 在启用邮件推送时必填")

    password_env = str(email_raw.get("password_env", "EMBODIED_DAILY_SMTP_PASSWORD")).strip()
    sender = str(email_raw.get("sender", username)).strip()
    recipients_raw = email_raw.get("recipients", [])
    if isinstance(recipients_raw, str):
        recipients_raw = [r.strip() for r in recipients_raw.split(",") if r.strip()]
    if not isinstance(recipients_raw, list) or not all(isinstance(r, str) and r.strip() for r in recipients_raw):
        errors.append("notify.email.recipients 必须是字符串数组")
        recipients_raw = []
    if email_enabled and not recipients_raw:
        errors.append("notify.email.recipients 在启用邮件推送时不能为空")

    email = EmailConfig(
        enabled=email_enabled,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        use_ssl=use_ssl,
        username=username,
        password_env=password_env,
        sender=sender or username,
        recipients=tuple(r.strip() for r in recipients_raw),
        subject_prefix=str(email_raw.get("subject_prefix", "")).strip(),
    )

    feishu_raw = _as_object(notify_raw.get("feishu", {}), "notify.feishu", errors)
    feishu_enabled = feishu_raw.get("enabled", False)
    if not isinstance(feishu_enabled, bool):
        errors.append("notify.feishu.enabled 必须是布尔值")
        feishu_enabled = False

    webhook_env = str(feishu_raw.get("webhook_env", "EMBODIED_DAILY_FEISHU_WEBHOOK")).strip()
    secret_env = str(feishu_raw.get("secret_env", "EMBODIED_DAILY_FEISHU_SECRET")).strip()
    msg_type = str(feishu_raw.get("msg_type", "text")).strip()
    if msg_type not in {"text", "post"}:
        errors.append("notify.feishu.msg_type 只能是 text 或 post")
        msg_type = "text"

    feishu = FeishuConfig(
        enabled=feishu_enabled,
        webhook_env=webhook_env,
        secret_env=secret_env,
        msg_type=msg_type,
    )

    return NotifyConfig(enabled=enabled, email=email, feishu=feishu)


def load_config(path: str | Path) -> AppConfig:
    source_path = Path(path).expanduser().resolve()
    errors: list[str] = []
    if not source_path.is_file():
        raise ConfigError([f"配置文件不存在: {source_path}"])
    try:
        raw = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigError([f"无法解析配置文件: {exc}"]) from exc
    raw = _as_object(raw, "config", errors)
    unknown = sorted(set(raw) - _TOP_FIELDS)
    if unknown:
        errors.append(f"未知顶层字段: {', '.join(unknown)}")

    project_raw = _as_object(raw.get("project", {}), "project", errors)
    run_raw = _as_object(raw.get("run", {}), "run", errors)
    scoring_raw = _as_object(raw.get("scoring", {}), "scoring", errors)
    model_raw = _as_object(raw.get("model", {}), "model", errors)
    schedule_raw = _as_object(raw.get("schedule", {}), "schedule", errors)
    server_raw = _as_object(raw.get("server", {}), "server", errors)
    storage_raw = _as_object(raw.get("storage", {}), "storage", errors)

    timezone_name = _required_str(project_raw, "timezone", "project", errors)
    if timezone_name:
        try:
            ZoneInfo(timezone_name)
        except ZoneInfoNotFoundError:
            errors.append(f"project.timezone 不是可用时区: {timezone_name}")

    project = ProjectConfig(
        name=_required_str(project_raw, "name", "project", errors),
        default_author=_required_str(project_raw, "default_author", "project", errors),
        audience=_required_str(project_raw, "audience", "project", errors),
        timezone=timezone_name,
    )

    mode = _required_str(run_raw, "mode", "run", errors)
    if mode and mode not in {"live", "fixture"}:
        errors.append("run.mode 只能是 live 或 fixture")
    time_window = run_raw.get("time_window_hours")
    if isinstance(time_window, bool) or not isinstance(time_window, int) or time_window <= 0:
        errors.append("run.time_window_hours 必须是正整数")
        time_window = 24
    max_items = run_raw.get("max_items", 10)
    max_per_category = run_raw.get("max_per_category", 4)
    max_papers = run_raw.get("max_papers", 1)
    for value, label in (
        (max_items, "run.max_items"),
        (max_per_category, "run.max_per_category"),
        (max_papers, "run.max_papers"),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            errors.append(f"{label} 必须是正整数")
    run = RunConfig(mode, time_window, int(max_items), int(max_per_category), int(max_papers))

    topics: list[TopicConfig] = []
    topics_raw = raw.get("topics", [])
    if not isinstance(topics_raw, list) or not topics_raw:
        errors.append("topics 必须是非空数组")
        topics_raw = []
    for index, item in enumerate(topics_raw):
        topic_raw = _as_object(item, f"topics[{index}]", errors)
        name = _required_str(topic_raw, "name", f"topics[{index}]", errors)
        category = _required_str(topic_raw, "category", f"topics[{index}]", errors)
        keywords_raw = topic_raw.get("keywords", [])
        if not isinstance(keywords_raw, list) or not keywords_raw or not all(
            isinstance(k, str) and k.strip() for k in keywords_raw
        ):
            errors.append(f"topics[{index}].keywords 必须是非空字符串数组")
            keywords_raw = []
        weight = _number(topic_raw.get("weight", 1.0), f"topics[{index}].weight", errors, 0.1, 3)
        topics.append(
            TopicConfig(
                name=name,
                keywords=tuple(k.strip() for k in keywords_raw),
                category=category,
                weight=weight,
            )
        )

    weights_raw = _as_object(scoring_raw.get("weights", {}), "scoring.weights", errors)
    weights: dict[str, float] = {}
    for key in _WEIGHT_KEYS:
        weights[key] = _number(weights_raw.get(key, 0), f"scoring.weights.{key}", errors, 0, 1)
    if weights and abs(sum(weights.values()) - 1.0) > 0.001:
        errors.append("scoring.weights 各项之和必须为 1")
    scoring = ScoringConfig(
        weights=weights,
        minimum_score=_number(scoring_raw.get("minimum_score", 0.35), "scoring.minimum_score", errors, 0, 1),
        near_duplicate_ratio=_number(
            scoring_raw.get("near_duplicate_ratio", 0.9),
            "scoring.near_duplicate_ratio",
            errors,
            0.5,
            1,
        ),
        deep_count=int(_number(scoring_raw.get("deep_count", 2), "scoring.deep_count", errors, 1, 20)),
    )

    sources: list[SourceSpec] = []
    seen_ids: set[str] = set()
    sources_raw = raw.get("sources", [])
    if not isinstance(sources_raw, list) or not sources_raw:
        errors.append("sources 必须是非空数组")
        sources_raw = []
    for index, item in enumerate(sources_raw):
        source_raw = _as_object(item, f"sources[{index}]", errors)
        prefix = f"sources[{index}]"
        source_id = _required_str(source_raw, "id", prefix, errors)
        source_type = _required_str(source_raw, "type", prefix, errors)
        if source_id and source_id in seen_ids:
            errors.append(f"{prefix}.id 重复: {source_id}")
        seen_ids.add(source_id)
        if source_type and source_type not in _SOURCE_TYPES:
            errors.append(f"{prefix}.type 不受支持: {source_type}")
        if source_type == "github" and not source_raw.get("query"):
            errors.append(f"{prefix}.query 对 github 来源是必填项")
        if source_type == "rss" and not source_raw.get("url"):
            errors.append(f"{prefix}.url 对 rss 来源是必填项")
        reliability = _number(source_raw.get("reliability", 0.8), f"{prefix}.reliability", errors, 0, 1)
        max_results = source_raw.get("max_results", 5)
        if isinstance(max_results, bool) or not isinstance(max_results, int) or not 1 <= max_results <= 50:
            errors.append(f"{prefix}.max_results 必须是 1 到 50 的整数")
            max_results = 5
        enabled = source_raw.get("enabled", True)
        if not isinstance(enabled, bool):
            errors.append(f"{prefix}.enabled 必须是布尔值")
            enabled = True
        options = source_raw.get("options", {})
        if not isinstance(options, dict):
            errors.append(f"{prefix}.options 必须是对象")
            options = {}
        sources.append(
            SourceSpec(
                id=source_id,
                type=source_type,
                name=_required_str(source_raw, "name", prefix, errors),
                enabled=enabled,
                reliability=reliability,
                max_results=max_results,
                query=str(source_raw.get("query", "")).strip(),
                url=str(source_raw.get("url", "")).strip(),
                options=dict(options),
            )
        )
    if sources and not any(s.enabled for s in sources):
        errors.append("至少一个 sources 项目必须启用")

    model = ModelConfig(
        enabled=bool(model_raw.get("enabled", False)),
        base_url_env=str(model_raw.get("base_url_env", "EMBODIED_DAILY_LLM_BASE_URL")),
        api_key_env=str(model_raw.get("api_key_env", "EMBODIED_DAILY_LLM_API_KEY")),
        model_env=str(model_raw.get("model_env", "EMBODIED_DAILY_LLM_MODEL")),
        timeout_seconds=float(_number(model_raw.get("timeout_seconds", 30), "model.timeout_seconds", errors, 1, 180)),
        max_calls=int(_number(model_raw.get("max_calls", 12), "model.max_calls", errors, 0, 100)),
        max_input_chars=int(
            _number(model_raw.get("max_input_chars", 12000), "model.max_input_chars", errors, 500, 200000)
        ),
        max_output_tokens=int(
            _number(model_raw.get("max_output_tokens", 1800), "model.max_output_tokens", errors, 100, 12000)
        ),
        temperature=_number(model_raw.get("temperature", 0), "model.temperature", errors, 0, 1),
    )
    daily_at = _required_str(schedule_raw, "daily_at", "schedule", errors)
    try:
        hour_text, minute_text = daily_at.split(":", 1)
        hour, minute = int(hour_text), int(minute_text)
        if not 0 <= hour <= 23 or not 0 <= minute <= 59:
            raise ValueError
    except (ValueError, AttributeError):
        errors.append("schedule.daily_at 必须使用 HH:MM 的 24 小时格式")
    schedule = ScheduleConfig(daily_at=daily_at)

    host = _required_str(server_raw, "host", "server", errors)
    port = server_raw.get("port", 8765)
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        errors.append("server.port 必须是 1 到 65535 的整数")
        port = 8765
    server = ServerConfig(host, port)

    base_dir = Path.cwd().resolve()
    database_path = _resolve_path(
        str(storage_raw.get("database_path", "data/embodied_daily.sqlite3")),
        base_dir,
    )
    export_dir = _resolve_path(str(storage_raw.get("export_dir", "exports")), base_dir)
    fixture_dir = _resolve_path(str(storage_raw.get("fixture_dir", "fixtures/sources")), base_dir)
    for label, candidate in (
        ("storage.database_path", database_path),
        ("storage.export_dir", export_dir),
        ("storage.fixture_dir", fixture_dir),
    ):
        if ".." in Path(str(storage_raw.get(label.split(".", 1)[1], ""))).parts:
            errors.append(f"{label} 不得包含向上跳转的 .. 路径")
    storage = StorageConfig(database_path, export_dir, fixture_dir)

    fulltext_raw = _as_object(raw.get("fulltext", {}), "fulltext", errors)
    fulltext_bools: dict[str, bool] = {}
    for key, default in (
        ("enabled", True),
        ("html_first", True),
        ("pdf_fallback", True),
    ):
        value = fulltext_raw.get(key, default)
        if not isinstance(value, bool):
            errors.append(f"fulltext.{key} 必须是布尔值")
            value = default
        fulltext_bools[key] = value
    fulltext = FullTextConfig(
        enabled=fulltext_bools["enabled"],
        html_first=fulltext_bools["html_first"],
        pdf_fallback=fulltext_bools["pdf_fallback"],
        max_html_bytes=int(
            _number(fulltext_raw.get("max_html_bytes", 5_000_000), "fulltext.max_html_bytes", errors, 50_000, 30_000_000)
        ),
        max_pdf_bytes=int(
            _number(fulltext_raw.get("max_pdf_bytes", 25_000_000), "fulltext.max_pdf_bytes", errors, 50_000, 100_000_000)
        ),
        max_characters=int(
            _number(fulltext_raw.get("max_characters", 300_000), "fulltext.max_characters", errors, 10_000, 2_000_000)
        ),
        max_pages=int(
            _number(fulltext_raw.get("max_pages", 200), "fulltext.max_pages", errors, 1, 1000)
        ),
        min_html_characters=int(
            _number(
                fulltext_raw.get("min_html_characters", 2_000),
                "fulltext.min_html_characters",
                errors,
                500,
                100_000,
            )
        ),
        timeout_seconds=int(
            _number(fulltext_raw.get("timeout_seconds", 30), "fulltext.timeout_seconds", errors, 5, 180)
        ),
        max_workers=int(
            _number(fulltext_raw.get("max_workers", 3), "fulltext.max_workers", errors, 1, 8)
        ),
        max_deep_analysis=int(
            _number(
                fulltext_raw.get("max_deep_analysis", 2),
                "fulltext.max_deep_analysis",
                errors,
                1,
                10,
            )
        ),
    )

    notify = _parse_notify(raw, errors)

    if errors:
        raise ConfigError(errors)

    canonical_raw = dict(raw)
    canonical = json.dumps(canonical_raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return AppConfig(
        project=project,
        run=run,
        topics=tuple(topics),
        scoring=scoring,
        sources=tuple(sources),
        model=model,
        schedule=schedule,
        server=server,
        storage=storage,
        fulltext=fulltext,
        notify=notify,
        source_path=source_path,
        raw=canonical_raw,
        config_hash=digest,
    )