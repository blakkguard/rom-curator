from __future__ import annotations

import json
import re
import shutil
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from .models import DuplicateGroup, FileFinding, ScanReport


SYSTEMS = {
    "nes": {
        "extensions": {".nes", ".fds", ".zip", ".7z"},
        "archive_extensions": {".zip", ".7z"},
        "suffix_markers": {"# NES"},
    },
    "snes": {
        "extensions": {".smc", ".sfc", ".zip", ".7z"},
        "archive_extensions": {".zip", ".7z"},
        "suffix_markers": {"# SNES"},
    },
    "genesis": {
        "extensions": {".gen", ".md", ".bin", ".smd", ".sms", ".gg", ".zip", ".7z"},
        "archive_extensions": {".zip", ".7z"},
        "suffix_markers": {"# GENESIS", "# GEN"},
    },
    "gbx": {
        "extensions": {".gb", ".gbc", ".zip", ".7z"},
        "archive_extensions": {".zip", ".7z"},
        "suffix_markers": {"# GB", "# GBC", "# GBX"},
    },
    "gba": {
        "extensions": {".gba", ".zip", ".7z"},
        "archive_extensions": {".zip", ".7z"},
        "suffix_markers": {"# GBA"},
    },
    "n64": {
        "extensions": {".z64", ".n64", ".v64", ".zip", ".7z"},
        "archive_extensions": {".zip", ".7z"},
        "suffix_markers": {"# N64"},
    },
}

ALL_ROM_EXTENSIONS = {
    ".nes",
    ".fds",
    ".smc",
    ".sfc",
    ".gen",
    ".md",
    ".bin",
    ".smd",
    ".sms",
    ".gg",
    ".gb",
    ".gbc",
    ".gba",
    ".z64",
    ".n64",
    ".v64",
}

BRACKET_RE = re.compile(r"\[([^\]]+)\]")
PAREN_RE = re.compile(r"\(([^)]*)\)")
LENGTHY_LANG_RE = re.compile(r"^[a-z]{2,3}(?:,[a-z]{2,3})+$", re.IGNORECASE)

ENGLISH_CODES = {"u", "us", "usa", "e", "eu", "europe", "world", "en", "eng", "english"}
JAPANESE_CODES = {"j", "jpn", "japan", "jp"}
REGION_PRIORITY = {
    "usa": 0,
    "us": 0,
    "u": 0,
    "ue": 1,
    "u,e": 1,
    "usa,europe": 1,
    "world": 2,
    "eu": 3,
    "europe": 3,
    "e": 3,
    "jue": 4,
    "uje": 4,
    "ju": 4,
    "uj": 4,
    "japan": 5,
    "j": 5,
    "jpn": 5,
}


def scan(root: Path, systems: list[str]) -> ScanReport:
    report = ScanReport(root=root, systems=systems)
    parsed: list[FileFinding] = []

    for system in systems:
        system_root = root / system
        if not system_root.exists():
            continue

        for path in sorted(p for p in system_root.rglob("*") if p.is_file()):
            if path.suffix.lower() not in SYSTEMS[system]["extensions"]:
                report.files_ignored += 1
                continue
            parsed.append(parse_file(root, system, path))
            report.files_scanned += 1

    grouped: dict[tuple[str, str], list[FileFinding]] = defaultdict(list)
    for record in parsed:
        grouped[(record.system, record.normalized_title)].append(record)

    resolved: list[FileFinding] = []
    duplicate_groups: list[DuplicateGroup] = []
    for (system, normalized_title), group in sorted(grouped.items()):
        keep_candidate = select_keep_candidate(system, group)
        updated_group = [
            apply_recommendation(
                record,
                keep_candidate=keep_candidate,
                group=group,
            )
            for record in group
        ]
        for record in updated_group:
            record = replace(
                record,
                is_keep_candidate=(record.path == keep_candidate.path),
                duplicate_group_size=len(group),
            )
            resolved.append(record)

        remove_candidates = [r for r in updated_group if r.recommended_action == "remove_candidate"]
        beta_keep_candidates = [r for r in updated_group if r.recommended_action == "beta_keep"]
        manual_review_candidates = [r for r in updated_group if r.recommended_action == "manual_review"]

        if len(group) > 1:
            duplicate_groups.append(
                DuplicateGroup(
                    system=system,
                    normalized_title=normalized_title,
                    files=sorted(updated_group, key=lambda r: r.relative_path),
                    keep_candidate=next((r for r in updated_group if r.path == keep_candidate.path), None),
                    remove_candidates=remove_candidates,
                    beta_keep_candidates=beta_keep_candidates,
                    manual_review_candidates=manual_review_candidates,
                    reason="same normalized title after cleanup rules",
                )
            )

    resolved.sort(key=lambda r: (r.system, r.relative_path))
    report.inventory = resolved
    report.duplicate_groups = sorted(duplicate_groups, key=lambda g: (g.system, g.normalized_title))
    report.remove_candidates = sorted(
        [r for r in resolved if r.recommended_action == "remove_candidate"],
        key=lambda r: (r.system, r.relative_path),
    )
    report.remove_candidates_high_confidence = sorted(
        [r for r in report.remove_candidates if r.confidence == "high"],
        key=lambda r: (r.system, r.relative_path),
    )
    report.remove_candidates_review_first = sorted(
        [r for r in report.remove_candidates if r.confidence != "high"],
        key=lambda r: (r.system, r.relative_path),
    )
    report.older_versions = sorted(
        [r for r in report.remove_candidates if "older_version" in r.reasons],
        key=lambda r: (r.system, r.relative_path),
    )
    report.quarantine_plan = list(report.remove_candidates_high_confidence)
    report.japan_only = sorted(
        [r for r in resolved if r.recommended_action in {"move_to_japan_only", "keep_in_japan_only"}],
        key=lambda r: (r.system, r.relative_path),
    )
    report.manual_review = sorted(
        [r for r in resolved if r.recommended_action == "manual_review"],
        key=lambda r: (r.system, r.relative_path),
    )
    report.beta_keep = sorted(
        [r for r in resolved if r.recommended_action == "beta_keep"],
        key=lambda r: (r.system, r.relative_path),
    )
    report.edition_variants_review = sorted(
        [r for r in report.manual_review if "edition_variant" in r.reasons],
        key=lambda r: (r.system, r.relative_path),
    )
    report.regional_duplicates_review = sorted(
        [r for r in report.manual_review if "regional_duplicate" in r.reasons],
        key=lambda r: (r.system, r.relative_path),
    )
    report.safe_rename = sorted(
        [r for r in resolved if r.recommended_action == "rename_candidate"],
        key=lambda r: (r.system, r.relative_path),
    )
    report.rename_suggestions = list(report.safe_rename)
    report.quarantine_review_first = list(report.older_versions)
    # Preserve a stable order for the inventory export.
    report.inventory = sorted(report.inventory, key=lambda r: (r.system, r.relative_path))

    return report


def parse_file(root: Path, system: str, path: Path) -> FileFinding:
    relative_path = str(path.relative_to(root))
    parent_folder = path.parent.name
    already_in_japan_only = any(part.lower() == "japan_only" for part in path.relative_to(root).parts)
    raw_stem = strip_container_and_system_suffix(system, path)
    stem = raw_stem
    normalized_title = normalize_title(raw_stem)

    region_tags, version_tags, language_tags, info_tags, quality_tags, bad_tags, hack_tags, pirate_tags, translation_tags, beta = (
        extract_tags(raw_stem)
    )
    suggested_rename = build_suggested_rename(path, raw_stem)

    return FileFinding(
        system=system,
        path=path,
        relative_path=relative_path,
        parent_folder=parent_folder,
        filename=path.name,
        stem=stem,
        extension=path.suffix.lower(),
        raw_stem=raw_stem,
        normalized_title=normalized_title,
        region_tags=tuple(region_tags),
        version_tags=tuple(version_tags),
        language_tags=tuple(language_tags),
        info_tags=tuple(info_tags),
        quality_tags=tuple(quality_tags),
        bad_tags=tuple(bad_tags),
        hack_tags=tuple(hack_tags),
        pirate_tags=tuple(pirate_tags),
        translation_tags=tuple(translation_tags),
        beta=beta,
        already_in_japan_only=already_in_japan_only,
        recommended_action="keep",
        suggested_destination=None,
        suggested_rename=suggested_rename,
        confidence="high",
        reasons=(),
        is_keep_candidate=False,
        duplicate_group_size=1,
        kept_counterpart=None,
    )


def analyze_file(system: str, path: Path) -> FileFinding:
    root = path.parents[1] if len(path.parents) > 1 else path.parent
    parsed = parse_file(root, system, path)
    keep_candidate = parsed
    return apply_recommendation(parsed, keep_candidate=keep_candidate, group=[parsed])


