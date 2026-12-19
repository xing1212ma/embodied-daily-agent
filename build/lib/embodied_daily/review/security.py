from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import urllib.parse


class SecurityContext:
    def __init__(self, bound_host: str):
        self.bound_host = bound_host.strip().lower()
        self._secret = secrets.token_bytes(32)

    @staticmethod
    def new_session_id() -> str:
        return secrets.token_urlsafe(32)

    def token_for(self, session_id: str) -> str:
        return hmac.new(
            self._secret,
            session_id.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    def verify_token(self, session_id: str, candidate: str) -> bool:
        if not session_id or not candidate:
            return False
        expected = self.token_for(session_id)
        return hmac.compare_digest(expected, candidate)

    @staticmethod
    def _hostname(host_header: str) -> str:
        value = host_header.strip()
        if value.startswith("["):
            return value[1:].split("]", 1)[0].lower()
        return value.rsplit(":", 1)[0].lower().rstrip(".")

    def host_allowed(self, host_header: str) -> bool:
        if not host_header or any(char in host_header for char in "\r\n/\\ @"):
            return False
        hostname = self._hostname(host_header)
        if hostname in {"localhost", self.bound_host}:
            return True
        try:
            return ipaddress.ip_address(hostname).is_loopback or hostname == self.bound_host
        except ValueError:
            return False

    def origin_allowed(self, origin: str | None, host_header: str) -> bool:
        if origin is None or origin == "":
            return True
        try:
            parsed = urllib.parse.urlsplit(origin)
        except ValueError:
            return False
        if parsed.scheme != "http" or parsed.path not in {"", "/"} or parsed.query:
            return False
        return parsed.netloc.lower() == host_header.strip().lower()

    @staticmethod
    def parse_cookies(header: str) -> dict[str, str]:
        result: dict[str, str] = {}
        for part in header.split(";"):
            name, separator, value = part.strip().partition("=")
            if separator:
                result[name.strip()] = value.strip()
        return result
