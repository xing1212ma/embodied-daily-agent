from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

from .clock import Clock, SystemClock, to_utc_iso
from .models import (
    AnalysisResult,
    ArticleVersion,
    AuditIssue,
    AuditSeverity,
    Claim,
    ContentItem,
    ContentState,
    CuratorDecision,
    Decision,
    Evidence,
    FetchResult,
    FullTextDocument,
    FullTextParagraph,
    FullTextSection,
    GateResult,
    ItemSource,
    ReviewAction,
    RunStatus,
    SourceStatus,
    StageStatus,
    to_jsonable,
)


class RepositoryError(RuntimeError):
    pass


class VersionConflict(RepositoryError):
    pass


class ReviewConflict(RepositoryError):
    pass


SCHEMA_VERSION = "1"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    run_date TEXT NOT NULL,
    mode TEXT NOT NULL,
    trigger_key TEXT NOT NULL UNIQUE,
    config_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    stats_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT NOT NULL DEFAULT '',
    scheduled INTEGER NOT NULL DEFAULT 0,
    lease_owner TEXT,
    lease_until TEXT
);

CREATE TABLE IF NOT EXISTS stages (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    input_hash TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    error_message TEXT NOT NULL DEFAULT '',
    started_at TEXT,
    finished_at TEXT,
    lease_until TEXT,
    PRIMARY KEY (run_id, name)
);

CREATE TABLE IF NOT EXISTS source_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    status TEXT NOT NULL,
    error_code TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    request_urls_json TEXT NOT NULL DEFAULT '[]',
    record_count INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 1,
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    http_status INTEGER,
    retry_after REAL,
    fetched_at TEXT NOT NULL DEFAULT '',
    response_sha256 TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_source_attempt_run ON source_attempts(run_id);

CREATE TABLE IF NOT EXISTS items (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    canonical_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    content_type TEXT NOT NULL,
    url TEXT NOT NULL,
    published_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL,
    PRIMARY KEY (run_id, item_id)
);

