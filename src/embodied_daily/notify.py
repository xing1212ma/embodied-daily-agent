from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import smtplib
import time as time_module
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any

from .config import AppConfig, EmailConfig, FeishuConfig, NotifyConfig
from .export import Exporter, RenderedArticle
from .http import HttpClient, HttpError


class NotifyError(RuntimeError):
    pass


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def _send_email(config: EmailConfig, subject: str, html_body: str, plain_body: str) -> None:
    password = _env(config.password_env)
    if not password:
        raise NotifyError(f"缺少邮件授权码环境变量: {config.password_env}")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr(("Embodied Daily", config.sender or config.username))
    msg["To"] = ", ".join(config.recipients)
    msg.set_content(plain_body)
    msg.add_alternative(html_body, subtype="html")

    if config.use_ssl:
        with smtplib.SMTP_SSL(config.smtp_host, config.smtp_port, timeout=20) as server:
            server.login(config.username, password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=20) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(config.username, password)
            server.send_message(msg)


def _feishu_sign(secret: str, timestamp: int) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def _truncate(text: str, limit: int = 3800) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 20] + "\n…（内容过长已截断）"


def _send_feishu(
    config: FeishuConfig,
    article: RenderedArticle,
    summary_text: str,
    http: HttpClient,
) -> None:
    webhook = _env(config.webhook_env)
    if not webhook:
        raise NotifyError(f"缺少飞书 Webhook 环境变量: {config.webhook_env}")

    if config.msg_type == "post":
        payload: dict[str, Any] = {
            "msg_type": "post",
            "content": {
                "post": {
                    "zh_cn": {
                        "title": f"{article.run_date} 具身智能日报（V{article.version}）",
                        "content": [
                            [{"tag": "text", "text": _truncate(summary_text)}],
                        ],
                    }
                }
            },
        }
    else:
        text = (
            f"【{article.run_date} 具身智能日报 V{article.version}】\n"
            f"{article.title}\n\n"
            f"{_truncate(summary_text)}"
        )
        payload = {"msg_type": "text", "content": {"text": text}}

    secret = _env(config.secret_env)
    if secret:
        timestamp = int(time_module.time())
        payload["timestamp"] = str(timestamp)
        payload["sign"] = _feishu_sign(secret, timestamp)

    try:
        response = http.request(
            webhook,
            method="POST",
            headers={"Content-Type": "application/json; charset=utf-8"},
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            timeout=15,
        )
    except HttpError as exc:
        raise NotifyError(f"飞书推送失败: {exc}") from exc

    result = json.loads(response.text or "{}")
    code = result.get("code", result.get("StatusCode", 0))
    if code not in (0, None):
        raise NotifyError(f"飞书推送失败: {result}")


class Notifier:
    def __init__(self, config: AppConfig, exporter: Exporter, http: HttpClient):
        self.config = config
        self.exporter = exporter
        self.http = http
        self.notify_config: NotifyConfig = config.notify

    @property
    def enabled(self) -> bool:
        return self.notify_config.enabled and (
            self.notify_config.email.enabled or self.notify_config.feishu.enabled
        )

    def notify_export(self, run_id: str, rendered: RenderedArticle | None = None) -> list[str]:
        if not self.enabled:
            return []
        article = rendered or self.exporter.build_document(run_id)
        results: list[str] = []

        plain_summary = article.markdown.strip()
        subject = f"{article.run_date} 具身智能日报 V{article.version}"
        if self.notify_config.email.subject_prefix:
            subject = f"{self.notify_config.email.subject_prefix} {subject}"

        if self.notify_config.email.enabled:
            try:
                _send_email(
                    self.notify_config.email,
                    subject=subject,
                    html_body=article.html_document,
                    plain_body=plain_summary,
                )
                results.append("email:ok")
            except Exception as exc:  # noqa: BLE001
                results.append(f"email:error:{exc}")

        if self.notify_config.feishu.enabled:
            try:
                _send_feishu(self.notify_config.feishu, article, plain_summary, self.http)
                results.append("feishu:ok")
            except Exception as exc:  # noqa: BLE001
                results.append(f"feishu:error:{exc}")

        return results