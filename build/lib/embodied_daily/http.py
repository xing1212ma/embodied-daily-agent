from __future__ import annotations

import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Protocol

from .clock import Clock, SystemClock


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes
    url: str
    elapsed_ms: int = 0
    attempts: int = 1

    @property
    def text(self) -> str:
        content_type = self.headers.get("content-type", "")
        charset = "utf-8"
        for part in content_type.split(";")[1:]:
            name, separator, value = part.strip().partition("=")
            if separator and name.lower() == "charset":
                charset = value.strip("\"'")
                break
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


class HttpTransport(Protocol):
    def __call__(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        timeout: float,
        body: bytes | None = None,
    ) -> tuple[int, dict[str, str], bytes]: ...


class HttpError(RuntimeError):
    def __init__(
        self,
        error_code: str,
        message: str,
        *,
        status: int | None = None,
        attempts: int = 1,
        retry_after: float | None = None,
    ):
        self.error_code = error_code
        self.status = status
        self.attempts = attempts
        self.retry_after = retry_after
        super().__init__(message)


class _LimitedRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, maximum: int):
        self.maximum = maximum
        self.count = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.count += 1
        if self.count > self.maximum:
            raise urllib.error.URLError("redirect limit exceeded")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HttpClient:
    def __init__(
        self,
        *,
        timeout: float = 10.0,
        max_retries: int = 2,
        base_delay: float = 0.4,
        max_retry_after: float = 5.0,
        max_response_bytes: int = 3_000_000,
        max_redirects: int = 3,
        clock: Clock | None = None,
        transport: HttpTransport | None = None,
        user_agent: str = "embodied-daily/0.1 (evidence-bound workflow)",
    ):
        self.timeout = timeout
        self.max_retries = max_retries
        self.base_delay = base_delay
        self.max_retry_after = max_retry_after
        self.max_response_bytes = max_response_bytes
        self.max_redirects = max_redirects
        self.clock = clock or SystemClock()
        self.user_agent = user_agent
        self._transport = transport

    def _validate_url(self, url: str) -> None:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise HttpError("invalid_url", "只允许带主机的 HTTP(S) 地址")

    def _urllib_request(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        timeout: float,
        body: bytes | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        opener = urllib.request.build_opener(_LimitedRedirectHandler(self.max_redirects))
        request = urllib.request.Request(url, data=body, method=method, headers=headers)

        def send(target_opener):
            return target_opener.open(request, timeout=timeout)

        try:
            with send(opener) as response:
                hard_limit = max(self.max_response_bytes, 100_000_000)
                body = response.read(hard_limit + 1)
                merged = dict(response.headers.items())
                return int(response.status), merged, body
        except urllib.error.HTTPError as exc:
            hard_limit = max(self.max_response_bytes, 100_000_000)
            body = exc.read(hard_limit + 1)
            merged = dict(exc.headers.items()) if exc.headers else {}
            return int(exc.code), merged, body
        except urllib.error.URLError as exc:
            if isinstance(getattr(exc, "reason", None), ssl.SSLCertVerificationError):
                # Some minimal Windows Python installations do not populate
                # their default CA paths. If a public CA bundle happens to be
                # available, use it with normal certificate verification
                # instead of disabling TLS checks. The project does not
                # require that optional package.
                try:
                    import certifi

                    context = ssl.create_default_context(cafile=certifi.where())
                    verified_opener = urllib.request.build_opener(
                        _LimitedRedirectHandler(self.max_redirects),
                        urllib.request.HTTPSHandler(context=context),
                    )
                    with send(verified_opener) as response:
                        hard_limit = max(self.max_response_bytes, 100_000_000)
                        body = response.read(hard_limit + 1)
                        merged = dict(response.headers.items())
                        return int(response.status), merged, body
                except urllib.error.HTTPError as retry_exc:
                    hard_limit = max(self.max_response_bytes, 100_000_000)
                    body = retry_exc.read(hard_limit + 1)
                    merged = dict(retry_exc.headers.items()) if retry_exc.headers else {}
                    return int(retry_exc.code), merged, body
                except (ImportError, ssl.SSLError):
                    raise exc
            raise
        except (TimeoutError, socket.timeout) as exc:
            raise TimeoutError("request timed out") from exc

    @staticmethod
    def _headers_lower(headers: dict[str, str]) -> dict[str, str]:
        return {key.lower(): str(value) for key, value in headers.items()}

    @staticmethod
    def _parse_retry_after(headers: dict[str, str]) -> float | None:
        raw = headers.get("retry-after")
        if not raw:
            return None
        try:
            return max(0.0, float(raw))
        except ValueError:
            return None

    def request(
        self,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        method: str = "GET",
        body: bytes | None = None,
        timeout: float | None = None,
        max_response_bytes: int | None = None,
    ) -> HttpResponse:
        self._validate_url(url)
        sent_headers = {"User-Agent": self.user_agent, "Accept": "application/json, application/xml, text/xml, */*"}
        if headers:
            sent_headers.update(headers)
        started = time.monotonic()
        attempts = 0
        last_error: HttpError | None = None
        transport = self._transport or self._urllib_request
        request_timeout = timeout if timeout is not None else self.timeout
        response_limit = (
            max_response_bytes
            if max_response_bytes is not None
            else self.max_response_bytes
        )

        while attempts <= self.max_retries:
            attempts += 1
            try:
                if body is None:
                    status, raw_headers, response_body = transport(method, url, sent_headers, request_timeout)
                else:
                    status, raw_headers, response_body = transport(
                        method,
                        url,
                        sent_headers,
                        request_timeout,
                        body,
                    )
            except (TimeoutError, socket.timeout):
                last_error = HttpError("timeout", "请求超时", attempts=attempts)
                if attempts <= self.max_retries:
                    self.clock.sleep(min(self.base_delay * (2 ** (attempts - 1)), 2.0))
                    continue
                raise last_error
            except urllib.error.URLError as exc:
                reason = getattr(exc, "reason", exc)
                if isinstance(reason, (TimeoutError, socket.timeout)):
                    last_error = HttpError("timeout", "请求超时", attempts=attempts)
                    if attempts <= self.max_retries:
                        self.clock.sleep(min(self.base_delay * (2 ** (attempts - 1)), 2.0))
                        continue
                    raise last_error
                raise HttpError("network_error", "网络请求失败", attempts=attempts) from exc
            except OSError as exc:
                raise HttpError("network_error", "网络请求失败", attempts=attempts) from exc

            lower_headers = self._headers_lower(raw_headers)
            if len(response_body) > response_limit:
                raise HttpError("response_too_large", "响应超过大小限制", status=status, attempts=attempts)

            if 200 <= status < 300:
                return HttpResponse(
                    status=status,
                    headers=lower_headers,
                    body=response_body,
                    url=url,
                    elapsed_ms=int((time.monotonic() - started) * 1000),
                    attempts=attempts,
                )

            retry_after = self._parse_retry_after(lower_headers)
            rate_limited = status == 429 or (
                status == 403 and lower_headers.get("x-ratelimit-remaining") == "0"
            )
            transient = rate_limited or 500 <= status <= 599
            code = "rate_limited" if rate_limited else "http_error"
            last_error = HttpError(
                code,
                f"来源返回 HTTP {status}",
                status=status,
                attempts=attempts,
                retry_after=retry_after,
            )
            if transient and attempts <= self.max_retries:
                if retry_after is not None and retry_after > self.max_retry_after:
                    raise last_error
                delay = retry_after if retry_after is not None else min(self.base_delay * (2 ** (attempts - 1)), 2.0)
                self.clock.sleep(delay)
                continue
            raise last_error

        raise last_error or HttpError("network_error", "网络请求失败", attempts=attempts)
