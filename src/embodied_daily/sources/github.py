from __future__ import annotations

import json
import hashlib
import os
import time
import urllib.parse

from ..clock import Clock, to_utc_iso
from ..config import SourceSpec
from ..http import HttpClient
from ..models import FetchResult, RawRecord
from .base import clean_text, error_result, success_result


class GitHubConnector:
    @staticmethod
    def _readme(
        full_name: str,
        http: HttpClient,
        clock: Clock,
        spec: SourceSpec,
    ) -> tuple[str, str, str, str]:
        if not spec.options.get("fetch_readme", True) or "/" not in full_name:
            return "", "", "", ""
        owner, repo = full_name.split("/", 1)
        url = (
            "https://raw.githubusercontent.com/"
            + urllib.parse.quote(owner, safe="")
            + "/"
            + urllib.parse.quote(repo, safe="")
            + "/HEAD/README.md"
        )
        try:
            response = http.request(
                url,
                headers={"Accept": "text/plain, text/markdown;q=0.9"},
            )
            return (
                clean_text(response.text, 16000),
                url,
                hashlib.sha256(response.body).hexdigest(),
                to_utc_iso(clock.now_utc()),
            )
        except Exception:
            return "", "", "", ""

    def fetch(self, spec: SourceSpec, http: HttpClient, clock: Clock) -> FetchResult:
        started = time.monotonic()
        params = {
            "q": spec.query,
            "sort": str(spec.options.get("sort", "updated")),
            "order": str(spec.options.get("order", "desc")),
            "per_page": str(spec.max_results),
        }
        url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(params)
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        token = os.environ.get(str(spec.options.get("token_env", "EMBODIED_DAILY_GITHUB_TOKEN")), "")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            response = http.request(url, headers=headers)
            payload = json.loads(response.text)
            if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
                raise ValueError("GitHub 响应缺少 items")
            records: list[RawRecord] = []
            for repo in payload["items"][: spec.max_results]:
                if not isinstance(repo, dict):
                    continue
                full_name = clean_text(str(repo.get("full_name", "")), 300)
                description = clean_text(str(repo.get("description") or ""), 8000)
                license_info = repo.get("license") if isinstance(repo.get("license"), dict) else {}
                topics = tuple(str(topic) for topic in repo.get("topics", []) if isinstance(topic, str))
                readme_excerpt, readme_url, readme_sha256, readme_fetched_at = self._readme(
                    full_name,
                    http,
                    clock,
                    spec,
                )
                records.append(
                    RawRecord(
                        source_id=spec.id,
                        source_type="github",
                        source_name=spec.name,
                        content_type="project",
                        original_id=str(repo.get("id", full_name)),
                        title=full_name,
                        description=description,
                        raw_excerpt=description,
                        url=str(repo.get("html_url", "")),
                        published_at=str(repo.get("created_at", "")),
                        updated_at=str(repo.get("pushed_at") or repo.get("updated_at") or ""),
                        authors=(full_name.split("/", 1)[0],) if "/" in full_name else (),
                        tags=topics,
                        metadata={
                            "full_name": full_name,
                            "stargazers_count": int(repo.get("stargazers_count") or 0),
                            "forks_count": int(repo.get("forks_count") or 0),
                            "language": repo.get("language") or "",
                            "license": license_info.get("spdx_id") or "",
                            "archived": bool(repo.get("archived", False)),
                            "repository_created_at": repo.get("created_at") or "",
                            "repository_updated_at": repo.get("updated_at") or "",
                            "pushed_at": repo.get("pushed_at") or "",
                            "readme_excerpt": readme_excerpt,
                            "readme_url": readme_url,
                            "readme_fetched": bool(readme_excerpt),
                            "readme_sha256": readme_sha256,
                            "readme_fetched_at": readme_fetched_at,
                        },
                    )
                )
            return success_result(
                spec,
                records,
                started,
                (url,),
                response.attempts,
                clock,
                hashlib.sha256(response.body).hexdigest(),
            )
        except Exception as exc:
            return error_result(spec, exc, started, (url,))
