from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from .config import AppConfig, ModelConfig
from .http import HttpClient, HttpError
from .models import ModelResult


def extract_json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", stripped, re.DOTALL | re.IGNORECASE)
    if fenced:
        stripped = fenced.group(1)
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start < 0 or end <= start:
            raise
        value = json.loads(stripped[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("模型输出顶层必须是 JSON 对象")
    return value


def normalize_quote(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().casefold()


def quote_supported(quote: str, evidence_quotes: list[str]) -> bool:
    normalized = normalize_quote(quote)
    return bool(normalized) and any(normalized in normalize_quote(source) for source in evidence_quotes)


def numeric_tokens(value: str) -> list[str]:
    return re.findall(r"(?<![A-Za-z0-9])\d+(?:[.,]\d+)*(?:%|％)?", value)


def numbers_supported(text: str, evidence_text: str) -> bool:
    compact_evidence = evidence_text.replace(",", "")
    for token in numeric_tokens(text):
        if token.replace(",", "") not in compact_evidence:
            return False
    return True


class ModelClient:
    def __init__(
        self,
        settings: ModelConfig,
        *,
        http: HttpClient | None = None,
        env: dict[str, str] | None = None,
    ):
        self.settings = settings
        self.http = http or HttpClient(timeout=settings.timeout_seconds, max_retries=1)
        self.env = env if env is not None else os.environ
        self._lock = threading.Lock()
        self._calls = 0

    @classmethod
    def from_config(cls, config: AppConfig, http: HttpClient | None = None) -> "ModelClient":
        return cls(config.model, http=http)

    def configuration(self) -> tuple[str, str, str] | None:
        if not self.settings.enabled:
            return None
        base_url = self.env.get(self.settings.base_url_env, "").rstrip("/")
        api_key = self.env.get(self.settings.api_key_env, "")
        model = self.env.get(self.settings.model_env, "")
        if not base_url or not api_key or not model:
            return None
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None
        return base_url, api_key, model

    def _reserve_call(self) -> bool:
        with self._lock:
            if self._calls >= self.settings.max_calls:
                return False
            self._calls += 1
            return True

    def complete_json(
        self,
        *,
        purpose: str,
        system_prompt: str,
        payload: dict[str, Any],
        required_fields: tuple[str, ...],
        max_output_tokens: int | None = None,
    ) -> ModelResult:
        configuration = self.configuration()
        if configuration is None:
            return ModelResult(status="disabled", error_code="model_not_configured")
        base_url, api_key, model = configuration
        if not self._reserve_call():
            return ModelResult(status="budget_exhausted", error_code="call_budget_exhausted", model=model)
        user_payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if len(user_payload) > self.settings.max_input_chars:
            return ModelResult(status="invalid_input", error_code="input_too_large", model=model)
        request_payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"任务：{purpose}\n仅输出 JSON 对象。\n输入：{user_payload}"},
            ],
            "temperature": self.settings.temperature,
            "max_tokens": max_output_tokens or self.settings.max_output_tokens,
            "stream": False,
        }
        endpoint = base_url + "/chat/completions"
        started = time.monotonic()
        try:
            response = self.http.request(
                endpoint,
                method="POST",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                body=json.dumps(request_payload, ensure_ascii=False).encode("utf-8"),
            )
            envelope = json.loads(response.text)
            choices = envelope.get("choices", []) if isinstance(envelope, dict) else []
            if not choices or not isinstance(choices[0], dict):
                raise ValueError("模型响应缺少 choices")
            content = choices[0].get("message", {}).get("content", "")
            if not isinstance(content, str):
                raise ValueError("模型响应内容不是文本")
            data = extract_json_object(content)
            missing = [name for name in required_fields if name not in data]
            if missing:
                return ModelResult(
                    status="invalid_output",
                    error_code="missing_required_fields",
                    model=model,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    attempts=response.attempts,
                )
            usage = envelope.get("usage", {}) if isinstance(envelope.get("usage"), dict) else {}
            return ModelResult(
                status="ok",
                data=data,
                model=model,
                usage=usage,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                attempts=response.attempts,
            )
        except HttpError as exc:
            status = "timeout" if exc.error_code == "timeout" else "protocol_error"
            return ModelResult(
                status=status,
                error_code=exc.error_code,
                model=model,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                attempts=exc.attempts,
            )
        except (json.JSONDecodeError, ValueError, KeyError, TypeError):
            return ModelResult(
                status="invalid_output",
                error_code="invalid_json_or_schema",
                model=model,
                elapsed_ms=int((time.monotonic() - started) * 1000),
            )

    @staticmethod
    def load_prompt(name: str, project_root: str | Path) -> str:
        candidates = (
            Path(project_root) / "prompts" / name,
            Path(sys.prefix) / "share" / "embodied-daily" / "prompts" / name,
        )
        for path in candidates:
            if path.is_file():
                return path.read_text(encoding="utf-8")
        raise FileNotFoundError(f"找不到提示词文件: {name}")

    @property
    def calls(self) -> int:
        with self._lock:
            return self._calls
