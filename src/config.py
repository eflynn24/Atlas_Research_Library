from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
from typing import Any
import tomllib

import yaml


DEFAULT_QUOTAS_TB: dict[str, float] = {
    "Computer Science & Software Engineering": 1.25,
    "Artificial Intelligence & Machine Learning": 1.00,
    "Systems, Networking & Cybersecurity": 1.00,
    "Statistics & Data Science": 0.75,
    "Mathematics & Optimization": 0.75,
    "Embedded Software & Firmware": 0.50,
    "Psychology & Computational Neuroscience": 0.50,
    "Robotics & Autonomous Systems": 0.50,
    "Mechanical Engineering & CAD": 0.25,
    "Technical Books & Documentation": 0.25,
    "Metadata, Search Indexes & Reserve": 0.75,
}

DEFAULT_ALIASES: dict[str, tuple[str, ...]] = {
    "Computer Science & Software Engineering": ("computer science", "software engineering", "informatics"),
    "Artificial Intelligence & Machine Learning": ("artificial intelligence", "machine learning", "deep learning"),
    "Systems, Networking & Cybersecurity": ("computer networks", "networking", "cybersecurity", "security", "operating systems"),
    "Statistics & Data Science": ("statistics", "data science", "data mining"),
    "Mathematics & Optimization": ("mathematics", "optimization", "operations research"),
    "Embedded Software & Firmware": ("embedded systems", "firmware", "embedded software"),
    "Psychology & Computational Neuroscience": ("psychology", "neuroscience", "computational neuroscience"),
    "Robotics & Autonomous Systems": ("robotics", "autonomous systems", "robotics and automation"),
    "Mechanical Engineering & CAD": ("mechanical engineering", "computer aided design", "cad"),
    "Technical Books & Documentation": ("technical book", "documentation", "textbook"),
}

DEFAULT_SELECTION_WEIGHTS: dict[str, float] = {
    "citations": 0.45,
    "influential_citations": 0.20,
    "open_access": 0.20,
    "recency": 0.15,
}
DEFAULT_PUBLICATION_WEIGHTS: dict[str, float] = {
    "subject_relevance": 0.30,
    "normalized_citation_impact": 0.20,
    "publication_venue": 0.15,
    "technical_depth": 0.10,
    "recency": 0.10,
    "reproducibility": 0.10,
    "foundational_importance": 0.05,
}


@dataclass(frozen=True, slots=True)
class LibraryConfig:
    total_storage_tb: float = 7.5
    quotas_tb: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_QUOTAS_TB))
    category_aliases: dict[str, tuple[str, ...]] = field(default_factory=lambda: dict(DEFAULT_ALIASES))
    default_estimated_document_bytes: int = 8_000_000
    default_estimated_book_bytes: int = 20_000_000
    selection_weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_SELECTION_WEIGHTS))
    publication_scoring_weights: dict[str, float] = field(default_factory=lambda: dict(DEFAULT_PUBLICATION_WEIGHTS))
    subtopics: dict[str, tuple[str, ...]] = field(default_factory=dict)
    priority_venues: dict[str, tuple[str, ...]] = field(default_factory=dict)
    sources: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        quota_sum = sum(self.quotas_tb.values())
        if quota_sum > self.total_storage_tb + 1e-9:
            raise ValueError(f"Configured quotas total {quota_sum} TB, above total {self.total_storage_tb} TB")
        if self.default_estimated_document_bytes <= 0 or self.default_estimated_book_bytes <= 0:
            raise ValueError("default estimated document sizes must be positive")

    @property
    def content_quotas_tb(self) -> dict[str, float]:
        return {
            name: quota
            for name, quota in self.quotas_tb.items()
            if name != "Metadata, Search Indexes & Reserve"
        }

    def quota_bytes(self, category: str) -> int:
        return int(self.quotas_tb[category] * 1_000_000_000_000)

    def category_for(self, disciplines: tuple[str, ...] | list[str]) -> list[str]:
        values = [d.casefold().strip() for d in disciplines]
        result: list[str] = []
        for category in self.content_quotas_tb:
            aliases = (category, *self.category_aliases.get(category, ()))
            if any(alias.casefold() in value or value in alias.casefold() for value in values for alias in aliases):
                result.append(category)
        return result