CREATE TABLE IF NOT EXISTS item_sources (
    run_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    source_index INTEGER NOT NULL,
    source_id TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_name TEXT NOT NULL,
    url TEXT NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (run_id, item_id, source_index),
    FOREIGN KEY (run_id, item_id) REFERENCES items(run_id, item_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evidence (
    run_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    locator TEXT NOT NULL,
    quote TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (run_id, item_id, evidence_id),
    FOREIGN KEY (run_id, item_id) REFERENCES items(run_id, item_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS decisions (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    category TEXT NOT NULL,
    total_score REAL NOT NULL,
    decision TEXT NOT NULL,
    data_json TEXT NOT NULL,
    PRIMARY KEY (run_id, item_id),
    FOREIGN KEY (run_id, item_id) REFERENCES items(run_id, item_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS analyses (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    analysis_version TEXT NOT NULL,
    data_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, item_id, analysis_version)
);

CREATE TABLE IF NOT EXISTS fulltext_documents (
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    item_id TEXT NOT NULL,
    source_format TEXT NOT NULL,
    status TEXT NOT NULL,
    source_url TEXT NOT NULL,
    response_sha256 TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL,
    parser_version TEXT NOT NULL DEFAULT '',
    page_count INTEGER,
    sections_json TEXT NOT NULL,
    plain_text TEXT NOT NULL,
    issues_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (run_id, item_id),
    FOREIGN KEY (run_id, item_id) REFERENCES items(run_id, item_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS article_versions (
    article_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    parent_version INTEGER,
    operation TEXT NOT NULL,
    title TEXT NOT NULL,
    markdown TEXT NOT NULL,
    author TEXT NOT NULL,
    template_version TEXT NOT NULL,
    actor TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (run_id, version)
);

CREATE TABLE IF NOT EXISTS audits (
    run_id TEXT NOT NULL,
    article_version INTEGER NOT NULL,
    audit_kind TEXT NOT NULL,
    gate_version TEXT NOT NULL,
    passed INTEGER NOT NULL,
    blocking_json TEXT NOT NULL,
    warnings_json TEXT NOT NULL,
    model_used INTEGER NOT NULL DEFAULT 0,
    content_hash TEXT NOT NULL,
    audited_at TEXT NOT NULL,
    PRIMARY KEY (run_id, article_version, audit_kind),
    FOREIGN KEY (run_id, article_version) REFERENCES article_versions(run_id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS reviews (
    review_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    article_version INTEGER NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY (run_id, article_version) REFERENCES article_versions(run_id, version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    article_version INTEGER,
    event_type TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
"""


def content_hash(title: str, markdown: str) -> str:
    return hashlib.sha256((title + "\0" + markdown).encode("utf-8")).hexdigest()


class Repository:
    def __init__(self, database_path: str | Path, clock: Clock | None = None):
        self.database_path = Path(database_path).expanduser().resolve()
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or SystemClock()
        self._schema_lock = threading.Lock()
        self.initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(
            self.database_path,
            timeout=5.0,
            isolation_level=None,
            check_same_thread=False,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def initialize(self) -> None:
        with self._schema_lock:
            connection = self._connect()
            try:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.executescript(SCHEMA_SQL)
                run_columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(runs)").fetchall()
                }
                if "lease_owner" not in run_columns:
                    connection.execute("ALTER TABLE runs ADD COLUMN lease_owner TEXT")
                if "lease_until" not in run_columns:
                    connection.execute("ALTER TABLE runs ADD COLUMN lease_until TEXT")
                attempt_columns = {
                    row["name"] for row in connection.execute("PRAGMA table_info(source_attempts)").fetchall()
                }
                if "fetched_at" not in attempt_columns:
                    connection.execute("ALTER TABLE source_attempts ADD COLUMN fetched_at TEXT NOT NULL DEFAULT ''")
                if "response_sha256" not in attempt_columns:
                    connection.execute("ALTER TABLE source_attempts ADD COLUMN response_sha256 TEXT NOT NULL DEFAULT ''")
                connection.execute(
                    "INSERT OR IGNORE INTO metadata(key, value) VALUES('schema_version', ?)",
                    (SCHEMA_VERSION,),
                )
            finally:
                connection.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _now(self) -> str:
        return to_utc_iso(self.clock.now_utc())

    def create_or_get_run(
        self,
        *,
        run_id: str,
        run_date: str,
        mode: str,
        trigger_key: str,
        config_hash: str,
        scheduled: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        now = self._now()
        with self.transaction() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO runs
                (run_id, run_date, mode, trigger_key, config_hash, status, started_at, scheduled)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    run_date,
                    mode,
                    trigger_key,
                    config_hash,
                    RunStatus.CREATED.value,
                    now,
                    int(scheduled),
                ),
            )
            created = cursor.rowcount == 1
            row = connection.execute("SELECT * FROM runs WHERE trigger_key = ?", (trigger_key,)).fetchone()
        return self._run_row(row), created

    @staticmethod
    def _run_row(row: sqlite3.Row) -> dict[str, Any]:
        result = dict(row)
        result["stats"] = json.loads(result.pop("stats_json") or "{}")
        result["scheduled"] = bool(result["scheduled"])
        return result

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        connection = self._connect()
        try:
            row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            return self._run_row(row) if row else None
        finally:
            connection.close()

    def get_run_by_trigger(self, trigger_key: str) -> dict[str, Any] | None:
        connection = self._connect()
        try:
            row = connection.execute("SELECT * FROM runs WHERE trigger_key = ?", (trigger_key,)).fetchone()
            return self._run_row(row) if row else None
        finally:
            connection.close()

    def list_runs(self, limit: int = 50, status: str | None = None) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            if status:
                rows = connection.execute(
                    "SELECT * FROM runs WHERE status = ? ORDER BY started_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._run_row(row) for row in rows]
        finally:
            connection.close()

    def update_run(
        self,
        run_id: str,
        *,
        status: str | None = None,
        stats: dict[str, Any] | None = None,
        error_message: str | None = None,
        finished: bool = False,
    ) -> None:
        assignments = []
        values: list[Any] = []
        if status is not None:
            assignments.append("status = ?")
            values.append(status)
        if stats is not None:
            assignments.append("stats_json = ?")
            values.append(json.dumps(stats, ensure_ascii=False, sort_keys=True))
        if error_message is not None:
            assignments.append("error_message = ?")
            values.append(error_message[:2000])
        if finished:
            assignments.append("finished_at = ?")
            values.append(self._now())
            assignments.append("lease_owner = NULL")
            assignments.append("lease_until = NULL")
        if not assignments:
            return
        values.append(run_id)
        with self.transaction() as connection:
            cursor = connection.execute(
                f"UPDATE runs SET {', '.join(assignments)} WHERE run_id = ?",
                values,
            )
            if cursor.rowcount != 1:
                raise RepositoryError("任务不存在")

    def claim_run(self, run_id: str, owner: str, lease_seconds: int = 900) -> bool:
        now = self.clock.now_utc()
        now_text = to_utc_iso(now)
        lease_text = to_utc_iso(now + timedelta(seconds=lease_seconds))
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT status, lease_owner, lease_until FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if not row:
                raise RepositoryError("任务不存在")
            if row["status"] in {RunStatus.CONTENT_READY.value, RunStatus.NO_CONTENT.value}:
                return False
            if row["status"] == RunStatus.RUNNING.value and row["lease_until"]:
                try:
                    from .clock import parse_iso_datetime

                    lease_until = parse_iso_datetime(row["lease_until"])
                except ValueError:
                    lease_until = now
                if lease_until > now and row["lease_owner"] != owner:
                    return False
            connection.execute(
                """
                UPDATE runs
                SET status = ?, lease_owner = ?, lease_until = ?
                WHERE run_id = ?
                """,
                (RunStatus.RUNNING.value, owner, lease_text, run_id),
            )
            return True

    def get_stage(self, run_id: str, name: str) -> dict[str, Any] | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM stages WHERE run_id = ? AND name = ?",
                (run_id, name),
            ).fetchone()
            if not row:
                return None
            result = dict(row)
            result["result"] = json.loads(result.pop("result_json") or "{}")
            return result
        finally:
            connection.close()

    def save_stage(
        self,
        run_id: str,
        name: str,
        *,
        status: str,
        result: dict[str, Any],
        input_hash: str = "",
        attempts: int = 1,
        error_message: str = "",
    ) -> None:
        now = self._now()
        with self.transaction() as connection:
            existing = connection.execute(
                "SELECT started_at FROM stages WHERE run_id = ? AND name = ?",
                (run_id, name),
            ).fetchone()
            started_at = existing["started_at"] if existing and existing["started_at"] else now
            finished_at = now if status in {
                StageStatus.COMPLETED.value,
                StageStatus.DEGRADED.value,
                StageStatus.FAILED.value,
            } else None
            connection.execute(
                """
                INSERT INTO stages
                (run_id, name, status, attempts, input_hash, result_json, error_message, started_at, finished_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, name) DO UPDATE SET
                    status=excluded.status,
                    attempts=excluded.attempts,
                    input_hash=excluded.input_hash,
                    result_json=excluded.result_json,
                    error_message=excluded.error_message,
                    finished_at=excluded.finished_at
                """,
                (
                    run_id,
                    name,
                    str(status),
                    attempts,
                    input_hash,
                    json.dumps(result, ensure_ascii=False, sort_keys=True),
                    error_message[:2000],
                    started_at,
                    finished_at,
                ),
            )

    def save_source_attempt(self, run_id: str, result: FetchResult) -> None:
        with self.transaction() as connection:
            connection.execute(
                """
                INSERT INTO source_attempts
                (run_id, source_id, source_name, status, error_code, error_message,
                 request_urls_json, record_count, attempts, elapsed_ms, http_status, retry_after,
                 fetched_at, response_sha256, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    result.source_id,
                    result.source_name,
                    result.status.value,
                    result.error_code,
                    result.error_message[:500],
                    json.dumps(result.request_urls, ensure_ascii=False),
                    len(result.records),
                    result.attempts,
                    result.elapsed_ms,
                    result.http_status,
                    result.retry_after,
                    result.fetched_at,
                    result.response_sha256,
                    self._now(),
                ),
            )

    def list_source_attempts(self, run_id: str) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM source_attempts WHERE run_id = ? ORDER BY id",
                (run_id,),
            ).fetchall()
            result = []
            for row in rows:
                entry = dict(row)
                entry["request_urls"] = json.loads(entry.pop("request_urls_json") or "[]")
                result.append(entry)
            return result
        finally:
            connection.close()

    def save_items(self, run_id: str, items: list[ContentItem]) -> None:
        with self.transaction() as connection:
            for item in items:
                connection.execute(
                    """
                    INSERT INTO items
                    (run_id, item_id, canonical_id, source_id, content_type, url, published_at, updated_at, data_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, item_id) DO UPDATE SET
                        canonical_id=excluded.canonical_id,
                        source_id=excluded.source_id,
                        content_type=excluded.content_type,
                        url=excluded.url,
                        published_at=excluded.published_at,
                        updated_at=excluded.updated_at,
                        data_json=excluded.data_json
                    """,
                    (
                        run_id,
                        item.item_id,
                        item.canonical_id,
                        item.source_id,
                        item.content_type,
                        item.url,
                        item.published_at,
                        item.updated_at,
                        json.dumps(to_jsonable(item), ensure_ascii=False, sort_keys=True),
                    ),
                )
                connection.execute(
                    "DELETE FROM item_sources WHERE run_id = ? AND item_id = ?",
                    (run_id, item.item_id),
                )
                for index, source in enumerate(item.original_sources):
                    connection.execute(
                        """
                        INSERT INTO item_sources
                        (run_id, item_id, source_index, source_id, source_type, source_name, url, data_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            item.item_id,
                            index,
                            source.source_id,
                            source.source_type,
                            source.source_name,
                            source.url,
                            json.dumps(to_jsonable(source), ensure_ascii=False, sort_keys=True),
                        ),
                    )
                connection.execute(
                    "DELETE FROM evidence WHERE run_id = ? AND item_id = ?",
                    (run_id, item.item_id),
                )
                for evidence in item.evidence:
                    connection.execute(
                        """
                        INSERT INTO evidence
                        (run_id, item_id, evidence_id, kind, locator, quote, url)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            item.item_id,
                            evidence.evidence_id,
                            evidence.kind,
                            evidence.locator,
                            evidence.quote,
                            evidence.url,
                        ),
                    )

    def load_items(self, run_id: str) -> list[ContentItem]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM items WHERE run_id = ? ORDER BY item_id",
                (run_id,),
            ).fetchall()
            items: list[ContentItem] = []
            for row in rows:
                data = json.loads(row["data_json"])
                item_id = row["item_id"]
                sources = []
                for source_row in connection.execute(
                    "SELECT * FROM item_sources WHERE run_id = ? AND item_id = ? ORDER BY source_index",
                    (run_id, item_id),
                ):
                    source_data = json.loads(source_row["data_json"])
                    sources.append(
                        ItemSource(
                            source_id=source_data["source_id"],
                            source_type=source_data["source_type"],
                            source_name=source_data["source_name"],
                            url=source_data["url"],
                            original_id=source_data.get("original_id", ""),
                            raw=source_data.get("raw", {}),
                        )
                    )
                evidence = [
                    Evidence(
                        evidence_id=entry["evidence_id"],
                        item_id=item_id,
                        kind=entry["kind"],
                        locator=entry["locator"],
                        quote=entry["quote"],
                        url=entry["url"],
                    )
                    for entry in connection.execute(
                        "SELECT * FROM evidence WHERE run_id = ? AND item_id = ? ORDER BY evidence_id",
                        (run_id, item_id),
                    )
                ]
                items.append(
                    ContentItem(
                        item_id=data["item_id"],
                        canonical_id=data["canonical_id"],
                        source_id=data["source_id"],
                        source_type=data["source_type"],
                        source_name=data["source_name"],
                        content_type=data["content_type"],
                        title=data["title"],
                        description=data["description"],
                        raw_excerpt=data["raw_excerpt"],
                        url=data["url"],
                        pdf_url=data.get("pdf_url", ""),
                        published_at=data.get("published_at", ""),
                        updated_at=data.get("updated_at", ""),
                        collected_at=data.get("collected_at", ""),
                        authors=list(data.get("authors", [])),
                        tags=list(data.get("tags", [])),
                        metadata=dict(data.get("metadata", {})),
                        evidence=evidence,
                        original_sources=sources,
                    )
                )
            return items
        finally:
            connection.close()

    def save_decisions(self, run_id: str, decisions: list[CuratorDecision]) -> None:
        with self.transaction() as connection:
            for decision in decisions:
                connection.execute(
                    """
                    INSERT INTO decisions(run_id, item_id, category, total_score, decision, data_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, item_id) DO UPDATE SET
                        category=excluded.category,
                        total_score=excluded.total_score,
                        decision=excluded.decision,
                        data_json=excluded.data_json
                    """,
                    (
                        run_id,
                        decision.item_id,
                        decision.category,
                        decision.total_score,
                        decision.decision.value,
                        json.dumps(to_jsonable(decision), ensure_ascii=False, sort_keys=True),
                    ),
                )

    def load_decisions(self, run_id: str) -> list[CuratorDecision]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT data_json FROM decisions WHERE run_id = ? ORDER BY total_score DESC, item_id",
                (run_id,),
            ).fetchall()
            result = []
            for row in rows:
                data = json.loads(row["data_json"])
                result.append(
                    CuratorDecision(
                        item_id=data["item_id"],
                        category=data["category"],
                        tags=tuple(data.get("tags", [])),
                        component_scores=dict(data.get("component_scores", {})),
                        total_score=float(data["total_score"]),
                        decision=Decision(data["decision"]),
                        reasons=tuple(data.get("reasons", [])),
                        risk_flags=tuple(data.get("risk_flags", [])),
                        model_used=bool(data.get("model_used", False)),
                        priority=data.get("priority", ""),
                    )
                )
            return result
        finally:
            connection.close()

    def save_analyses(self, run_id: str, analyses: list[AnalysisResult]) -> None:
        now = self._now()
        with self.transaction() as connection:
            for analysis in analyses:
                connection.execute(
                    """
                    INSERT INTO analyses(run_id, item_id, analysis_version, data_json, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, item_id, analysis_version) DO UPDATE SET
                        data_json=excluded.data_json,
                        created_at=excluded.created_at
                    """,
                    (
                        run_id,
                        analysis.item_id,
                        analysis.analysis_version,
                        json.dumps(to_jsonable(analysis), ensure_ascii=False, sort_keys=True),
                        now,
                    ),
                )

    def save_fulltext(self, run_id: str, document: FullTextDocument) -> None:
        with self.transaction() as connection:
            connection.execute(
                """
                INSERT INTO fulltext_documents
                (run_id, item_id, source_format, status, source_url, response_sha256,
                 fetched_at, parser_version, page_count, sections_json, plain_text, issues_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, item_id) DO UPDATE SET
                    source_format=excluded.source_format,
                    status=excluded.status,
                    source_url=excluded.source_url,
                    response_sha256=excluded.response_sha256,
                    fetched_at=excluded.fetched_at,
                    parser_version=excluded.parser_version,
                    page_count=excluded.page_count,
                    sections_json=excluded.sections_json,
                    plain_text=excluded.plain_text,
                    issues_json=excluded.issues_json
                """,
                (
                    run_id,
                    document.item_id,
                    document.source_format,
                    document.status,
                    document.source_url,
                    document.response_sha256,
                    document.fetched_at,
                    document.parser_version,
                    document.page_count,
                    json.dumps(to_jsonable(document.sections), ensure_ascii=False, sort_keys=True),
                    document.plain_text[:500_000],
                    json.dumps(document.issues, ensure_ascii=False),
                ),
            )
            connection.execute(
                "DELETE FROM evidence WHERE run_id = ? AND item_id = ? AND evidence_id LIKE ?",
                (run_id, document.item_id, f"{document.item_id}-ft-%"),
            )
            evidence_kind = (
                "fulltext_html" if document.source_format == "html" else "fulltext_pdf"
            )
            for section_index, section in enumerate(document.sections, start=1):
                if section.normalized_kind == "references":
                    continue
                for paragraph in section.paragraphs:
                    if document.source_format == "pdf":
                        locator = (
                            f"page {paragraph.page or section.page_start or 0} / "
                            f"paragraph {paragraph.index}"
                        )
                        evidence_id = (
                            f"{document.item_id}-ft-page{paragraph.page or 0}-"
                            f"p{paragraph.index}"
                        )
                    else:
                        locator = f"{section.heading} / paragraph {paragraph.index}"
                        evidence_id = (
                            f"{document.item_id}-ft-s{section_index}-p{paragraph.index}"
                        )
                    connection.execute(
                        """
                        INSERT INTO evidence
                        (run_id, item_id, evidence_id, kind, locator, quote, url)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            document.item_id,
                            evidence_id,
                            evidence_kind,
                            locator[:500],
                            paragraph.text[:4000],
                            document.source_url,
                        ),
                    )

    def load_fulltext(self, run_id: str, item_id: str) -> FullTextDocument | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM fulltext_documents WHERE run_id = ? AND item_id = ?",
                (run_id, item_id),
            ).fetchone()
            if not row:
                return None
            sections_raw = json.loads(row["sections_json"])
            sections = tuple(
                FullTextSection(
                    heading=section["heading"],
                    normalized_kind=section["normalized_kind"],
                    paragraphs=tuple(
                        FullTextParagraph(
                            index=int(paragraph["index"]),
                            text=paragraph["text"],
                            page=paragraph.get("page"),
                        )
                        for paragraph in section.get("paragraphs", [])
                    ),
                    page_start=section.get("page_start"),
                    page_end=section.get("page_end"),
                )
                for section in sections_raw
            )
            return FullTextDocument(
                item_id=row["item_id"],
                source_format=row["source_format"],
                status=row["status"],
                source_url=row["source_url"],
                response_sha256=row["response_sha256"],
                fetched_at=row["fetched_at"],
                parser_version=row["parser_version"],
                sections=sections,
                plain_text=row["plain_text"],
                page_count=row["page_count"],
                issues=tuple(json.loads(row["issues_json"] or "[]")),
            )
        finally:
            connection.close()

    def load_all_fulltexts(self, run_id: str) -> dict[str, FullTextDocument]:
        connection = self._connect()
        try:
            item_ids = [
                row["item_id"]
                for row in connection.execute(
                    "SELECT item_id FROM fulltext_documents WHERE run_id = ?",
                    (run_id,),
                ).fetchall()
            ]
        finally:
            connection.close()
        return {
            item_id: document
            for item_id in item_ids
            if (document := self.load_fulltext(run_id, item_id)) is not None
        }

    def load_analyses(self, run_id: str) -> list[AnalysisResult]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT data_json FROM analyses WHERE run_id = ? ORDER BY item_id, analysis_version",
                (run_id,),
            ).fetchall()
            results = []
            for row in rows:
                data = json.loads(row["data_json"])
                results.append(
                    AnalysisResult(
                        item_id=data["item_id"],
                        content_type=data["content_type"],
                        claims=tuple(
                            Claim(
                                claim_id=claim["claim_id"],
                                text_zh=claim["text_zh"],
                                evidence_ids=tuple(claim.get("evidence_ids", [])),
                                confidence_basis=claim.get("confidence_basis", ""),
                                quote=claim.get("quote", ""),
                            )
                            for claim in data.get("claims", [])
                        ),
                        limitations=tuple(data.get("limitations", [])),
                        missing_fields=tuple(data.get("missing_fields", [])),
                        model_used=bool(data.get("model_used", False)),
                        fallback_used=bool(data.get("fallback_used", True)),
                        analysis_version=data.get("analysis_version", "v1"),
                        evidence_level=data.get("evidence_level", "abstract_only"),
                    )
                )
            return results
        finally:
            connection.close()

    @staticmethod
    def _article_from_row(row: sqlite3.Row) -> ArticleVersion:
        data = dict(row)
        return ArticleVersion(
            article_id=data["article_id"],
            run_id=data["run_id"],
            version=int(data["version"]),
            parent_version=data["parent_version"],
            operation=data["operation"],
            title=data["title"],
            markdown=data["markdown"],
            author=data["author"],
            created_at=data["created_at"],
            template_version=data["template_version"],
            actor=data["actor"],
            note=data["note"],
            content_hash=data["content_hash"],
            state=data["state"],
        )

    def create_article_version(
        self,
        *,
        run_id: str,
        title: str,
        markdown: str,
        author: str,
        operation: str,
        actor: str,
        note: str = "",
        template_version: str = "v1",
        base_version: int | None = None,
        state: str = ContentState.GENERATED.value,
    ) -> ArticleVersion:
        digest = content_hash(title, markdown)
        now = self._now()
        with self.transaction() as connection:
            run = connection.execute("SELECT run_id FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if not run:
                raise RepositoryError("任务不存在")
            row = connection.execute(
                "SELECT COALESCE(MAX(version), 0) AS latest FROM article_versions WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            latest = int(row["latest"])
            if base_version is not None and latest != base_version:
                raise VersionConflict(f"版本冲突：当前最新版本为 {latest}")
            if base_version is None and latest:
                raise VersionConflict("系统初始版本只能创建一次")
            version = latest + 1
            article_id = hashlib.sha256(f"{run_id}:{version}".encode()).hexdigest()[:16]
            connection.execute(
                """
                INSERT INTO article_versions
                (article_id, run_id, version, parent_version, operation, title, markdown, author,
                 template_version, actor, note, content_hash, state, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    article_id,
                    run_id,
                    version,
                    latest if latest else None,
                    operation,
                    title,
                    markdown,
                    author,
                    template_version,
                    actor,
                    note,
                    digest,
                    str(state),
                    now,
                ),
            )
            row = connection.execute(
                "SELECT * FROM article_versions WHERE run_id = ? AND version = ?",
                (run_id, version),
            ).fetchone()
            return self._article_from_row(row)

    def get_article(self, run_id: str, version: int) -> ArticleVersion | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM article_versions WHERE run_id = ? AND version = ?",
                (run_id, version),
            ).fetchone()
            return self._article_from_row(row) if row else None
        finally:
            connection.close()

    def latest_article(self, run_id: str) -> ArticleVersion | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM article_versions WHERE run_id = ? ORDER BY version DESC LIMIT 1",
                (run_id,),
            ).fetchone()
            return self._article_from_row(row) if row else None
        finally:
            connection.close()

    def set_article_state(self, run_id: str, version: int, state: str) -> None:
        with self.transaction() as connection:
            cursor = connection.execute(
                "UPDATE article_versions SET state = ? WHERE run_id = ? AND version = ?",
                (str(state), run_id, version),
            )
            if cursor.rowcount != 1:
                raise RepositoryError("文章版本不存在")

    def list_articles(self, run_id: str) -> list[ArticleVersion]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM article_versions WHERE run_id = ? ORDER BY version",
                (run_id,),
            ).fetchall()
            return [self._article_from_row(row) for row in rows]
        finally:
            connection.close()

    def approved_article(self, run_id: str) -> ArticleVersion | None:
        connection = self._connect()
        try:
            row = connection.execute(
                """
                SELECT * FROM article_versions
                WHERE run_id = ? AND state = ?
                ORDER BY version DESC LIMIT 1
                """,
                (run_id, ContentState.APPROVED.value),
            ).fetchone()
            return self._article_from_row(row) if row else None
        finally:
            connection.close()

    def save_audit(self, run_id: str, result: GateResult, audit_kind: str = "quality") -> None:
        with self.transaction() as connection:
            article = connection.execute(
                "SELECT content_hash FROM article_versions WHERE run_id = ? AND version = ?",
                (run_id, result.version),
            ).fetchone()
            if not article:
                raise RepositoryError("待审核文章版本不存在")
            if result.content_hash and result.content_hash != article["content_hash"]:
                raise RepositoryError("门禁结果与文章版本哈希不一致")
            connection.execute(
                """
                INSERT INTO audits
                (run_id, article_version, audit_kind, gate_version, passed, blocking_json,
                 warnings_json, model_used, content_hash, audited_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id, article_version, audit_kind) DO UPDATE SET
                    gate_version=excluded.gate_version,
                    passed=excluded.passed,
                    blocking_json=excluded.blocking_json,
                    warnings_json=excluded.warnings_json,
                    model_used=excluded.model_used,
                    content_hash=excluded.content_hash,
                    audited_at=excluded.audited_at
                """,
                (
                    run_id,
                    result.version,
                    audit_kind,
                    result.gate_version,
                    int(result.passed),
                    json.dumps(to_jsonable(result.blocking), ensure_ascii=False),
                    json.dumps(to_jsonable(result.warnings), ensure_ascii=False),
                    int(result.model_used),
                    result.content_hash or article["content_hash"],
                    self._now(),
                ),
            )

    def latest_audit(self, run_id: str, version: int, audit_kind: str = "quality") -> GateResult | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM audits WHERE run_id = ? AND article_version = ? AND audit_kind = ?",
                (run_id, version, audit_kind),
            ).fetchone()
            if not row:
                return None

            def issue_list(raw: str) -> tuple[AuditIssue, ...]:
                return tuple(
                    AuditIssue(
                        code=entry["code"],
                        severity=AuditSeverity(entry["severity"]),
                        message=entry["message"],
                        section=entry.get("section", ""),
                        evidence_ids=tuple(entry.get("evidence_ids", [])),
                        suggested_action=entry.get("suggested_action", ""),
                    )
                    for entry in json.loads(raw or "[]")
                )

            return GateResult(
                version=int(row["article_version"]),
                passed=bool(row["passed"]),
                blocking=issue_list(row["blocking_json"]),
                warnings=issue_list(row["warnings_json"]),
                model_used=bool(row["model_used"]),
                gate_version=row["gate_version"],
                content_hash=row["content_hash"],
            )
        finally:
            connection.close()

    def add_review(
        self,
        *,
        run_id: str,
        version: int,
        action: ReviewAction | str,
        actor: str,
        note: str = "",
    ) -> dict[str, Any]:
        action_value = action.value if isinstance(action, ReviewAction) else str(action)
        actor_value = actor.strip()
        if not actor_value:
            raise ReviewConflict("审核人不能为空")
        if action_value == ReviewAction.REJECT.value and not note.strip():
            raise ReviewConflict("驳回必须填写原因")
        now = self._now()
        with self.transaction() as connection:
            article = connection.execute(
                "SELECT state FROM article_versions WHERE run_id = ? AND version = ?",
                (run_id, version),
            ).fetchone()
            if not article:
                raise ReviewConflict("文章版本不存在")
            existing = connection.execute(
                "SELECT action FROM reviews WHERE run_id = ? AND article_version = ?",
                (run_id, version),
            ).fetchall()
            actions = [row["action"] for row in existing]
            if ReviewAction.APPROVE.value in actions:
                raise ReviewConflict("该版本已经批准，不能再次审核")
            if ReviewAction.REJECT.value in actions and article["state"] == ContentState.REJECTED.value:
                raise ReviewConflict("该版本已经驳回")
            if action_value == ReviewAction.APPROVE.value:
                state = ContentState.APPROVED.value
            elif action_value == ReviewAction.REJECT.value:
                state = ContentState.REJECTED.value
            elif action_value == ReviewAction.SAVE.value:
                state = ContentState.IN_REVIEW.value
            else:
                raise ReviewConflict("未知审核动作")
            connection.execute(
                """
                INSERT INTO reviews(run_id, article_version, action, actor, note, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, version, action_value, actor_value, note[:2000], now),
            )
            connection.execute(
                "UPDATE article_versions SET state = ? WHERE run_id = ? AND version = ?",
                (state, run_id, version),
            )
            review_id = connection.execute("SELECT last_insert_rowid()").fetchone()[0]
        return {
            "review_id": review_id,
            "run_id": run_id,
            "version": version,
            "action": action_value,
            "actor": actor_value,
            "note": note,
            "created_at": now,
        }

    def list_reviews(self, run_id: str, version: int | None = None) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            if version is None:
                rows = connection.execute(
                    "SELECT * FROM reviews WHERE run_id = ? ORDER BY review_id",
                    (run_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM reviews WHERE run_id = ? AND article_version = ? ORDER BY review_id",
                    (run_id, version),
                ).fetchall()
            return [dict(row) for row in rows]
        finally:
            connection.close()

    def add_event(
        self,
        *,
        event_type: str,
        message: str,
        run_id: str | None = None,
        article_version: int | None = None,
        stage: str = "",
        details: dict[str, Any] | None = None,
        elapsed_ms: int = 0,
    ) -> None:
        with self.transaction() as connection:
            connection.execute(
                """
                INSERT INTO events
                (run_id, article_version, event_type, stage, message, details_json, elapsed_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    article_version,
                    event_type,
                    stage,
                    message[:1000],
                    json.dumps(details or {}, ensure_ascii=False, sort_keys=True),
                    elapsed_ms,
                    self._now(),
                ),
            )

    def list_events(self, run_id: str) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM events WHERE run_id = ? ORDER BY event_id",
                (run_id,),
            ).fetchall()
            result = []
            for row in rows:
                entry = dict(row)
                entry["details"] = json.loads(entry.pop("details_json") or "{}")
                result.append(entry)
            return result
        finally:
            connection.close()
