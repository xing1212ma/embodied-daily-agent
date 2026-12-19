from __future__ import annotations

import html
import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from typing import Any
from urllib.parse import unquote, urlsplit

from ..export import ExportError, Exporter
from ..models import AuditSeverity, ContentState, RunRequest, to_jsonable
from ..notify import Notifier
from ..repository import ReviewConflict, VersionConflict
from .security import SecurityContext
from .render import markdown_to_html
from .service import ReviewService


def _escape(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _mode_label(mode: str) -> str:
    return "固定来源演示" if mode == "fixture" else "实时来源"


def _state_badge(state: str) -> str:
    css = "badge"
    if state in {"BLOCKED", "REJECTED", "FAILED"}:
        css += " danger"
    elif state in {"IN_REVIEW", "GENERATED"}:
        css += " warn"
    return f'<span class="{css}">{_escape(state or "无稿件")}</span>'


class ReviewHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        service: ReviewService,
        exporter: Exporter,
        runner: Any | None,
        project_root: Path,
        notifier: Notifier | None = None,
        max_body_bytes: int = 260_000,
    ):
        self.service = service
        self.exporter = exporter
        self.runner = runner
        self.notifier = notifier
        self.project_root = project_root.resolve()
        self.security = SecurityContext(server_address[0])
        self.max_body_bytes = max_body_bytes
        super().__init__(server_address, ReviewRequestHandler)