def strip_container_and_system_suffix(system: str, path: Path) -> str:
    name = path.name
    lower_name = name.lower()
    for archive_ext in sorted(SYSTEMS[system]["archive_extensions"], key=len, reverse=True):
        if lower_name.endswith(archive_ext):
            base = name[: -len(archive_ext)]
            suffixes = path.suffixes
            inner_ext = suffixes[-2].lower() if len(suffixes) >= 2 else ""
            if inner_ext in ALL_ROM_EXTENSIONS:
                name = base[: -len(inner_ext)]
            else:
                name = base
            break
    else:
        name = path.stem

    for marker in SYSTEMS[system]["suffix_markers"]:
        if name.endswith(marker):
            name = name[: -len(marker)].rstrip()
    return re.sub(r"\s+", " ", name).strip()


def normalize_title(stem: str) -> str:
    title = BRACKET_RE.sub("", stem)
    title = PAREN_RE.sub(lambda m: f" {normalize_disc_tag(m.group(1))}" if is_disc_tag(m.group(1)) else "", title)
    title = re.sub(r"\s+", " ", title).strip()
    return title.lower()


def extract_tags(stem: str):
    region_tags: list[str] = []
    version_tags: list[str] = []
    language_tags: list[str] = []
    info_tags: list[str] = []
    quality_tags: list[str] = []
    bad_tags: list[str] = []
    hack_tags: list[str] = []
    pirate_tags: list[str] = []
    translation_tags: list[str] = []
    beta = False

    for tag in PAREN_RE.findall(stem):
        clean = " ".join(tag.split())
        lower = clean.lower()
        if is_beta_tag(lower):
            beta = True
            info_tags.append(clean)
            continue
        if is_region_tag(lower):
            region_tags.append(clean)
            continue
        if is_version_tag(lower):
            version_tags.append(clean)
            continue
        if is_language_tag(lower):
            language_tags.extend(normalize_language_tag(clean))
            continue
        if is_disc_tag(clean):
            version_tags.append(normalize_disc_tag(clean))
            continue
        info_tags.append(clean)

    for tag in BRACKET_RE.findall(stem):
        clean = " ".join(tag.split())
        lower = clean.lower()
        if lower == "!":
            quality_tags.append("!")
            continue
        if lower.startswith("b"):
            bad_tags.append(clean)
            continue
        if lower.startswith("h"):
            hack_tags.append(clean)
            continue
        if lower.startswith("p"):
            pirate_tags.append(clean)
            continue
        if lower.startswith("o") or lower.startswith("f") or lower.startswith("a"):
            quality_tags.append(clean)
            continue
        if lower.startswith("t+") or lower.startswith("t-"):
            translation_tags.append(normalize_translation_tag(clean))
            continue
        if lower == "c" or lower == "s":
            info_tags.append(clean.upper())
            continue
        info_tags.append(clean)

    return (
        region_tags,
        version_tags,
        language_tags,
        info_tags,
        quality_tags,
        bad_tags,
        hack_tags,
        pirate_tags,
        translation_tags,
        beta,
    )


def is_beta_tag(tag: str) -> bool:
    return bool(re.fullmatch(r"beta(?:\s*\d+)?", tag)) or tag in {"proto", "prototype"}


def is_region_tag(tag: str) -> bool:
    tokens = [part for part in re.split(r"[,/\s]+", tag.lower()) if part]
    if not tokens:
        return False
    if len(tokens) == 1:
        token = tokens[0]
        if token in REGION_PRIORITY:
            return True
        if token in {"ue", "ju", "uj", "jue", "uje"}:
            return True
    return all(token in ENGLISH_CODES.union(JAPANESE_CODES) or token in {"ue", "ju", "uj", "jue", "uje"} for token in tokens)


def is_version_tag(tag: str) -> bool:
    lower = tag.lower()
    return bool(
        re.fullmatch(r"rev\s*0+\d*", lower)
        or re.fullmatch(r"rev\d+", lower)
        or re.fullmatch(r"v\d+(?:\.\d+)*", lower)
        or re.fullmatch(r"cd\s*\d+", lower)
        or re.fullmatch(r"disc\s*\d+", lower)
    )


def is_disc_tag(tag: str) -> bool:
    lower = tag.lower()
    return bool(re.fullmatch(r"(?:cd|disc)\s*\d+", lower))


def normalize_disc_tag(tag: str) -> str:
    lower = " ".join(tag.split()).lower()
    return lower


def is_language_tag(tag: str) -> bool:
    lower = tag.lower()
    return bool(
        re.fullmatch(r"m\d+", lower)
        or LENGTHY_LANG_RE.fullmatch(lower)
        or lower in {"en", "eng", "english", "fr", "de", "es", "it", "nl", "pt", "sv", "no", "da", "fi", "pl", "ru", "rus", "chi", "chs", "cht", "jpn"}
    )


def normalize_language_tag(tag: str) -> list[str]:
    clean = " ".join(tag.split())
    lower = clean.lower()
    if re.fullmatch(r"m\d+", lower):
        return [clean.upper()]
    if LENGTHY_LANG_RE.fullmatch(lower):
        return [part.upper() for part in re.split(r"[,\s]+", clean) if part]
    return [clean]


def normalize_translation_tag(tag: str) -> str:
    return " ".join(tag.split()).replace("T+ ", "T+").replace("T- ", "T-")


