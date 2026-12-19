from __future__ import annotations

import http.client
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

from embodied_daily.config import load_config
from embodied_daily.export import Exporter
from embodied_daily.models import RunRequest
from embodied_daily.pipeline.runner import DailyWorkflowRunner
from embodied_daily.repository import Repository
from embodied_daily.review.server import create_server
from embodied_daily.review.service import ReviewService

from support import FakeClock
from test_end_to_end import base_config


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class WebSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        directory = Path(cls.temp.name)
        payload = base_config()
        payload["storage"] = {
            "database_path": str(directory / "state.sqlite3"),
            "export_dir": str(directory / "exports"),
            "fixture_dir": str(PROJECT_ROOT / "fixtures" / "sources"),
        }
        path = directory / "config.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        cls.config = load_config(path)
        cls.repo = Repository(cls.config.storage.database_path, clock=FakeClock())
        cls.runner = DailyWorkflowRunner(
            cls.config,
            cls.repo,
            clock=FakeClock(),
            project_root=PROJECT_ROOT,
        )
        cls.outcome = cls.runner.run(RunRequest("2026-12-18", "fixture"))
        cls.service = ReviewService(cls.repo, cls.config, PROJECT_ROOT)
        cls.exporter = Exporter(cls.repo, cls.config, PROJECT_ROOT)
        cls.server = create_server(
            service=cls.service,
            exporter=cls.exporter,
            runner=cls.runner,
            project_root=PROJECT_ROOT,
            host="127.0.0.1",
            port=0,
        )
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)
        cls.temp.cleanup()

    def request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        response_headers = dict(response.getheaders())
        connection.close()
        return response.status, response_headers, data

    def page_session(self, path: str) -> tuple[str, str]:
        status, headers, body = self.request("GET", path)
        self.assertEqual(status, 200)
        cookie = headers["Set-Cookie"].split(";", 1)[0]
        token = re.search(r'data-csrf="([^"]+)"', body.decode()).group(1)
        return cookie, token

    def post_json(
        self,
        path: str,
        payload: dict,
        cookie: str,
        token: str,
        *,
        origin: str | None = None,
        host: str | None = None,
    ):
        host = host or f"127.0.0.1:{self.port}"
        headers = {
            "Host": host,
            "Origin": origin or f"http://{host}",
            "Cookie": cookie,
            "X-CSRF-Token": token,
            "Content-Type": "application/json",
        }
        return self.request("POST", path, body=json.dumps(payload).encode(), headers=headers)

    def test_task_page_and_review_page_render_escaped_content(self) -> None:
        cookie, _ = self.page_session("/")
        self.assertIn("ed_session=", cookie)
        status, _, body = self.request("GET", f"/runs/{self.outcome.run_id}")
        page = body.decode()
        self.assertEqual(status, 200)
        self.assertIn("来源与证据", page)
        self.assertIn("自动质量门禁", page)
        self.assertIn("Markdown 正文", page)
        self.assertIn("渲染预览", page)
        self.assertNotIn("运行摘要", page)
        self.assertIn("review-column-editor", page)
        self.assertIn("review-column-preview", page)
        self.assertLess(page.index("渲染预览"), page.index("来源与证据"))
        self.assertLess(page.index("自动质量门禁"), page.index("来源与证据"))
        self.assertIn('id="article-preview"', page)
        self.assertIn("class=\"article-body rendered-preview\"", page)
        self.assertNotIn("<script>alert", page)

    def test_csrf_and_origin_are_required_for_post(self) -> None:
        cookie, token = self.page_session(f"/runs/{self.outcome.run_id}")
        article = self.repo.latest_article(self.outcome.run_id)
        path = f"/api/runs/{self.outcome.run_id}/versions"
        payload = {
            "base_version": article.version,
            "title": article.title,
            "markdown": article.markdown,
            "actor": "reviewer",
            "note": "test",
        }
        status, _, _ = self.request(
            "POST",
            path,
            body=json.dumps(payload).encode(),
            headers={"Host": f"127.0.0.1:{self.port}", "Content-Type": "application/json"},
        )
        self.assertEqual(status, 403)
        status, _, _ = self.post_json(
            path,
            payload,
            cookie,
            token,
            origin="https://evil.example",
        )
        self.assertEqual(status, 403)

    def test_save_and_approve_through_real_http(self) -> None:
        cookie, token = self.page_session(f"/runs/{self.outcome.run_id}")
        article = self.repo.latest_article(self.outcome.run_id)
        edited = re.sub(
            r"^## [^\n]*今日技术观察$",
            "## 人工核验\n\n原文核对完成。\n\n## 今日技术观察",
            article.markdown,
            count=1,
            flags=re.MULTILINE,
        )
        status, _, body = self.post_json(
            f"/api/runs/{self.outcome.run_id}/versions",
            {
                "base_version": article.version,
                "title": article.title,
                "markdown": edited,
                "actor": "审核员",
                "note": "人工核验",
            },
            cookie,
            token,
        )
        data = json.loads(body)
        self.assertEqual(status, 200, data)
        version = data["article"]["version"]
        status, _, body = self.post_json(
            f"/api/runs/{self.outcome.run_id}/approve",
            {
                "version": version,
                "actor": "审核员",
                "note": "批准",
                "acknowledge_warnings": True,
            },
            cookie,
            token,
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["outcome"]["state"], "APPROVED")
        status, _, body = self.post_json(
            f"/api/runs/{self.outcome.run_id}/export",
            {},
            cookie,
            token,
        )
        self.assertEqual(status, 200, body)
        exported = json.loads(body)["export"]
        self.assertTrue(Path(exported["markdown_path"]).is_file())

    def test_bad_host_oversize_body_and_static_traversal_are_rejected(self) -> None:
        status, _, _ = self.request(
            "GET",
            "/",
            headers={"Host": "evil.example"},
        )
        self.assertEqual(status, 400)
        cookie, token = self.page_session("/")
        large = b'{"x":"' + b"a" * 300_000 + b'"}'
        status, _, _ = self.request(
            "POST",
            "/api/runs/start",
            body=large,
            headers={
                "Host": f"127.0.0.1:{self.port}",
                "Cookie": cookie,
                "X-CSRF-Token": token,
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 413)
        status, _, _ = self.request("GET", "/static/../config.json")
        self.assertEqual(status, 404)

    def test_script_content_is_not_returned_as_active_html(self) -> None:
        cookie, token = self.page_session(f"/runs/{self.outcome.run_id}")
        article = self.repo.latest_article(self.outcome.run_id)
        injected = article.markdown + "\n<script>alert('xss')</script>\n"
        status, _, body = self.post_json(
            f"/api/runs/{self.outcome.run_id}/versions",
            {
                "base_version": article.version,
                "title": article.title,
                "markdown": injected,
                "actor": "审核员",
                "note": "注入测试",
            },
            cookie,
            token,
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["article"]["state"], "BLOCKED")
        status, _, page = self.request("GET", f"/runs/{self.outcome.run_id}")
        self.assertEqual(status, 200)
        self.assertNotIn("<script>alert('xss')</script>", page.decode())
        self.assertIn("&lt;script&gt;", page.decode())

    def test_markdown_preview_endpoint_returns_safe_rendered_html(self) -> None:
        cookie, token = self.page_session(f"/runs/{self.outcome.run_id}")
        status, _, body = self.post_json(
            "/api/markdown/render",
            {
                "markdown": (
                    "# 中文标题\n\n## 一、今日重点\n\n"
                    "- **重点：** [原文](https://arxiv.org/abs/2612.28344) [S:item-1]\n\n"
                    "<script>alert(1)</script>"
                )
            },
            cookie,
            token,
        )
        self.assertEqual(status, 200)
        rendered = json.loads(body)["html"]
        self.assertIn("<h1>中文标题</h1>", rendered)
        self.assertIn("<strong>重点：</strong>", rendered)
        self.assertIn('href="https://arxiv.org/abs/2612.28344"', rendered)
        self.assertNotIn("[S:item-1]", rendered)
        self.assertNotIn("<script>", rendered)
        self.assertIn("&lt;script&gt;", rendered)


if __name__ == "__main__":
    unittest.main()
