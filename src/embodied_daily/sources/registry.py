from __future__ import annotations

from pathlib import Path

from ..config import AppConfig, SourceSpec
from .arxiv import ArxivConnector
from .base import SourceConnector
from .fixture import FixtureConnector
from .github import GitHubConnector
from .rss import RssConnector


class SourceRegistry:
    def __init__(self, fixture_dir: Path):
        self._connectors: dict[str, SourceConnector] = {
            "arxiv": ArxivConnector(),
            "github": GitHubConnector(),
            "rss": RssConnector(),
            "fixture": FixtureConnector(fixture_dir),
        }

    @classmethod
    def from_config(cls, config: AppConfig) -> "SourceRegistry":
        return cls(config.storage.fixture_dir)

    def connector_for(self, source_type: str) -> SourceConnector:
        try:
            return self._connectors[source_type]
        except KeyError as exc:
            raise ValueError(f"不支持的来源类型: {source_type}") from exc

    def enabled_sources(self, config: AppConfig) -> list[SourceSpec]:
        return [source for source in config.sources if source.enabled]
