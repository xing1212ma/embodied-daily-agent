from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class StrEnum(str, Enum):
    def __str__(self) -> str:
        return self.value


class SourceStatus(StrEnum):
    OK = "ok"
    EMPTY = "empty"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    PARSE_ERROR = "parse_error"
    HTTP_ERROR = "http_error"
    DISABLED = "disabled"
    REUSED = "reused"


class RunStatus(StrEnum):
    CREATED = "CREATED"
    RUNNING = "RUNNING"
    CONTENT_READY = "CONTENT_READY"
    NO_CONTENT = "NO_CONTENT"
    FAILED = "FAILED"


class ContentState(StrEnum):
    GENERATED = "GENERATED"
    BLOCKED = "BLOCKED"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class StageStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    DEGRADED = "DEGRADED"
    FAILED = "FAILED"


class Decision(StrEnum):
    SELECT = "select"
    DEMOTE = "demote"
    FILTER = "filter"


class ContentType(StrEnum):
    PAPER = "paper"
    PROJECT = "project"
    NEWS = "news"


class AuditSeverity(StrEnum):
    BLOCKING = "blocking"
    WARNING = "warning"
    INFO = "info"


class ReviewAction(StrEnum):
    SAVE = "save"
    APPROVE = "approve"
    REJECT = "reject"


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    item_id: str
    kind: str
    locator: str
    quote: str
    url: str = ""


@dataclass(frozen=True)
class ItemSource:
    source_id: str
    source_type: str
    source_name: str
    url: str
    original_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class ContentItem:
    item_id: str
    canonical_id: str
    source_id: str
    source_type: str
    source_name: str
    content_type: str
    title: str
    description: str
    raw_excerpt: str
    url: str
    pdf_url: str = ""
    published_at: str = ""
    updated_at: str = ""
    collected_at: str = ""
    authors: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    evidence: list[Evidence] = field(default_factory=list)
    original_sources: list[ItemSource] = field(default_factory=list)


@dataclass(frozen=True)
class RawRecord:
    source_id: str
    source_type: str
    source_name: str
    content_type: str
    original_id: str = ""
    title: str = ""
    description: str = ""
    url: str = ""
    pdf_url: str = ""
    published_at: str = ""
    updated_at: str = ""
    authors: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    raw_excerpt: str = ""


@dataclass(frozen=True)
class FetchResult:
    source_id: str
    source_name: str
    status: SourceStatus
    records: tuple[RawRecord, ...] = ()
    error_code: str = ""
    error_message: str = ""
    request_urls: tuple[str, ...] = ()
    attempts: int = 1
    elapsed_ms: int = 0
    http_status: int | None = None
    retry_after: float | None = None
    fetched_at: str = ""
    response_sha256: str = ""


@dataclass(frozen=True)
class CuratorDecision:
    item_id: str
    category: str
    tags: tuple[str, ...]
    component_scores: dict[str, float]
    total_score: float
    decision: Decision
    reasons: tuple[str, ...]
    risk_flags: tuple[str, ...] = ()
    model_used: bool = False
    priority: str = ""


@dataclass(frozen=True)
class Claim:
    claim_id: str
    text_zh: str
    evidence_ids: tuple[str, ...]
    confidence_basis: str = "source_excerpt"
    quote: str = ""


@dataclass(frozen=True)
class AnalysisResult:
    item_id: str
    content_type: str
    claims: tuple[Claim, ...]
    limitations: tuple[str, ...] = ()
    missing_fields: tuple[str, ...] = ()
    model_used: bool = False
    fallback_used: bool = True
    analysis_version: str = "v1"
    evidence_level: str = "abstract_only"


@dataclass(frozen=True)
class AuditIssue:
    code: str
    severity: AuditSeverity
    message: str
    section: str = ""
    evidence_ids: tuple[str, ...] = ()
    suggested_action: str = ""


@dataclass(frozen=True)
class GateResult:
    version: int
    passed: bool
    blocking: tuple[AuditIssue, ...] = ()
    warnings: tuple[AuditIssue, ...] = ()
    model_used: bool = False
    gate_version: str = "v1"
    content_hash: str = ""

    @property
    def issues(self) -> tuple[AuditIssue, ...]:
        return self.blocking + self.warnings


@dataclass(frozen=True)
class ArticleVersion:
    article_id: str
    run_id: str
    version: int
    parent_version: int | None
    operation: str
    title: str
    markdown: str
    author: str
    created_at: str
    template_version: str = "v1"
    actor: str = "system"
    note: str = ""
    content_hash: str = ""
    state: str = ContentState.GENERATED


@dataclass(frozen=True)
class ModelResult:
    status: str
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    model: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: int = 0
    attempts: int = 1


@dataclass(frozen=True)
class RunRequest:
    run_date: str
    mode: str
    fresh_id: str = ""
    trigger_id: str = ""
    scheduled: bool = False


@dataclass(frozen=True)
class RunOutcome:
    run_id: str
    run_date: str
    mode: str
    status: str
    content_state: str = ""
    article_version: int | None = None
    reused: bool = False
    stats: dict[str, Any] = field(default_factory=dict)
    message: str = ""
    blocking_count: int = 0
    warning_count: int = 0


@dataclass(frozen=True)
class ReviewOutcome:
    run_id: str
    version: int
    state: str
    action: str
    message: str


@dataclass(frozen=True)
class ExportResult:
    run_id: str
    version: int
    markdown_path: str
    html_path: str
    digest: str


@dataclass(frozen=True)
class FullTextParagraph:
    index: int
    text: str
    page: int | None = None


@dataclass(frozen=True)
class FullTextSection:
    heading: str
    normalized_kind: str
    paragraphs: tuple[FullTextParagraph, ...]
    page_start: int | None = None
    page_end: int | None = None


@dataclass(frozen=True)
class FullTextDocument:
    item_id: str
    source_format: str
    status: str
    source_url: str
    response_sha256: str
    fetched_at: str
    parser_version: str
    sections: tuple[FullTextSection, ...]
    plain_text: str
    page_count: int | None = None
    issues: tuple[str, ...] = ()


def to_jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "__dataclass_fields__"):
        return {k: to_jsonable(v) for k, v in asdict(value).items()}
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v) for v in value]
    return value