class ReviewRequestHandler(BaseHTTPRequestHandler):
    server: ReviewHTTPServer

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _security_headers(self, content_type: str, length: int, *, cookie: str | None = None) -> None:
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
        )
        if cookie:
            self.send_header(
                "Set-Cookie",
                f"ed_session={cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age=86400",
            )

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        cookie: str | None = None,
    ) -> None:
        self.send_response(status)
        self._security_headers(content_type, len(body), cookie=cookie)
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_text(self, status: int, message: str) -> None:
        self._send_bytes(status, message.encode("utf-8"), "text/plain; charset=utf-8")

    def _check_host(self) -> bool:
        host = self.headers.get("Host", "")
        if not self.server.security.host_allowed(host):
            if self.command == "POST":
                self._discard_body()
            self._send_text(HTTPStatus.BAD_REQUEST, "Host 不受信任")
            return False
        return True

    def _discard_body(self) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if 0 < length <= 1_000_000:
            try:
                self.rfile.read(length)
            except OSError:
                pass

    def _session(self) -> tuple[str, str, bool]:
        cookies = self.server.security.parse_cookies(self.headers.get("Cookie", ""))
        session_id = cookies.get("ed_session", "")
        is_new = False
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,100}", session_id):
            session_id = self.server.security.new_session_id()
            is_new = True
        return session_id, self.server.security.token_for(session_id), is_new

    def _template(self, name: str) -> Template:
        path = Path(__file__).resolve().parents[1] / "templates" / name
        return Template(path.read_text(encoding="utf-8"))

    def _static(self, name: str) -> bytes | None:
        whitelist = {"app.css", "review.js", "tasks.js"}
        if name not in whitelist:
            return None
        path = Path(__file__).resolve().parents[1] / "static" / name
        return path.read_bytes()

    def _render_tasks(self, token: str) -> str:
        template = self._template("tasks.html.tmpl")
        return template.substitute(
            csrf_token=_escape(token),
            host=_escape(self.headers.get("Host", "")),
        )

    def _issue_html(self, audit) -> str:
        if audit is None:
            return '<div class="notice warn">尚未执行质量门禁。</div>'
        issues = list(audit.blocking) + list(audit.warnings)
        if not issues:
            return '<div class="notice">确定性质量门禁已通过；仍需人工核对来源与专业判断。</div>'
        rows = []
        for issue in issues:
            severity = issue.severity.value if isinstance(issue.severity, AuditSeverity) else str(issue.severity)
            rows.append(
                f'<li class="issue {_escape(severity)}"><strong>{_escape(issue.code)}</strong>'
                f'<div>{_escape(issue.message)}</div>'
                + (f'<div class="muted">位置：{_escape(issue.section)}</div>' if issue.section else "")
                + (
                    f'<div class="muted">建议：{_escape(issue.suggested_action)}</div>'
                    if issue.suggested_action
                    else ""
                )
                + "</li>"
            )
        return f'<ul class="issue-list">{"".join(rows)}</ul>'

    def _sources_html(self, items) -> str:
        if not items:
            return '<p class="muted">没有已保存的来源证据。</p>'
        cards = []
        for item in items:
            sources = item.original_sources or []
            verification = item.metadata.get("verification")
            verification_summary = (
                str(verification.get("summary", "尚未核验"))
                if isinstance(verification, dict)
                else "尚未执行独立核验"
            )
            fulltext = item.metadata.get("fulltext")
            if isinstance(fulltext, dict):
                evidence_level = str(fulltext.get("evidence_level") or "abstract_only")
                fulltext_label = {
                    "fulltext_html": "arXiv 官方 HTML 全文",
                    "fulltext_pdf": "arXiv 官方 PDF 全文（pypdf 页码证据）",
                    "abstract_only": "仅摘要",
                }.get(evidence_level, evidence_level)
            else:
                fulltext_label = "未记录全文层级"
            source_links = " ".join(
                f'<a href="{_escape(source.url)}" rel="noopener noreferrer">{_escape(source.source_name)}</a>'
                for source in sources
                if source.url.startswith(("http://", "https://"))
            )
            evidence_entries = sorted(
                item.evidence,
                key=lambda entry: (
                    0 if entry.kind.startswith("fulltext_") else 1,
                    entry.evidence_id,
                ),
            )[:6]
            evidence = "".join(
                f'<blockquote>{_escape(entry.quote)}<br>'
                f'<span class="mono">{_escape(entry.kind)} · {_escape(entry.locator)}</span></blockquote>'
                for entry in evidence_entries
            )
            cards.append(
                f'<div class="source-card"><strong>{_escape(item.title)}</strong>'
                f'<div class="mono">{_escape(item.item_id)}</div>'
                f'<p class="muted">发布：{_escape(item.published_at or "未提供")} ｜ '
                f'更新：{_escape(item.updated_at or item.published_at or "未提供")} ｜ '
                f'采集：{_escape(item.collected_at or "未提供")}</p>'
                f'<p><strong>来源核验：</strong>{_escape(verification_summary)}</p>'
                f'<p><strong>论文证据层级：</strong>{_escape(fulltext_label)}</p>'
                f'<p>{source_links}</p>{evidence}</div>'
            )
        return f'<div class="source-evidence">{"".join(cards)}</div>'

    def _versions_html(self, versions) -> str:
        rows = []
        for article in reversed(versions):
            rows.append(
                "<tr>"
                f"<td>V{article.version}</td>"
                f"<td>{_escape(article.operation)}</td>"
                f"<td>{_escape(article.actor)}</td>"
                f"<td>{_escape(article.note)}</td>"
                f"<td>{_state_badge(article.state)}</td>"
                f"<td class=\"mono\">{_escape(article.content_hash[:12])}</td>"
                "</tr>"
            )
        return "".join(rows)

    def _render_review(self, run_id: str, token: str) -> tuple[int, str | None]:
        try:
            detail = self.server.service.run_detail(run_id)
        except ReviewConflict:
            return 404, None
        article = detail["article"]
        if article is None:
            return 404, None
        run = detail["run"]
        audit = detail["audit"]
        template = self._template("review.html.tmpl")
        page = template.substitute(
            csrf_token=_escape(token),
            run_id=_escape(run_id),
            run_date=_escape(run["run_date"]),
            mode_label=_escape(_mode_label(run["mode"])),
            run_status=_escape(run["status"]),
            version=article.version,
            state_badge=_state_badge(article.state),
            article_title=_escape(article.title),
            article_markdown=_escape(article.markdown),
            preview_html=markdown_to_html(article.markdown),
            issue_html=self._issue_html(audit),
            sources_html=self._sources_html(detail["items"]),
            versions_html=self._versions_html(detail["versions"]),
            source_attempts=len(detail["source_attempts"]),
            events=len(detail["events"]),
        )
        return 200, page

    def _serve_static(self, path: str) -> bool:
        name = path.removeprefix("/static/")
        if "/" in name or "\\" in name or ".." in name:
            self._send_text(HTTPStatus.NOT_FOUND, "资源不存在")
            return True
        content = self._static(name)
        if content is None:
            self._send_text(HTTPStatus.NOT_FOUND, "资源不存在")
            return True
        content_type = "text/css; charset=utf-8" if name.endswith(".css") else "application/javascript; charset=utf-8"
        self._send_bytes(HTTPStatus.OK, content, content_type)
        return True

    def do_GET(self) -> None:
        if not self._check_host():
            return
        path = unquote(urlsplit(self.path).path)
        if path.startswith("/static/"):
            self._serve_static(path)
            return
        session_id, token, is_new = self._session()
        cookie = session_id if is_new else None
        if path in {"/", "/index.html"}:
            body = self._render_tasks(token).encode("utf-8")
            self._send_bytes(HTTPStatus.OK, body, "text/html; charset=utf-8", cookie=cookie)
            return
        match = re.fullmatch(r"/runs/([A-Za-z0-9_-]+)", path)
        if match:
            status, page = self._render_review(match.group(1), token)
            if page is None:
                self._send_text(status, "任务或稿件不存在")
            else:
                self._send_bytes(status, page.encode("utf-8"), "text/html; charset=utf-8", cookie=cookie)
            return
        if path == "/health":
            self._send_json(200, {"ok": True})
            return
        if path == "/api/runs":
            self._send_json(200, {"runs": to_jsonable(self.server.service.list_runs())})
            return
        match = re.fullmatch(r"/api/runs/([A-Za-z0-9_-]+)", path)
        if match:
            try:
                detail = self.server.service.run_detail(match.group(1))
            except ReviewConflict:
                self._send_json(404, {"ok": False, "error": "任务不存在"})
                return
            self._send_json(200, {"ok": True, "detail": to_jsonable(detail)})
            return
        self._send_text(HTTPStatus.NOT_FOUND, "页面不存在")

    def _read_json(self) -> dict[str, Any] | None:
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            self._discard_body()
            self._send_json(415, {"ok": False, "error": "只接受 application/json"})
            return None
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if length <= 0:
            self._send_json(400, {"ok": False, "error": "请求体不能为空"})
            return None
        if length > self.server.max_body_bytes:
            self._discard_body()
            self._send_json(413, {"ok": False, "error": "请求体超过大小限制"})
            return None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"ok": False, "error": "JSON 格式无效"})
            return None
        if not isinstance(payload, dict):
            self._send_json(400, {"ok": False, "error": "JSON 顶层必须是对象"})
            return None
        return payload

    def _authorized_post(self) -> dict[str, Any] | None:
        if not self._check_host():
            return None
        host = self.headers.get("Host", "")
        if not self.server.security.origin_allowed(self.headers.get("Origin"), host):
            self._discard_body()
            self._send_json(403, {"ok": False, "error": "Origin 不受信任"})
            return None
        cookies = self.server.security.parse_cookies(self.headers.get("Cookie", ""))
        session_id = cookies.get("ed_session", "")
        candidate = self.headers.get("X-CSRF-Token", "")
        if not self.server.security.verify_token(session_id, candidate):
            self._discard_body()
            self._send_json(403, {"ok": False, "error": "CSRF 校验失败，请刷新页面"})
            return None
        return self._read_json()

    def do_POST(self) -> None:
        path = unquote(urlsplit(self.path).path)
        payload = self._authorized_post()
        if payload is None:
            return
        if path == "/api/runs/start":
            if self.server.runner is None:
                self._send_json(503, {"ok": False, "error": "当前服务未启用运行器"})
                return
            run_date = payload.get("run_date")
            mode = payload.get("mode", self.server.service.config.run.mode)
            if not isinstance(run_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", run_date):
                self._send_json(400, {"ok": False, "error": "日期必须为 YYYY-MM-DD"})
                return
            if mode not in {"live", "fixture"}:
                self._send_json(400, {"ok": False, "error": "模式只能为 live 或 fixture"})
                return
            try:
                outcome = self.server.runner.run(RunRequest(run_date=run_date, mode=mode))
            except Exception:
                self._send_json(500, {"ok": False, "error": "运行失败，请查看服务日志和任务记录"})
                return
            self._send_json(200, {"ok": True, "outcome": to_jsonable(outcome)})
            return
        if path == "/api/markdown/render":
            markdown = payload.get("markdown")
            if not isinstance(markdown, str):
                self._send_json(400, {"ok": False, "error": "markdown 必须是字符串"})
                return
            if len(markdown) > 200_000:
                self._send_json(413, {"ok": False, "error": "Markdown 超过长度限制"})
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "html": markdown_to_html(markdown),
                },
            )
            return
        save = re.fullmatch(r"/api/runs/([A-Za-z0-9_-]+)/versions", path)
        if save:
            try:
                article = self.server.service.save_draft(
                    run_id=save.group(1),
                    base_version=int(payload.get("base_version", 0)),
                    title=str(payload.get("title", "")),
                    markdown=str(payload.get("markdown", "")),
                    actor=str(payload.get("actor", "")),
                    note=str(payload.get("note", "")),
                )
            except (ReviewConflict, VersionConflict, ValueError) as exc:
                self._send_json(409, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, {"ok": True, "article": to_jsonable(article)})
            return
        approve = re.fullmatch(r"/api/runs/([A-Za-z0-9_-]+)/approve", path)
        if approve:
            try:
                outcome = self.server.service.approve(
                    run_id=approve.group(1),
                    version=int(payload.get("version", 0)),
                    actor=str(payload.get("actor", "")),
                    note=str(payload.get("note", "")),
                    acknowledge_warnings=payload.get("acknowledge_warnings") is True,
                )
            except (ReviewConflict, VersionConflict, ValueError) as exc:
                self._send_json(409, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, {"ok": True, "outcome": to_jsonable(outcome)})
            return
        reject = re.fullmatch(r"/api/runs/([A-Za-z0-9_-]+)/reject", path)
        if reject:
            try:
                outcome = self.server.service.reject(
                    run_id=reject.group(1),
                    version=int(payload.get("version", 0)),
                    actor=str(payload.get("actor", "")),
                    note=str(payload.get("note", "")),
                )
            except (ReviewConflict, VersionConflict, ValueError) as exc:
                self._send_json(409, {"ok": False, "error": str(exc)})
                return
            self._send_json(200, {"ok": True, "outcome": to_jsonable(outcome)})
            return
        export = re.fullmatch(r"/api/runs/([A-Za-z0-9_-]+)/export", path)
        if export:
            try:
                result = self.server.exporter.export_approved(export.group(1))
            except ExportError as exc:
                self._send_json(409, {"ok": False, "error": str(exc)})
                return
            notify_results: list[str] = []
            if payload.get("notify") is True and self.server.notifier is not None:
                try:
                    notify_results = self.server.notifier.notify_export(export.group(1))
                except Exception as exc:  # noqa: BLE001
                    notify_results = [f"notify:error:{exc}"]
            self._send_json(
                200,
                {
                    "ok": True,
                    "export": to_jsonable(result),
                    "notify": notify_results,
                },
            )
            return
        self._send_json(404, {"ok": False, "error": "接口不存在"})


def create_server(
    *,
    service: ReviewService,
    exporter: Exporter,
    runner: Any | None,
    project_root: str | Path,
    host: str | None = None,
    port: int | None = None,
    notifier: Notifier | None = None,
) -> ReviewHTTPServer:
    bind_host = host if host is not None else service.config.server.host
    bind_port = port if port is not None else service.config.server.port
    return ReviewHTTPServer(
        (bind_host, bind_port),
        service=service,
        exporter=exporter,
        runner=runner,
        project_root=Path(project_root),
        notifier=notifier,
    )