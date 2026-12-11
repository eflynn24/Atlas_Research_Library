from __future__ import annotations

from dataclasses import dataclass

from ..config import LibraryConfig
from ..metadata.normalize import Publication
from .rank import rank_score


@dataclass(frozen=True, slots=True)
class SelectionDecision:
    publication: Publication
    score: float
    allocation_category: str
    estimated_storage_bytes: int

    def to_manifest_record(self) -> dict[str, object]:
        record = self.publication.to_manifest_record()
        record["classification"]["primary_category"] = _category_slug(self.allocation_category)
        record["metrics"]["composite_score"] = round(self.score, 8)
        record["selection"].update({"selected": True, "reason": "ranked within storage quota"})
        record["access"]["estimated_size_bytes"] = self.estimated_storage_bytes
        return record


@dataclass(frozen=True, slots=True)
class Rejection:
    canonical_id: str
    reason: str


@dataclass(frozen=True, slots=True)
class SelectionResult:
    selected: tuple[SelectionDecision, ...]
    rejected: tuple[Rejection, ...]
    usage_bytes: dict[str, int]


def _category_slug(category: str) -> str:
    slugs = {
        "Computer Science & Software Engineering": "cs_software",
        "Artificial Intelligence & Machine Learning": "ai_ml",
        "Systems, Networking & Cybersecurity": "systems_networking_security",
        "Statistics & Data Science": "statistics_data_science",
        "Mathematics & Optimization": "mathematics_optimization",
        "Embedded Software & Firmware": "embedded_firmware",
        "Psychology & Computational Neuroscience": "psychology_neuroscience",
        "Robotics & Autonomous Systems": "robotics_autonomy",
        "Mechanical Engineering & CAD": "mechanical_cad",
        "Technical Books & Documentation": "technical_books",
    }
    return slugs.get(category, category.casefold().replace(" ", "_"))


def select_publications(
    publications: list[Publication],
    config: LibraryConfig,
    *,
    max_items: int | None = None,
    current_year: int | None = None,
) -> SelectionResult:
    ranked = sorted(
        ((rank_score(p, config, current_year=current_year), p) for p in publications),
        key=lambda item: (-item[0], item[1].canonical_id),
    )
    usage = {category: 0 for category in config.content_quotas_tb}
    selected: list[SelectionDecision] = []
    rejected: list[Rejection] = []

    for score, publication in ranked:
        if max_items is not None and len(selected) >= max_items:
            rejected.append(Rejection(publication.canonical_id, "max_items_reached"))
            continue
        categories = config.category_for(publication.disciplines)
        if not categories:
            rejected.append(Rejection(publication.canonical_id, "no_configured_discipline"))
            continue
        estimated = publication.estimated_document_bytes or config.default_estimated_document_bytes
        available = [
            category
            for category in categories
            if usage[category] + estimated <= config.quota_bytes(category)
        ]
        if not available:
            rejected.append(Rejection(publication.canonical_id, "storage_quota_exceeded"))
            continue
        # A multi-disciplinary publication is charged to exactly one category.
        # Prefer the category with the largest remaining fraction, then config order.
        category = max(
            available,
            key=lambda value: (
                (config.quota_bytes(value) - usage[value]) / config.quota_bytes(value),
                -list(config.content_quotas_tb).index(value),
            ),
        )
        usage[category] += estimated
        selected.append(SelectionDecision(publication, score, category, estimated))

    return SelectionResult(tuple(selected), tuple(rejected), usage)