def load_config(path: str | Path | None = None) -> LibraryConfig:
    project_config = Path(__file__).resolve().parents[1] / "config"
    config_path = Path(path) if path is not None else project_config
    if config_path.is_file() and config_path.suffix.lower() == ".toml":
        with config_path.open("rb") as handle:
            raw = tomllib.load(handle)
        storage = raw.get("storage", {})
        selection = raw.get("selection", {})
        quotas = dict(DEFAULT_QUOTAS_TB)
        quotas.update(storage.get("quotas", {}))
        aliases = dict(DEFAULT_ALIASES)
        aliases.update({name: tuple(values) for name, values in raw.get("category_aliases", {}).items()})
        weights = dict(DEFAULT_SELECTION_WEIGHTS)
        weights.update(selection.get("weights", {}))
        return LibraryConfig(
            total_storage_tb=float(storage.get("total_tb", 7.5)),
            quotas_tb={str(name): float(value) for name, value in quotas.items()},
            category_aliases=aliases,
            default_estimated_document_bytes=int(storage.get("default_estimated_document_bytes", 8_000_000)),
            selection_weights={str(name): float(value) for name, value in weights.items()},
            sources={str(name): dict(value) for name, value in raw.get("sources", {}).items()},
        )

    config_dir = config_path if config_path.is_dir() else config_path.parent

    def read_yaml(name: str) -> dict[str, Any]:
        source = config_dir / name
        if not source.is_file():
            return {}
        with source.open("r", encoding="utf-8") as handle:
            result = yaml.safe_load(handle) or {}
        if not isinstance(result, dict):
            raise ValueError(f"Configuration file must contain a mapping: {source}")
        return result

    subjects = read_yaml("subjects.yaml")
    subtopics_data = read_yaml("subtopics.yaml")
    storage = read_yaml("storage_limits.yaml")
    ranking = read_yaml("ranking_weights.yaml")
    venue_config = read_yaml("priority_venues.yaml")
    source_config = read_yaml("sources.yaml")

    quotas = dict(DEFAULT_QUOTAS_TB)
    quotas.update(storage.get("quotas_tb", {}))
    aliases = dict(DEFAULT_ALIASES)
    for subject in subjects.get("disciplines", []):
        if isinstance(subject, dict) and subject.get("name"):
            aliases[str(subject["name"])] = tuple(str(value) for value in subject.get("aliases", []))
    weights = dict(DEFAULT_SELECTION_WEIGHTS)
    weights.update(ranking.get("selection_weights", {}))
    publication_weights = dict(DEFAULT_PUBLICATION_WEIGHTS)
    publication_weights.update(ranking.get("publication_scoring_weights", {}))
    subtopics = {
        str(category): tuple(str(topic) for topic in topics)
        for category, topics in subtopics_data.items()
        if isinstance(topics, list)
    }
    priority_venues = {
        str(item["category"]): tuple(str(name) for name in item.get("names", []))
        for item in venue_config.get("venues", [])
        if isinstance(item, dict) and item.get("category")
    }
    sources = {str(name): dict(value) for name, value in source_config.get("sources", {}).items()}
    for source in sources.values():
        for environment_key in ("api_key_env", "mailto_env", "email_env"):
            environment_name = source.get(environment_key)
            if environment_name and os.environ.get(str(environment_name)):
                value_key = environment_key.removesuffix("_env")
                source[value_key] = os.environ[str(environment_name)]

    return LibraryConfig(
        total_storage_tb=float(storage.get("total_tb", 7.5)),
        quotas_tb={str(name): float(value) for name, value in quotas.items()},
        category_aliases=aliases,
        default_estimated_document_bytes=int(storage.get("default_estimated_article_bytes", 3_000_000)),
        default_estimated_book_bytes=int(storage.get("estimated_book_bytes", 20_000_000)),
        selection_weights={str(name): float(value) for name, value in weights.items()},
        publication_scoring_weights={str(name): float(value) for name, value in publication_weights.items()},
        subtopics=subtopics,
        priority_venues=priority_venues,
        sources=sources,
    )