def build_suggested_rename(path: Path, raw_stem: str) -> str | None:
    cleaned = raw_stem
    cleaned = re.sub(r"\s*\[!\]\s*", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*\((?:rev\s*0+\d*|rev\d+)\)\s*", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    renamed = f"{cleaned}{path.suffix.lower()}"
    if renamed == path.name:
        return None
    return renamed


def region_category(record: FileFinding) -> str:
    tokens = region_token_set(record.region_tags)
    if not tokens:
        return "none"
    if tokens <= JAPANESE_CODES:
        return "japan"
    if tokens <= ENGLISH_CODES:
        if {"e", "eu", "europe"} & tokens:
            if {"u", "us", "usa"} & tokens:
                return "ue"
            return "europe"
        if {"u", "us", "usa"} & tokens:
            return "usa"
        if {"world"} & tokens:
            return "world"
    if tokens & JAPANESE_CODES and tokens & ENGLISH_CODES:
        return "j_mixed"
    if tokens in ({"ue"}, {"u", "e"}, {"usa", "europe"}):
        return "ue"
    if tokens == {"world"}:
        return "world"
    if tokens & {"eu", "europe", "e"}:
        return "europe"
    if tokens & {"jue", "uje", "ju", "uj"}:
        return "j_mixed"
    return "other"


def select_keep_candidate(system: str, group: list[FileFinding]) -> FileFinding:
    if system == "gbx":
        gbc_candidates = [record for record in group if record.extension == ".gbc"]
        if gbc_candidates:
            return sorted(gbc_candidates, key=keep_sort_key)[0]
    return sorted(group, key=keep_sort_key)[0]


def keep_sort_key(record: FileFinding):
    category_rank = 0 if is_clean_copy(record) else 2
    if record.beta:
        category_rank = 1 if category_rank == 0 else 2
    region_rank = keep_region_rank(record)
    version_key = version_sort_key(record.version_tags)
    gbx_rank = gbx_keep_rank(record)
    bang_rank = 1 if "!" in record.quality_tags else 0
    return (category_rank, gbx_rank, region_rank, version_key, bang_rank, record.filename.lower())


def gbx_keep_rank(record: FileFinding) -> int:
    if record.system != "gbx":
        return 0
    has_c = "C" in record.info_tags
    has_s = "S" in record.info_tags
    if record.extension == ".gbc" and has_c:
        return 0
    if record.extension == ".gbc":
        return 1
    if record.extension == ".gb" and has_c:
        return 2
    if record.extension == ".gb" and has_s:
        return 3
    if record.extension == ".gb":
        return 4
    return 5


def version_sort_key(version_tags: tuple[str, ...]) -> tuple[int, ...]:
    if not version_tags:
        return (0,)
    highest: tuple[int, ...] = (0,)
    for tag in version_tags:
        match = re.search(r"(?:v|rev)\s*0*(\d+(?:\.\d+)*)", tag.lower())
        if match:
            parts = tuple(int(part) for part in match.group(1).split("."))
            if parts > highest:
                highest = parts
    return tuple(-part for part in highest)


def keep_region_rank(record: FileFinding) -> int:
    tokens = region_token_set(record.region_tags)
    if not tokens:
        return 99
    if tokens <= ENGLISH_CODES and tokens & {"u", "us", "usa"}:
        if tokens & {"e", "eu", "europe"}:
            return 1
        return 0
    if tokens in ({"ue"}, {"u", "e"}, {"usa", "europe"}):
        return 1
    if tokens == {"world"}:
        return 2
    if tokens & {"eu", "europe", "e"}:
        return 3
    if tokens & {"jue", "uje", "ju", "uj"}:
        return 4
    if tokens <= JAPANESE_CODES:
        return 5
    return 6


def apply_recommendation(
    record: FileFinding,
    keep_candidate: FileFinding,
    group: list[FileFinding],
) -> FileFinding:
    action = "keep"
    reasons: list[str] = []

    if record.already_in_japan_only:
        action = "keep_in_japan_only"
        reasons.append("already_in_japan_only")
    else:
        action, reasons = classify_action(record, group)

    group_kind = classify_duplicate_group(group)
    if (
        not record.already_in_japan_only
        and record.system == "gbx"
        and record.extension == ".gb"
        and any(candidate.extension == ".gbc" for candidate in group)
    ):
        action = "remove_candidate"
        reasons = ["gbc_version_preferred"]
    elif group_kind == "older_versions" and record.path != keep_candidate.path and action in {"keep", "rename_candidate"} and len(group) > 1:
        action = "remove_candidate"
        reasons = ["older_version"]
    elif group_kind in {"edition_variants_review", "regional_duplicates_review"} and record.path != keep_candidate.path and action in {"keep", "rename_candidate"} and len(group) > 1:
        action = "manual_review"
        reasons = ["edition_variant" if group_kind == "edition_variants_review" else "regional_duplicate"]

    suggested_destination = None
    if action == "move_to_japan_only":
        suggested_destination = record.path.parent / "japan_only" / record.filename
    elif action == "keep_in_japan_only":
        suggested_destination = None

    suggested_rename = record.suggested_rename if action == "rename_candidate" else None

    confidence = "high"
    kept_counterpart = None
    if action == "remove_candidate":
        kept_counterpart = keep_candidate.relative_path
        confidence = removal_confidence(record, group, reasons, keep_candidate)
    elif action == "manual_review":
        confidence = "review_first"
    elif action == "beta_keep":
        confidence = "high"

    return replace(
        record,
        recommended_action=action,
        suggested_destination=suggested_destination,
        suggested_rename=suggested_rename,
        kept_counterpart=kept_counterpart,
        confidence=confidence,
        reasons=tuple(
            dict.fromkeys(
                reasons
                + [
                    reason
                    for reason in build_reasons(record, action)
                    if not (action == "remove_candidate" and reasons and reason == "duplicate_group_or_cleanup")
                ]
            )
        ),
    )


def classify_action(record: FileFinding, group: list[FileFinding]) -> tuple[str, list[str]]:
    clean_copy_exists = any(is_clean_copy(candidate) and candidate.path != record.path for candidate in group)
    clean_english_copy_exists = any(
        is_clean_copy(candidate)
        and candidate.path != record.path
        and not is_japan_only_region(candidate.region_tags)
        for candidate in group
    )
    if record.already_in_japan_only:
        return "keep_in_japan_only", ["already_in_japan_only"]
    if record.beta:
        return "beta_keep", ["beta_or_prototype"]
    if record.bad_tags:
        return (
            "remove_candidate" if clean_copy_exists else "manual_review",
            ["bad_dump"] if clean_copy_exists else ["bad_dump_no_clear_counterpart"],
        )
    if record.translation_tags:
        if translation_is_english(record.translation_tags):
            if is_japan_only_region(record.region_tags):
                return "manual_review", ["english_translation_of_japan_only"]
            return "keep", []
        if clean_english_copy_exists:
            return "remove_candidate", ["non_english_translation"]
        return "manual_review", ["non_english_translation_no_clear_counterpart"]
    if record.hack_tags:
        return (
            "remove_candidate" if clean_copy_exists else "manual_review",
            ["hack_variant"] if clean_copy_exists else ["hack_variant_no_clear_counterpart"],
        )
    if record.pirate_tags:
        return (
            "remove_candidate" if clean_copy_exists else "manual_review",
            ["pirate_variant"] if clean_copy_exists else ["pirate_variant_no_clear_counterpart"],
        )
    if has_alternate_dump(record):
        return ("remove_candidate" if clean_copy_exists else "manual_review"), [
            "alternate_dump" if clean_copy_exists else "alternate_dump_no_clear_counterpart"
        ]
    if has_overdump_or_fixed(record):
        if any(tag.startswith("o") for tag in record.quality_tags):
            quality_reason = "overdump"
        elif any(tag.startswith("f") for tag in record.quality_tags):
            quality_reason = "fixed_variant"
        else:
            quality_reason = "alternate_dump"
        return ("remove_candidate" if clean_copy_exists else "manual_review"), [
            quality_reason if clean_copy_exists else f"{quality_reason}_no_clear_counterpart"
        ]
    if is_japan_only_region(record.region_tags):
        return "move_to_japan_only", ["japan_only"]
    if record.suggested_rename:
        return "rename_candidate", ["safe_rename"]
    return "keep", []


def classify_duplicate_group(group: list[FileFinding]) -> str:
    if len(group) < 2:
        return "none"
    if is_older_version_group(group):
        return "older_versions"
    if has_region_family_variation(group):
        return "regional_duplicates_review"
    if has_edition_variant_markers(group):
        return "edition_variants_review"
    return "edition_variants_review"


def build_reasons(record: FileFinding, action: str) -> list[str]:
    reasons: list[str] = []
    if record.bad_tags and action != "remove_candidate":
        reasons.append("bad_dump")
    if record.hack_tags and action != "remove_candidate":
        reasons.append("hack_variant")
    if record.pirate_tags and action != "remove_candidate":
        reasons.append("pirate_variant")
    if record.translation_tags and action != "remove_candidate":
        reasons.append("translation_tag")
    if record.beta:
        reasons.append("beta")
    if is_japan_only_region(record.region_tags):
        reasons.append("japan_only_region")
    if record.already_in_japan_only:
        reasons.append("already_in_japan_only")
    if record.suggested_rename and action == "rename_candidate":
        reasons.append("safe_rename_available")
    if action == "remove_candidate" and not reasons:
        reasons.append("duplicate_group_or_cleanup")
    return reasons


def is_older_version_group(group: list[FileFinding]) -> bool:
    if len(group) < 2:
        return False
    if len({record_variant_signature(record) for record in group}) != 1:
        return False
    version_labels = {record_version_label(record) for record in group if record.version_tags}
    return len(version_labels) >= 2


def has_region_family_variation(group: list[FileFinding]) -> bool:
    return len({region_category(record) for record in group}) > 1


def has_edition_variant_markers(group: list[FileFinding]) -> bool:
    signatures = {record_variant_signature(record) for record in group}
    return len(signatures) > 1


def record_version_label(record: FileFinding) -> tuple[str, ...]:
    return tuple(sorted(tag.lower() for tag in record.version_tags))


def record_variant_signature(record: FileFinding) -> tuple:
    return (
        record.normalized_title,
        region_category(record),
        tuple(sorted(tag.lower() for tag in record.info_tags)),
        tuple(sorted(tag.lower() for tag in record.language_tags)),
        tuple(sorted(tag.lower() for tag in record.translation_tags)),
        tuple(sorted(tag.lower() for tag in record.bad_tags)),
        tuple(sorted(tag.lower() for tag in record.hack_tags)),
        tuple(sorted(tag.lower() for tag in record.pirate_tags)),
    )


def has_alternate_dump(record: FileFinding) -> bool:
    return any(tag.startswith("a") for tag in record.quality_tags)


def removal_confidence(
    record: FileFinding,
    group: list[FileFinding],
    reasons: list[str],
    keep_candidate: FileFinding,
) -> str:
    reason_set = set(reasons)
    if "gbc_version_preferred" in reason_set:
        return "high"
    if "bad_dump" in reason_set or "hack_variant" in reason_set or "pirate_variant" in reason_set:
        return "high"
    if "non_english_translation" in reason_set and any(
        is_clean_copy(candidate)
        and candidate.path != record.path
        and not is_japan_only_region(candidate.region_tags)
        for candidate in group
    ):
        return "high"
    if "alternate_dump" in reason_set:
        return "high"
    if record.system == "gbx" and record.extension == ".gb":
        has_gbc_with_c = any(candidate.extension == ".gbc" and "C" in candidate.info_tags for candidate in group)
        return "high" if has_gbc_with_c else "review_first"
    return "review_first"


def has_overdump_or_fixed(record: FileFinding) -> bool:
    return any(tag.startswith("o") or tag.startswith("f") or tag.startswith("a") for tag in record.quality_tags)


def is_clean_copy(record: FileFinding) -> bool:
    return not (
        record.bad_tags
        or record.hack_tags
        or record.pirate_tags
        or record.translation_tags
        or has_overdump_or_fixed(record)
    )


def is_japan_only_region(region_tags: tuple[str, ...]) -> bool:
    tokens = region_token_set(region_tags)
    if not tokens:
        return False
    if tokens & ENGLISH_CODES:
        return False
    return tokens <= JAPANESE_CODES


def gbx_version_preferred(record: FileFinding, group: list[FileFinding]) -> bool:
    if record.system != "gbx" or record.extension != ".gb":
        return False
    return any(candidate.extension == ".gbc" for candidate in group)


def region_token_set(region_tags: tuple[str, ...]) -> set[str]:
    tokens: set[str] = set()
    for tag in region_tags:
        tokens.update(part.lower() for part in re.split(r"[,/\s]+", tag) if part)
    return tokens


def translation_is_english(translation_tags: tuple[str, ...]) -> bool:
    languages = {normalize_translation_language(tag) for tag in translation_tags}
    return bool(languages) and all(lang in ENGLISH_CODES for lang in languages)


def normalize_translation_language(tag: str) -> str:
    lower = tag.lower()
    if "+" in lower:
        lower = lower.split("+", 1)[1]
    elif "-" in lower:
        lower = lower.split("-", 1)[1]
    return lower.strip()


def record_to_dict(record: FileFinding) -> dict:
    return {
        "system": record.system,
        "path": str(record.path),
        "relative_path": record.relative_path,
        "parent_folder": record.parent_folder,
        "filename": record.filename,
        "stem": record.stem,
        "extension": record.extension,
        "normalized_title": record.normalized_title,
        "region_tags": list(record.region_tags),
        "version_tags": list(record.version_tags),
        "language_tags": list(record.language_tags),
        "info_tags": list(record.info_tags),
        "quality_tags": list(record.quality_tags),
        "bad_tags": list(record.bad_tags),
        "hack_tags": list(record.hack_tags),
        "pirate_tags": list(record.pirate_tags),
        "translation_tags": list(record.translation_tags),
        "beta": record.beta,
        "already_in_japan_only": record.already_in_japan_only,
        "recommended_action": record.recommended_action,
        "recommended_destination": str(record.suggested_destination) if record.suggested_destination else None,
        "suggested_rename": record.suggested_rename,
        "kept_counterpart": record.kept_counterpart,
        "confidence": record.confidence,
        "reasons": list(record.reasons),
    }


def duplicate_group_to_dict(group: DuplicateGroup) -> dict:
    return {
        "system": group.system,
        "normalized_title": group.normalized_title,
        "files": [record_to_dict(record) for record in group.files],
        "keep_candidate": record_to_dict(group.keep_candidate) if group.keep_candidate else None,
        "remove_candidates": [record_to_dict(record) for record in group.remove_candidates],
        "beta_keep_candidates": [record_to_dict(record) for record in group.beta_keep_candidates],
        "manual_review_candidates": [record_to_dict(record) for record in group.manual_review_candidates],
        "reason": group.reason,
    }


def compute_summary(report: ScanReport) -> dict:
    inventory = report.inventory
    system_counts = Counter(record.system for record in inventory)
    extension_counts = Counter(record.extension for record in inventory)
    region_counts = Counter(region_category(record) for record in inventory)
    action_counts = Counter(record.recommended_action for record in inventory)
    tag_counts = Counter()
    for record in inventory:
        if record.region_tags:
            tag_counts["region"] += 1
        if record.version_tags:
            tag_counts["version"] += 1
        if record.language_tags:
            tag_counts["language"] += 1
        if record.info_tags:
            tag_counts["info"] += 1
        if record.quality_tags:
            tag_counts["quality"] += 1
        if record.bad_tags:
            tag_counts["bad"] += 1
        if record.hack_tags:
            tag_counts["hack"] += 1
        if record.pirate_tags:
            tag_counts["pirate"] += 1
        if record.translation_tags:
            tag_counts["translation"] += 1
        if record.beta:
            tag_counts["beta"] += 1
        if record.already_in_japan_only:
            tag_counts["already_in_japan_only"] += 1

    return {
        "root": str(report.root),
        "systems": dict(sorted(system_counts.items())),
        "extensions": dict(sorted(extension_counts.items())),
        "regions": dict(sorted(region_counts.items())),
        "recommended_actions": dict(sorted(action_counts.items())),
        "tag_types": dict(sorted(tag_counts.items())),
        "files_scanned": report.files_scanned,
        "files_ignored": report.files_ignored,
        "duplicate_groups": len(report.duplicate_groups),
        "quarantine_candidates": len(report.quarantine_plan),
        "older_versions": len(report.older_versions),
        "edition_variants_review": len(report.edition_variants_review),
        "regional_duplicates_review": len(report.regional_duplicates_review),
        "safe_rename_candidates": len(report.rename_suggestions),
        "beta_prototype_files": len(report.beta_keep),
        "japan_only_files_sorted": len(report.japan_only),
    }


def report_to_dict(report: ScanReport) -> dict:
    return {
        "summary": compute_summary(report),
        "inventory": [record_to_dict(record) for record in report.inventory],
        "duplicate_groups": [duplicate_group_to_dict(group) for group in report.duplicate_groups],
        "remove_candidates": [record_to_dict(record) for record in report.remove_candidates],
        "remove_candidates_high_confidence": [record_to_dict(record) for record in report.remove_candidates_high_confidence],
        "remove_candidates_review_first": [record_to_dict(record) for record in report.remove_candidates_review_first],
        "older_versions": [record_to_dict(record) for record in report.older_versions],
        "edition_variants_review": [record_to_dict(record) for record in report.edition_variants_review],
        "regional_duplicates_review": [record_to_dict(record) for record in report.regional_duplicates_review],
        "safe_rename": [record_to_dict(record) for record in report.safe_rename],
        "rename_suggestions": [record_to_dict(record) for record in report.rename_suggestions],
        "japan_only": [record_to_dict(record) for record in report.japan_only],
        "manual_review": [record_to_dict(record) for record in report.manual_review],
        "beta": [record_to_dict(record) for record in report.beta_keep],
    }


def write_reports(report: ScanReport, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    payload = report_to_dict(report)
    summary_payload = {**payload["summary"], "scan_timestamp": timestamp}
    inventory_payload = {
        "summary": summary_payload,
        "inventory": payload["inventory"],
    }
    quarantine_payload = {
        "summary": summary_payload,
        "quarantine_plan": [record_to_quarantine_entry(record) for record in report.quarantine_plan],
        "quarantine_review_first": [record_to_quarantine_entry(record) for record in report.quarantine_review_first],
    }
    (output_dir / "summary.json").write_text(json.dumps(summary_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "summary.md").write_text(render_summary_md(report, timestamp), encoding="utf-8")
    (output_dir / "inventory.json").write_text(json.dumps(inventory_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "inventory.md").write_text(render_inventory_md(report), encoding="utf-8")
    (output_dir / "duplicates.json").write_text(json.dumps({"summary": summary_payload, "duplicate_groups": payload["duplicate_groups"]}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "duplicates.md").write_text(render_duplicate_groups_md(report.duplicate_groups), encoding="utf-8")
    (output_dir / "remove_candidates.json").write_text(json.dumps({"summary": summary_payload, "remove_candidates": payload["remove_candidates"]}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "remove_candidates.md").write_text(render_remove_candidates_md("Remove Candidates", report.remove_candidates), encoding="utf-8")
    (output_dir / "remove_candidates_high_confidence.json").write_text(
        json.dumps({"summary": summary_payload, "remove_candidates_high_confidence": payload["remove_candidates_high_confidence"]}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "remove_candidates_high_confidence.md").write_text(
        render_remove_candidates_md("Remove Candidates - High Confidence", report.remove_candidates_high_confidence),
        encoding="utf-8",
    )
    (output_dir / "remove_candidates_review_first.json").write_text(
        json.dumps({"summary": summary_payload, "remove_candidates_review_first": payload["remove_candidates_review_first"]}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "remove_candidates_review_first.md").write_text(
        render_remove_candidates_md("Remove Candidates - Review First", report.remove_candidates_review_first),
        encoding="utf-8",
    )
    (output_dir / "older_versions.json").write_text(
        json.dumps({"summary": summary_payload, "older_versions": payload["older_versions"]}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "older_versions.md").write_text(
        render_remove_candidates_md("Older Versions", report.older_versions),
        encoding="utf-8",
    )
    (output_dir / "edition_variants_review.json").write_text(
        json.dumps({"summary": summary_payload, "edition_variants_review": payload["edition_variants_review"]}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "edition_variants_review.md").write_text(
        render_record_list_md("Edition Variants Review", report.edition_variants_review),
        encoding="utf-8",
    )
    (output_dir / "regional_duplicates_review.json").write_text(
        json.dumps({"summary": summary_payload, "regional_duplicates_review": payload["regional_duplicates_review"]}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "regional_duplicates_review.md").write_text(
        render_record_list_md("Regional Duplicates Review", report.regional_duplicates_review),
        encoding="utf-8",
    )
    (output_dir / "safe_rename.json").write_text(
        json.dumps({"summary": summary_payload, "safe_rename": payload["safe_rename"]}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "safe_rename.md").write_text(
        render_record_list_md("Safe Rename", report.safe_rename),
        encoding="utf-8",
    )
    (output_dir / "quarantine_plan.json").write_text(json.dumps(quarantine_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "quarantine_plan.md").write_text(render_quarantine_plan_md(report.quarantine_plan), encoding="utf-8")
    (output_dir / "quarantine_review_first.json").write_text(
        json.dumps({"summary": summary_payload, "quarantine_review_first": [record_to_quarantine_entry(record) for record in report.quarantine_review_first]}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "quarantine_review_first.md").write_text(
        render_quarantine_plan_md(report.quarantine_review_first),
        encoding="utf-8",
    )
    (output_dir / "rename_suggestions.json").write_text(json.dumps({"summary": summary_payload, "rename_suggestions": payload["rename_suggestions"]}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "rename_suggestions.md").write_text(render_record_list_md("Rename Suggestions", report.rename_suggestions), encoding="utf-8")
    (output_dir / "japan_only.json").write_text(json.dumps({"summary": summary_payload, "japan_only": payload["japan_only"]}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "japan_only.md").write_text(render_japan_only_md(report.japan_only), encoding="utf-8")
    (output_dir / "manual_review.json").write_text(json.dumps({"summary": summary_payload, "manual_review": payload["manual_review"]}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "manual_review.md").write_text(render_record_list_md("Manual Review", report.manual_review), encoding="utf-8")
    (output_dir / "beta.json").write_text(json.dumps({"summary": summary_payload, "beta": payload["beta"]}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "beta.md").write_text(render_record_list_md("Beta Keep", report.beta_keep), encoding="utf-8")
    consistency = build_consistency_report(report, output_dir, timestamp)
    (output_dir / "consistency.json").write_text(json.dumps(consistency, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output_dir / "consistency.md").write_text(render_consistency_md(consistency), encoding="utf-8")


def render_summary_md(report: ScanReport, timestamp: str) -> str:
    summary = compute_summary(report)
    lines = [
        "# ROM Cleanup Summary",
        "",
        f"- Root: `{summary['root']}`",
        f"- Scan timestamp: `{timestamp}`",
        f"- Files scanned: {summary['files_scanned']}",
        f"- Files ignored: {summary['files_ignored']}",
        f"- Duplicate groups: {summary['duplicate_groups']}",
        f"- Quarantine candidates: {summary['quarantine_candidates']}",
        f"- Older versions: {summary['older_versions']}",
        f"- Edition variants review: {summary['edition_variants_review']}",
        f"- Regional duplicates review: {summary['regional_duplicates_review']}",
        f"- Safe rename candidates: {summary['safe_rename_candidates']}",
        f"- Beta/prototype files: {summary['beta_prototype_files']}",
        f"- Japan-only files already sorted: {summary['japan_only_files_sorted']}",
        "",
        "## By System",
    ]
    for system, count in summary["systems"].items():
        lines.append(f"- `{system}`: {count}")
    lines.extend(["", "## By Extension"])
    for extension, count in summary["extensions"].items():
        lines.append(f"- `{extension}`: {count}")
    lines.extend(["", "## By Region"])
    for region, count in summary["regions"].items():
        lines.append(f"- `{region}`: {count}")
    lines.extend(["", "## By Action"])
    for action, count in summary["recommended_actions"].items():
        lines.append(f"- `{action}`: {count}")
    lines.extend(["", "## By Tag Type"])
    for tag_type, count in summary["tag_types"].items():
        lines.append(f"- `{tag_type}`: {count}")
    lines.extend(["", "## Reports"])
    for name in [
        "inventory.md",
        "duplicates.md",
        "remove_candidates.md",
        "remove_candidates_high_confidence.md",
        "remove_candidates_review_first.md",
        "older_versions.md",
        "edition_variants_review.md",
        "regional_duplicates_review.md",
        "safe_rename.md",
        "rename_suggestions.md",
        "japan_only.md",
        "manual_review.md",
        "beta.md",
        "quarantine_plan.md",
        "quarantine_review_first.md",
        "consistency.md",
    ]:
        lines.append(f"- `{name}`")
    return "\n".join(lines) + "\n"


def render_inventory_md(report: ScanReport) -> str:
    lines = ["# Inventory", ""]
    summary = compute_summary(report)
    lines.append("## Summary")
    for key in ["systems", "extensions", "regions", "recommended_actions", "tag_types"]:
        lines.append(f"### {key}")
        for name, count in summary[key].items():
            lines.append(f"- `{name}`: {count}")
    lines.append("")
    by_system: dict[str, list[FileFinding]] = defaultdict(list)
    for record in report.inventory:
        by_system[record.system].append(record)
    for system in sorted(by_system):
        lines.append(f"## `{system}`")
        lines.append("")
        lines.append("| Action | Filename | Normalized | Destination | Rename |")
        lines.append("| --- | --- | --- | --- | --- |")
        for record in sorted(by_system[system], key=lambda r: r.relative_path):
            lines.append(
                f"| `{record.recommended_action}` | `{record.relative_path}` | `{record.normalized_title}` | "
                f"`{str(record.suggested_destination) if record.suggested_destination else ''}` | "
                f"`{record.suggested_rename or ''}` |"
            )
        lines.append("")
    return "\n".join(lines)


def render_record_list_md(title: str, records: list[FileFinding]) -> str:
    lines = [f"# {title}", ""]
    if not records:
        lines.append("No matches.")
        return "\n".join(lines) + "\n"
    by_system: dict[str, list[FileFinding]] = defaultdict(list)
    for record in records:
        by_system[record.system].append(record)
    for system in sorted(by_system):
        lines.append(f"## `{system}`")
        lines.append("")
        for record in sorted(by_system[system], key=lambda r: r.relative_path):
            lines.append(f"- `{record.relative_path}`")
            lines.append(f"  - action: `{record.recommended_action}`")
            lines.append(f"  - rename: `{record.suggested_rename or 'none'}`")
            lines.append(f"  - destination: `{str(record.suggested_destination) if record.suggested_destination else 'none'}`")
            lines.append(f"  - reasons: `{', '.join(record.reasons) if record.reasons else 'none'}`")
        lines.append("")
    return "\n".join(lines) + "\n"


def render_remove_candidates_md(title: str, records: list[FileFinding]) -> str:
    lines = [f"# {title}", ""]
    if not records:
        lines.append("No matches.")
        return "\n".join(lines) + "\n"
    by_system: dict[str, list[FileFinding]] = defaultdict(list)
    for record in records:
        by_system[record.system].append(record)
    for system in sorted(by_system):
        lines.append(f"## `{system}`")
        lines.append("")
        for record in sorted(by_system[system], key=lambda r: r.relative_path):
            destination = Path("_quarantine") / "remove_candidates" / system / record.filename
            lines.append(f"- remove: `{record.relative_path}`")
            lines.append(f"  - destination: `{destination}`")
            lines.append(f"  - keep: `{record.kept_counterpart or 'none'}`")
            lines.append(f"  - reason: `{record.reasons[0] if record.reasons else 'none'}`")
            lines.append(f"  - confidence: `{record.confidence}`")
        lines.append("")
    return "\n".join(lines) + "\n"


def render_quarantine_plan_md(records: list[FileFinding]) -> str:
    lines = ["# Quarantine Plan", ""]
    if not records:
        lines.append("No quarantine candidates.")
        return "\n".join(lines) + "\n"
    by_system: dict[str, list[FileFinding]] = defaultdict(list)
    for record in records:
        by_system[record.system].append(record)
    for system in sorted(by_system):
        lines.append(f"## `{system}`")
        for record in sorted(by_system[system], key=lambda r: r.relative_path):
            destination = Path("_quarantine") / "remove_candidates" / system / record.filename
            lines.append(f"- remove: `{record.relative_path}`")
            lines.append(f"  - destination: `{destination}`")
            lines.append(f"  - keep: `{record.kept_counterpart or 'none'}`")
            lines.append(f"  - reason: `{record.reasons[0] if record.reasons else 'none'}`")
            lines.append(f"  - confidence: `{record.confidence}`")
        lines.append("")
    return "\n".join(lines) + "\n"


def render_japan_only_md(records: list[FileFinding]) -> str:
    lines = ["# Japan Only", ""]
    if not records:
        lines.append("No matches.")
        return "\n".join(lines) + "\n"
    by_system: dict[str, list[FileFinding]] = defaultdict(list)
    for record in records:
        by_system[record.system].append(record)
    for system in sorted(by_system):
        system_records = sorted(by_system[system], key=lambda r: r.relative_path)
        lines.append(f"## `{system}`")
        lines.append(f"- move_to_japan_only: {sum(r.recommended_action == 'move_to_japan_only' for r in system_records)}")
        lines.append(f"- keep_in_japan_only: {sum(r.recommended_action == 'keep_in_japan_only' for r in system_records)}")
        lines.append("- Checklist:")
        for record in system_records:
            if record.recommended_action == "move_to_japan_only":
                lines.append(f"  - [ ] `{record.relative_path}` -> `{record.suggested_destination}`")
        lines.append("")
    return "\n".join(lines) + "\n"


def render_duplicate_groups_md(groups: list[DuplicateGroup]) -> str:
    lines = ["# Duplicate Groups", ""]
    if not groups:
        lines.append("No duplicate groups found.")
        return "\n".join(lines) + "\n"
    for group in groups:
        lines.append(f"## `{group.system}` - `{group.normalized_title}`")
        lines.append(f"- Keep candidate: `{group.keep_candidate.relative_path if group.keep_candidate else 'none'}`")
        lines.append(f"- Remove candidates: {len(group.remove_candidates)}")
        lines.append(f"- Beta keep candidates: {len(group.beta_keep_candidates)}")
        lines.append(f"- Manual review candidates: {len(group.manual_review_candidates)}")
        for record in group.files:
            lines.append(
                f"- `{record.relative_path}` | action: `{record.recommended_action}` | rename: `{record.suggested_rename or 'none'}`"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def record_to_quarantine_entry(record: FileFinding) -> dict:
    destination = Path("_quarantine") / "remove_candidates" / record.system / record.filename
    return {
        "system": record.system,
        "remove_candidate": record.relative_path,
        "destination": str(destination),
        "kept_counterpart": record.kept_counterpart,
        "reason": record.reasons[0] if record.reasons else None,
        "confidence": record.confidence,
        "reasons": list(record.reasons),
    }


def build_consistency_report(report: ScanReport, output_dir: Path, timestamp: str) -> dict:
    inventory = report.inventory
    action_counts = Counter(record.recommended_action for record in inventory)
    japan_region_files = [record for record in inventory if region_category(record) == "japan"]
    japan_region_counts = {
        "japan_region_files": len(japan_region_files),
        "already_in_japan_only_tag_count": sum(1 for record in inventory if record.already_in_japan_only),
        "keep_in_japan_only_action_count": sum(1 for record in inventory if record.recommended_action == "keep_in_japan_only"),
        "move_to_japan_only_action_count": sum(1 for record in inventory if record.recommended_action == "move_to_japan_only"),
        "remove_candidate_count": sum(1 for record in japan_region_files if record.recommended_action == "remove_candidate"),
        "beta_keep_count": sum(1 for record in japan_region_files if record.recommended_action == "beta_keep"),
        "rename_candidate_count": sum(1 for record in japan_region_files if record.recommended_action == "rename_candidate"),
        "manual_review_count": sum(1 for record in japan_region_files if record.recommended_action == "manual_review"),
    }
    japan_region_pass = (
        japan_region_counts["already_in_japan_only_tag_count"] == japan_region_counts["keep_in_japan_only_action_count"]
        and (
            japan_region_counts["keep_in_japan_only_action_count"]
            + japan_region_counts["move_to_japan_only_action_count"]
            + japan_region_counts["remove_candidate_count"]
            + japan_region_counts["beta_keep_count"]
            + japan_region_counts["rename_candidate_count"]
            + japan_region_counts["manual_review_count"]
            == japan_region_counts["japan_region_files"]
        )
    )

    checks = [
        build_consistency_check(
            name="action_totals_add_up",
            expected=report.files_scanned,
            actual=sum(action_counts.values()),
            passed=sum(action_counts.values()) == report.files_scanned,
            affected_files=[],
        ),
        build_consistency_check(
            name="japan_region_counts_align",
            expected={
                "already_in_japan_only_tag_count": japan_region_counts["already_in_japan_only_tag_count"],
                "keep_in_japan_only_action_count": japan_region_counts["keep_in_japan_only_action_count"],
                "move_to_japan_only_action_count": japan_region_counts["move_to_japan_only_action_count"],
                "remove_candidate_count": japan_region_counts["remove_candidate_count"],
                "beta_keep_count": japan_region_counts["beta_keep_count"],
                "rename_candidate_count": japan_region_counts["rename_candidate_count"],
                "manual_review_count": japan_region_counts["manual_review_count"],
                "japan_region_files": japan_region_counts["japan_region_files"],
            },
            actual=japan_region_counts,
            passed=japan_region_pass,
            affected_files=[record.relative_path for record in japan_region_files],
        ),
        build_consistency_check(
            name="remove_candidates_have_no_rename",
            expected="suggested_rename is null for all remove_candidate files",
            actual=[record.relative_path for record in report.remove_candidates if record.suggested_rename is not None],
            passed=all(record.suggested_rename is None for record in report.remove_candidates),
            affected_files=[record.relative_path for record in report.remove_candidates if record.suggested_rename is not None],
        ),
        build_consistency_check(
            name="remove_candidates_have_counterparts",
            expected="kept_counterpart is set for all remove_candidate files",
            actual=[record.relative_path for record in report.remove_candidates if not record.kept_counterpart],
            passed=all(record.kept_counterpart for record in report.remove_candidates),
            affected_files=[record.relative_path for record in report.remove_candidates if not record.kept_counterpart],
        ),
        build_consistency_check(
            name="rename_candidates_not_quarantine",
            expected="rename_candidate files are not remove_candidates",
            actual=[record.relative_path for record in report.rename_suggestions if record.recommended_action == "remove_candidate"],
            passed=all(record.recommended_action != "remove_candidate" for record in report.rename_suggestions),
            affected_files=[record.relative_path for record in report.rename_suggestions if record.recommended_action == "remove_candidate"],
        ),
        build_consistency_check(
            name="no_nested_japan_only",
            expected="no destination contains japan_only/japan_only",
            actual=[record.relative_path for record in inventory if record.already_in_japan_only and record.suggested_destination and "japan_only/japan_only" in str(record.suggested_destination)],
            passed=all(
                not (
                    record.already_in_japan_only
                    and record.suggested_destination
                    and "japan_only/japan_only" in str(record.suggested_destination)
                )
                for record in inventory
            ),
            affected_files=[
                record.relative_path
                for record in inventory
                if record.already_in_japan_only and record.suggested_destination and "japan_only/japan_only" in str(record.suggested_destination)
            ],
        ),
        build_consistency_check(
            name="quarantine_plan_complete",
            expected=len(report.quarantine_plan),
            actual=len(report.quarantine_plan),
            passed=check_quarantine_plan(report, output_dir),
            affected_files=find_missing_quarantine_entries(report.quarantine_plan, output_dir),
        ),
        build_consistency_check(
            name="quarantine_review_first_complete",
            expected=len(report.quarantine_review_first),
            actual=len(report.quarantine_review_first),
            passed=check_quarantine_review_first(report, output_dir),
            affected_files=find_missing_quarantine_entries(report.quarantine_review_first, output_dir, "quarantine_review_first.md"),
        ),
        build_consistency_check(
            name="rename_suggestions_complete",
            expected=len(report.rename_suggestions),
            actual=len(report.rename_suggestions),
            passed=check_rename_suggestions(report, output_dir),
            affected_files=find_missing_rename_entries(report, output_dir),
        ),
        build_consistency_check(
            name="no_stale_report_names",
            expected=[],
            actual=[
                name
                for name in ["duplicate_groups.md", "j_only_or_non_english_only.md"]
                if (output_dir / name).exists()
            ],
            passed=not any((output_dir / name).exists() for name in ["duplicate_groups.md", "j_only_or_non_english_only.md"]),
            affected_files=[
                name
                for name in ["duplicate_groups.md", "j_only_or_non_english_only.md"]
                if (output_dir / name).exists()
            ],
        ),
    ]

    overall_pass = all(check["passed"] for check in checks)
    return {
        "scan_root": str(report.root),
        "scan_timestamp": timestamp,
        "overall_pass": overall_pass,
        "checks": checks,
    }


def build_consistency_check(name: str, expected, actual, passed: bool, affected_files: list[str]) -> dict:
    return {
        "check": name,
        "expected": expected,
        "actual": actual,
        "passed": passed,
        "affected_files": affected_files,
    }


def render_consistency_md(consistency: dict) -> str:
    if consistency["overall_pass"]:
        return "PASS\n"
    lines = ["FAIL", ""]
    for check in consistency["checks"]:
        if check["passed"]:
            continue
        lines.append(f"- check: {check['check']}")
        lines.append(f"  - expected: `{check['expected']}`")
        lines.append(f"  - actual: `{check['actual']}`")
        files = check["affected_files"] or []
        lines.append(f"  - affected files: {', '.join(files) if files else 'none'}")
    return "\n".join(lines) + "\n"


def check_quarantine_plan(report: ScanReport, output_dir: Path) -> bool:
    plan = render_quarantine_plan_md(report.quarantine_plan)
    existing = (output_dir / "quarantine_plan.md").read_text(encoding="utf-8") if (output_dir / "quarantine_plan.md").exists() else ""
    return plan == existing


def check_quarantine_review_first(report: ScanReport, output_dir: Path) -> bool:
    plan = render_quarantine_plan_md(report.quarantine_review_first)
    existing = (output_dir / "quarantine_review_first.md").read_text(encoding="utf-8") if (output_dir / "quarantine_review_first.md").exists() else ""
    return plan == existing


def check_rename_suggestions(report: ScanReport, output_dir: Path) -> bool:
    rendered = render_record_list_md("Rename Suggestions", report.rename_suggestions)
    existing = (output_dir / "rename_suggestions.md").read_text(encoding="utf-8") if (output_dir / "rename_suggestions.md").exists() else ""
    return rendered == existing


def find_missing_quarantine_entries(records: list[FileFinding], output_dir: Path, report_name: str = "quarantine_plan.md") -> list[str]:
    rendered = (output_dir / report_name).read_text(encoding="utf-8") if (output_dir / report_name).exists() else ""
    missing = []
    for record in records:
        if record.relative_path not in rendered:
            missing.append(record.relative_path)
    return missing


def find_missing_rename_entries(report: ScanReport, output_dir: Path) -> list[str]:
    rendered = (output_dir / "rename_suggestions.md").read_text(encoding="utf-8") if (output_dir / "rename_suggestions.md").exists() else ""
    missing = []
    for record in report.rename_suggestions:
        if record.relative_path not in rendered:
            missing.append(record.relative_path)
    return missing


def move_remove_candidates(project_root: Path, apply_changes: bool = False) -> dict:
    reports_dir = project_root / "reports"
    quarantine_plan_path = reports_dir / "quarantine_plan.json"
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    if not quarantine_plan_path.exists():
        result = {
            "scan_root": str(project_root),
            "timestamp": timestamp,
            "dry_run": not apply_changes,
            "entries": [],
            "summary": {
                "planned": 0,
                "moved": 0,
                "would_move": 0,
                "missing_source": 0,
                "collisions_resolved": 0,
            },
            "source": str(quarantine_plan_path),
        }
        write_quarantine_move_log(reports_dir, result)
        return result

    payload = json.loads(quarantine_plan_path.read_text(encoding="utf-8"))
    entries = payload.get("quarantine_plan", [])
    reserved_paths = {str(Path(entry["destination"]).resolve()) for entry in entries if entry.get("destination")}
    moved_entries: list[dict] = []
    moved_count = 0
    would_move_count = 0
    missing_source_count = 0
    collisions_resolved = 0

    for entry in entries:
        source = resolve_project_path(project_root, entry["remove_candidate"])
        planned_destination = resolve_project_path(project_root, entry["destination"])
        final_destination = choose_unique_destination(planned_destination, reserved_paths)
        if str(final_destination.resolve()) != str(planned_destination.resolve()):
            collisions_resolved += 1
        reserved_paths.add(str(final_destination.resolve()))

        source_exists = source.exists()
        if not source_exists:
            missing_source_count += 1
            moved_entries.append(
                build_quarantine_move_entry(
                    source=source,
                    planned_destination=planned_destination,
                    final_destination=final_destination,
                    action_result="missing_source",
                    timestamp=timestamp,
                    entry=entry,
                )
            )
            continue

        if apply_changes:
            final_destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(final_destination))
            moved_count += 1
            action_result = "moved" if final_destination == planned_destination else "moved_with_suffix"
        else:
            would_move_count += 1
            action_result = "would_move" if final_destination == planned_destination else "would_move_with_suffix"

        moved_entries.append(
            build_quarantine_move_entry(
                source=source,
                planned_destination=planned_destination,
                final_destination=final_destination,
                action_result=action_result,
                timestamp=timestamp,
                entry=entry,
            )
        )

    result = {
        "scan_root": str(project_root),
        "timestamp": timestamp,
        "dry_run": not apply_changes,
        "source": str(quarantine_plan_path),
        "entries": moved_entries,
        "summary": {
            "planned": len(entries),
            "moved": moved_count,
            "would_move": would_move_count,
            "missing_source": missing_source_count,
            "collisions_resolved": collisions_resolved,
        },
    }
    write_quarantine_move_log(reports_dir, result)
    return result


def move_older_versions(project_root: Path, apply_changes: bool = False) -> dict:
    reports_dir = project_root / "reports"
    older_versions_path = reports_dir / "older_versions.json"
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    if not older_versions_path.exists():
        result = {
            "scan_root": str(project_root),
            "timestamp": timestamp,
            "dry_run": not apply_changes,
            "source": str(older_versions_path),
            "entries": [],
            "summary": {
                "planned": 0,
                "moved": 0,
                "would_move": 0,
                "missing_source": 0,
                "collisions_resolved": 0,
            },
        }
        write_older_versions_move_log(reports_dir, result)
        return result

    payload = json.loads(older_versions_path.read_text(encoding="utf-8"))
    entries = payload.get("older_versions", [])
    reserved_paths = {str(Path(entry["destination"]).resolve()) for entry in entries if entry.get("destination")}
    moved_entries: list[dict] = []
    moved_count = 0
    would_move_count = 0
    missing_source_count = 0
    collisions_resolved = 0

    for entry in entries:
        source = resolve_project_path(project_root, entry["relative_path"])
        planned_destination = project_root / "_quarantine" / "older_versions" / entry["system"] / entry["filename"]
        final_destination = choose_unique_destination(planned_destination, reserved_paths)
        if str(final_destination.resolve()) != str(planned_destination.resolve()):
            collisions_resolved += 1
        reserved_paths.add(str(final_destination.resolve()))

        source_exists = source.exists()
        if not source_exists:
            missing_source_count += 1
            moved_entries.append(
                build_older_versions_move_entry(
                    source=source,
                    planned_destination=planned_destination,
                    final_destination=final_destination,
                    action_result="missing_source",
                    timestamp=timestamp,
                    entry=entry,
                )
            )
            continue

        if apply_changes:
            final_destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(final_destination))
            moved_count += 1
            action_result = "moved" if final_destination == planned_destination else "moved_with_suffix"
        else:
            would_move_count += 1
            action_result = "would_move" if final_destination == planned_destination else "would_move_with_suffix"

        moved_entries.append(
            build_older_versions_move_entry(
                source=source,
                planned_destination=planned_destination,
                final_destination=final_destination,
                action_result=action_result,
                timestamp=timestamp,
                entry=entry,
            )
        )

    result = {
        "scan_root": str(project_root),
        "timestamp": timestamp,
        "dry_run": not apply_changes,
        "source": str(older_versions_path),
        "entries": moved_entries,
        "summary": {
            "planned": len(entries),
            "moved": moved_count,
            "would_move": would_move_count,
            "missing_source": missing_source_count,
            "collisions_resolved": collisions_resolved,
        },
    }
    write_older_versions_move_log(reports_dir, result)
    return result


def apply_safe_renames(project_root: Path, apply_changes: bool = False) -> dict:
    reports_dir = project_root / "reports"
    safe_rename_path = reports_dir / "safe_rename.json"
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    if not safe_rename_path.exists():
        result = {
            "scan_root": str(project_root),
            "timestamp": timestamp,
            "dry_run": not apply_changes,
            "source": str(safe_rename_path),
            "entries": [],
            "summary": {
                "planned": 0,
                "renamed": 0,
                "would_rename": 0,
                "missing_source": 0,
                "collisions": 0,
                "skipped": 0,
            },
        }
        write_safe_rename_log(reports_dir, result)
        return result

    payload = json.loads(safe_rename_path.read_text(encoding="utf-8"))
    entries = payload.get("safe_rename", [])
    moved_entries: list[dict] = []
    renamed_count = 0
    would_rename_count = 0
    missing_source_count = 0
    collision_count = 0
    skipped_count = 0

    for entry in entries:
        source = resolve_project_path(project_root, entry["relative_path"])
        planned_destination = source.with_name(entry["suggested_rename"])
        source_exists = source.exists()

        if not source_exists:
            missing_source_count += 1
            moved_entries.append(
                build_safe_rename_entry(
                    source=source,
                    destination=planned_destination,
                    old_filename=entry["filename"],
                    new_filename=entry["suggested_rename"],
                    reason=entry["reasons"][0] if entry.get("reasons") else "safe_rename",
                    result="missing_source",
                    timestamp=timestamp,
                )
            )
            continue

        if source.name == planned_destination.name:
            skipped_count += 1
            moved_entries.append(
                build_safe_rename_entry(
                    source=source,
                    destination=planned_destination,
                    old_filename=entry["filename"],
                    new_filename=entry["suggested_rename"],
                    reason=entry["reasons"][0] if entry.get("reasons") else "safe_rename",
                    result="skipped_same_filename",
                    timestamp=timestamp,
                )
            )
            continue

        if planned_destination.exists():
            collision_count += 1
            moved_entries.append(
                build_safe_rename_entry(
                    source=source,
                    destination=planned_destination,
                    old_filename=entry["filename"],
                    new_filename=entry["suggested_rename"],
                    reason=entry["reasons"][0] if entry.get("reasons") else "safe_rename",
                    result="collision",
                    timestamp=timestamp,
                )
            )
            continue

        if apply_changes:
            planned_destination.parent.mkdir(parents=True, exist_ok=True)
            source.rename(planned_destination)
            renamed_count += 1
            action_result = "renamed"
        else:
            would_rename_count += 1
            action_result = "would_rename"

        moved_entries.append(
            build_safe_rename_entry(
                source=source,
                destination=planned_destination,
                old_filename=entry["filename"],
                new_filename=entry["suggested_rename"],
                reason=entry["reasons"][0] if entry.get("reasons") else "safe_rename",
                result=action_result,
                timestamp=timestamp,
            )
        )

    result = {
        "scan_root": str(project_root),
        "timestamp": timestamp,
        "dry_run": not apply_changes,
        "source": str(safe_rename_path),
        "entries": moved_entries,
        "summary": {
            "planned": len(entries),
            "renamed": renamed_count,
            "would_rename": would_rename_count,
            "missing_source": missing_source_count,
            "collisions": collision_count,
            "skipped": skipped_count,
        },
    }
    write_safe_rename_log(reports_dir, result)
    return result


def resolve_project_path(project_root: Path, raw_path: str) -> Path:
    path = Path(raw_path)
    return path if path.is_absolute() else project_root / path


def choose_unique_destination(planned_destination: Path, reserved_paths: set[str]) -> Path:
    candidate = planned_destination
    if str(candidate.resolve()) not in reserved_paths and not candidate.exists():
        return candidate

    index = 1
    while True:
        duplicate_candidate = append_duplicate_suffix(planned_destination, index)
        if str(duplicate_candidate.resolve()) not in reserved_paths and not duplicate_candidate.exists():
            return duplicate_candidate
        index += 1


def append_duplicate_suffix(path: Path, index: int) -> Path:
    suffix = path.suffix
    if suffix:
        return path.with_name(f"{path.stem}.duplicate-{index}{suffix}")
    return path.with_name(f"{path.name}.duplicate-{index}")


def build_quarantine_move_entry(
    source: Path,
    planned_destination: Path,
    final_destination: Path,
    action_result: str,
    timestamp: str,
    entry: dict,
) -> dict:
    return {
        "timestamp": timestamp,
        "source_path": str(source),
        "planned_destination_path": str(planned_destination),
        "destination_path": str(final_destination),
        "action_result": action_result,
        "remove_candidate": entry.get("remove_candidate"),
        "kept_counterpart": entry.get("kept_counterpart"),
        "reason": entry.get("reason"),
        "confidence": entry.get("confidence"),
    }


def write_quarantine_move_log(reports_dir: Path, result: dict) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "quarantine_move_log.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (reports_dir / "quarantine_move_log.md").write_text(render_quarantine_move_log_md(result), encoding="utf-8")


def render_quarantine_move_log_md(result: dict) -> str:
    lines = [
        "# Quarantine Move Log",
        "",
        f"- Scan root: `{result['scan_root']}`",
        f"- Timestamp: `{result['timestamp']}`",
        f"- Dry run: `{result['dry_run']}`",
        f"- Planned: {result['summary']['planned']}",
        f"- Moved: {result['summary']['moved']}",
        f"- Would move: {result['summary']['would_move']}",
        f"- Missing source: {result['summary']['missing_source']}",
        f"- Collisions resolved: {result['summary']['collisions_resolved']}",
        "",
    ]
    entries = result.get("entries", [])
    if not entries:
        lines.append("No entries.")
        return "\n".join(lines) + "\n"
    for entry in entries:
        lines.append(f"- source: `{entry['source_path']}`")
        lines.append(f"  - planned destination: `{entry['planned_destination_path']}`")
        lines.append(f"  - destination: `{entry['destination_path']}`")
        lines.append(f"  - action result: `{entry['action_result']}`")
        lines.append(f"  - reason: `{entry['reason'] or 'none'}`")
        lines.append(f"  - confidence: `{entry['confidence'] or 'none'}`")
        lines.append(f"  - keep: `{entry['kept_counterpart'] or 'none'}`")
    return "\n".join(lines) + "\n"


def build_older_versions_move_entry(
    source: Path,
    planned_destination: Path,
    final_destination: Path,
    action_result: str,
    timestamp: str,
    entry: dict,
) -> dict:
    return {
        "timestamp": timestamp,
        "source": str(source),
        "destination": str(final_destination),
        "planned_destination": str(planned_destination),
        "kept_file": entry.get("kept_counterpart"),
        "reason": entry.get("reason"),
        "result": action_result,
    }

def build_safe_rename_entry(
    source: Path,
    destination: Path,
    old_filename: str,
    new_filename: str,
    reason: str,
    result: str,
    timestamp: str,
) -> dict:
    return {
        "timestamp": timestamp,
        "source": str(source),
        "destination": str(destination),
        "old_filename": old_filename,
        "new_filename": new_filename,
        "reason": reason,
        "result": result,
    }


def write_safe_rename_log(reports_dir: Path, result: dict) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "safe_rename_log.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (reports_dir / "safe_rename_log.md").write_text(render_safe_rename_log_md(result), encoding="utf-8")


def render_safe_rename_log_md(result: dict) -> str:
    lines = [
        "# Safe Rename Log",
        "",
        f"- Scan root: `{result['scan_root']}`",
        f"- Timestamp: `{result['timestamp']}`",
        f"- Dry run: `{result['dry_run']}`",
        f"- Planned: {result['summary']['planned']}",
        f"- Renamed: {result['summary']['renamed']}",
        f"- Would rename: {result['summary']['would_rename']}",
        f"- Missing source: {result['summary']['missing_source']}",
        f"- Collisions: {result['summary']['collisions']}",
        f"- Skipped: {result['summary']['skipped']}",
        "",
    ]
    entries = result.get("entries", [])
    if not entries:
        lines.append("No entries.")
        return "\n".join(lines) + "\n"
    for entry in entries:
        lines.append(f"- source: `{entry['source']}`")
        lines.append(f"  - destination: `{entry['destination']}`")
        lines.append(f"  - old filename: `{entry['old_filename']}`")
        lines.append(f"  - new filename: `{entry['new_filename']}`")
        lines.append(f"  - reason: `{entry['reason']}`")
        lines.append(f"  - result: `{entry['result']}`")
        lines.append(f"  - timestamp: `{entry['timestamp']}`")
    return "\n".join(lines) + "\n"


def write_older_versions_move_log(reports_dir: Path, result: dict) -> None:
    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / "older_versions_move_log.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (reports_dir / "older_versions_move_log.md").write_text(render_older_versions_move_log_md(result), encoding="utf-8")


def render_older_versions_move_log_md(result: dict) -> str:
    lines = [
        "# Older Versions Move Log",
        "",
        f"- Scan root: `{result['scan_root']}`",
        f"- Timestamp: `{result['timestamp']}`",
        f"- Dry run: `{result['dry_run']}`",
        f"- Planned: {result['summary']['planned']}",
        f"- Moved: {result['summary']['moved']}",
        f"- Would move: {result['summary']['would_move']}",
        f"- Missing source: {result['summary']['missing_source']}",
        f"- Collisions resolved: {result['summary']['collisions_resolved']}",
        "",
    ]
    entries = result.get("entries", [])
    if not entries:
        lines.append("No entries.")
        return "\n".join(lines) + "\n"
    for entry in entries:
        lines.append(f"- source: `{entry['source']}`")
        lines.append(f"  - destination: `{entry['destination']}`")
        lines.append(f"  - kept file: `{entry['kept_file'] or 'none'}`")
        lines.append(f"  - reason: `{entry['reason'] or 'none'}`")
        lines.append(f"  - result: `{entry['result']}`")
        lines.append(f"  - timestamp: `{entry['timestamp']}`")
    return "\n".join(lines) + "\n"
