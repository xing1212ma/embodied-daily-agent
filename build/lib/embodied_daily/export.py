from __future__ import annotations

import hashlib
import html
import os
import secrets
from pathlib import Path
from string import Template

from .config import AppConfig
from .models import ExportResult
from .repository import Repository
from .review.render import markdown_to_html


class ExportError(RuntimeError):
    pass


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.parent / f".{path.name}.{secrets.token_hex(6)}.tmp"
    try:
        temp.write_text(content, encoding="utf-8", newline="\n")
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


class Exporter:
    def __init__(
        self,
        repository: Repository,
        config: AppConfig,
        project_root: str | Path,
    ):
        self.repository = repository
        self.config = config
        self.project_root = Path(project_root).resolve()
        self.export_root = config.storage.export_dir.resolve()

    def export_approved(self, run_id: str) -> ExportResult:
        run = self.repository.get_run(run_id)
        if not run:
            raise ExportError("任务不存在")
        article = self.repository.approved_article(run_id)
        if article is None:
            raise ExportError("没有已批准的文章版本，不能导出")
        audit = self.repository.latest_audit(run_id, article.version)
        if audit is None or not audit.passed or audit.blocking:
            raise ExportError("批准版本缺少通过的质量门禁")
        if audit.content_hash != article.content_hash:
            raise ExportError("批准版本哈希与门禁记录不一致")
        reviews = self.repository.list_reviews(run_id, article.version)
        if not any(entry["action"] == "approve" for entry in reviews):
            raise ExportError("缺少明确的批准记录")

        package_root = Path(__file__).resolve().parent
        template_path = package_root / "templates" / "article.html.tmpl"
        css_path = package_root / "static" / "app.css"
        template = Template(template_path.read_text(encoding="utf-8"))
        css = css_path.read_text(encoding="utf-8")
        safe_title = html.escape(article.title)
        body = markdown_to_html(article.markdown)
        document = template.substitute(
            title=safe_title,
            css=css,
            body_html=body,
            run_date=html.escape(run["run_date"]),
            run_mode=html.escape(run["mode"]),
            version=article.version,
            digest=html.escape(article.content_hash[:16]),
        )
        run_dir = self.export_root / run["run_date"]
        safe_run = "".join(char for char in run_id if char.isalnum() or char in "-_")
        markdown_path = (run_dir / f"{safe_run}-v{article.version}.md").resolve()
        html_path = (run_dir / f"{safe_run}-v{article.version}.html").resolve()
        if self.export_root not in markdown_path.parents or self.export_root not in html_path.parents:
            raise ExportError("导出路径越界")
        _atomic_write(markdown_path, article.markdown)
        _atomic_write(html_path, document)
        digest = hashlib.sha256((article.markdown + "\0" + document).encode("utf-8")).hexdigest()
        return ExportResult(
            run_id=run_id,
            version=article.version,
            markdown_path=str(markdown_path),
            html_path=str(html_path),
            digest=digest,
        )
