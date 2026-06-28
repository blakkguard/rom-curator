from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class FileFinding:
    system: str
    path: Path
    relative_path: str
    parent_folder: str
    filename: str
    stem: str
    extension: str
    raw_stem: str
    normalized_title: str
    region_tags: tuple[str, ...] = ()
    version_tags: tuple[str, ...] = ()
    language_tags: tuple[str, ...] = ()
    info_tags: tuple[str, ...] = ()
    quality_tags: tuple[str, ...] = ()
    bad_tags: tuple[str, ...] = ()
    hack_tags: tuple[str, ...] = ()
    pirate_tags: tuple[str, ...] = ()
    translation_tags: tuple[str, ...] = ()
    beta: bool = False
    already_in_japan_only: bool = False
    recommended_action: str = "keep"
    suggested_destination: Path | None = None
    suggested_rename: str | None = None
    kept_counterpart: str | None = None
    confidence: str = "high"
    reasons: tuple[str, ...] = ()
    is_keep_candidate: bool = False
    duplicate_group_size: int = 1


@dataclass
class DuplicateGroup:
    system: str
    normalized_title: str
    files: list[FileFinding] = field(default_factory=list)
    keep_candidate: FileFinding | None = None
    remove_candidates: list[FileFinding] = field(default_factory=list)
    beta_keep_candidates: list[FileFinding] = field(default_factory=list)
    manual_review_candidates: list[FileFinding] = field(default_factory=list)
    reason: str = ""


@dataclass
class ScanReport:
    root: Path
    systems: list[str]
    files_scanned: int = 0
    files_ignored: int = 0
    inventory: list[FileFinding] = field(default_factory=list)
    duplicate_groups: list[DuplicateGroup] = field(default_factory=list)
    japan_only: list[FileFinding] = field(default_factory=list)
    rename_suggestions: list[FileFinding] = field(default_factory=list)
    remove_candidates: list[FileFinding] = field(default_factory=list)
    remove_candidates_high_confidence: list[FileFinding] = field(default_factory=list)
    remove_candidates_review_first: list[FileFinding] = field(default_factory=list)
    older_versions: list[FileFinding] = field(default_factory=list)
    edition_variants_review: list[FileFinding] = field(default_factory=list)
    regional_duplicates_review: list[FileFinding] = field(default_factory=list)
    safe_rename: list[FileFinding] = field(default_factory=list)
    quarantine_plan: list[FileFinding] = field(default_factory=list)
    quarantine_review_first: list[FileFinding] = field(default_factory=list)
    manual_review: list[FileFinding] = field(default_factory=list)
    beta_keep: list[FileFinding] = field(default_factory=list)
