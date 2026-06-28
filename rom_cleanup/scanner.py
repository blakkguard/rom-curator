from __future__ import annotations

import json
import re
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Iterable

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

GOODTOOLS_ANOMALY_TAGS = {
    "[b]",
    "[o]",
    "[h]",
    "[t]",
    "[f]",
    "[p]",
    "[a]",
}

GOODTOOLS_RE = re.compile(r"\[(?:T[+-][^]]*|[!bohtfpa][^]]*)\]", re.IGNORECASE)
PAREN_TAG_RE = re.compile(r"\(([^)]*)\)")
LANGUAGE_SPLIT_RE = re.compile(r"[,/ ]+")

KEEP_PRIORITY = [
    ("usa", 0),
    ("us", 0),
    ("u", 0),
    ("world", 1),
    ("eu", 2),
    ("europe", 2),
    ("e", 2),
    ("mixed_english", 3),
    ("japan", 4),
]

ENGLISH_FRIENDLY_TOKENS = {"u", "us", "usa", "world", "e", "eu", "europe"}
JAPANESE_TOKENS = {"j", "jpn", "japan"}


def scan(root: Path, systems: list[str]) -> ScanReport:
    report = ScanReport(root=root, systems=systems)
    findings_by_system: dict[str, list[FileFinding]] = defaultdict(list)

    for system in systems:
        system_root = root / system
        if not system_root.exists():
            continue

        for path in sorted(p for p in system_root.rglob("*") if p.is_file()):
            if path.suffix.lower() not in SYSTEMS[system]["extensions"]:
                report.files_ignored += 1
                continue
            finding = analyze_file(system, path)
            findings_by_system[system].append(finding)
            report.files_scanned += 1

    duplicate_groups = []
    for system, findings in findings_by_system.items():
        grouped: dict[str, list[FileFinding]] = defaultdict(list)
        for finding in findings:
            grouped[finding.normalized_title].append(finding)
        for normalized_title, group in grouped.items():
            if len(group) < 2:
                continue
            duplicate_groups.append(build_duplicate_group(system, normalized_title, group))
    report.duplicate_groups = sorted(
        duplicate_groups,
        key=lambda g: (g.system, g.normalized_title),
    )

    all_findings = [finding for findings in findings_by_system.values() for finding in findings]
    report.japanese_only = sorted(
        [f for f in all_findings if "japanese_only" in f.reasons],
        key=lambda f: (f.system, f.normalized_title, f.filename),
    )
    report.rename_suggestions = sorted(
        [f for f in all_findings if "rename_suggestion" in f.reasons],
        key=lambda f: (f.system, f.normalized_title, f.filename),
    )
    report.manual_review = sorted(
        [f for f in all_findings if "manual_review" in f.reasons],
        key=lambda f: (f.system, f.normalized_title, f.filename),
    )

    return report


def analyze_file(system: str, path: Path) -> FileFinding:
    raw_stem = strip_container_suffix(system, path)
    region_tags = tuple(find_region_tags(raw_stem))
    anomaly_tags = tuple(find_anomaly_tags(raw_stem))
    metadata_tags = tuple(find_metadata_tags(raw_stem))

    normalized_title = normalize_title(raw_stem, system)
    suggested_filename = build_suggested_filename(path, raw_stem, system, anomaly_tags)
    reasons = classify_reasons(
        region_tags,
        anomaly_tags,
        path.name,
        suggested_filename,
        has_manual_review_metadata(raw_stem),
    )
    suggested_destination = build_suggested_destination(path, system) if "japanese_only" in reasons else None

    if suggested_filename == path.name:
        suggested_filename = None

    return FileFinding(
        system=system,
        path=path,
        filename=path.name,
        extension=path.suffix.lower(),
        raw_stem=raw_stem,
        normalized_title=normalized_title,
        region_tags=region_tags,
        anomaly_tags=anomaly_tags,
        metadata_tags=metadata_tags,
        reasons=tuple(reasons),
        suggested_filename=suggested_filename,
        suggested_destination=suggested_destination,
    )


def strip_container_suffix(system: str, path: Path) -> str:
    name = path.name
    for suffix in sorted(SYSTEMS[system]["archive_extensions"], key=len, reverse=True):
        if name.lower().endswith(suffix):
            base = name[: -len(suffix)]
            inner_ext = path.suffixes[-2].lower() if len(path.suffixes) >= 2 else ""
            if inner_ext in SYSTEMS[system]["extensions"] or inner_ext in {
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
            }:
                return base[: -len(inner_ext)]
            return base
    return path.stem


def strip_system_suffix(system: str, stem: str) -> str:
    for marker in SYSTEMS[system]["suffix_markers"]:
        if stem.endswith(marker):
            return stem[: -len(marker)].rstrip()
    return stem


def strip_trailing_metadata(stem: str, system: str) -> tuple[str, list[str]]:
    removed: list[str] = []
    current = stem
    while True:
        match = re.search(r"\s*\(([^)]*)\)\s*$", current)
        if not match:
            break
        tag = match.group(1).strip()
        if should_strip_parenthetical_tag(tag):
            removed.append(tag)
            current = current[: match.start()].rstrip()
            continue
        break

    current = re.sub(r"\s+", " ", current).strip()
    return current, removed


def should_strip_parenthetical_tag(tag: str) -> bool:
    lowered = tag.lower()
    if lowered in {"u", "us", "usa", "e", "eu", "europe", "world"}:
        return True
    if lowered in {"j", "jpn", "japan"}:
        return True
    if lowered in {"ue", "eu", "jue", "uje", "ju", "jue", "u,e", "usa,europe"}:
        return True
    if lowered.startswith("rev "):
        return False
    if lowered.startswith("disc "):
        return False
    if lowered.startswith("cd"):
        return False
    if lowered.startswith("m") and lowered[1:].isdigit():
        return True
    if lowered in {"prototype", "beta", "unl"}:
        return False
    if lowered.startswith("en") or lowered.startswith("fr") or lowered.startswith("de"):
        return True
    if lowered in {"gc", "sgb", "gbc", "gba"}:
        return False
    if "," in tag or "/" in tag:
        tokens = [t.strip().lower() for t in LANGUAGE_SPLIT_RE.split(tag) if t.strip()]
        if any(token in ENGLISH_FRIENDLY_TOKENS for token in tokens):
            return True
        if all(token in JAPANESE_TOKENS for token in tokens):
            return True
    return False


def find_region_tags(stem: str) -> Iterable[str]:
    for tag in PAREN_TAG_RE.findall(stem):
        lowered = tag.strip().lower()
        if is_region_tag(lowered):
            yield tag.strip()


def find_metadata_tags(stem: str) -> Iterable[str]:
    for tag in PAREN_TAG_RE.findall(stem):
        lowered = tag.strip().lower()
        if should_strip_parenthetical_tag(lowered) and not is_region_tag(lowered):
            yield tag.strip()


def is_region_tag(tag: str) -> bool:
    tokens = parse_region_tokens(tag)
    if not tokens:
        return False
    allowed = ENGLISH_FRIENDLY_TOKENS.union(JAPANESE_TOKENS)
    return tokens <= allowed or any(token in allowed for token in tokens)


def find_anomaly_tags(stem: str) -> Iterable[str]:
    for match in GOODTOOLS_RE.finditer(stem):
        yield match.group(0)


def normalize_title(stem: str, system: str) -> str:
    current = strip_system_suffix(system, stem)
    current = re.sub(r"\[(?:T[+-].+?|[!bohtfpa])\]", "", current, flags=re.IGNORECASE)
    current = PAREN_TAG_RE.sub(lambda m: "" if should_strip_parenthetical_tag(m.group(1).strip()) else m.group(0), current)
    current = re.sub(r"\s+", " ", current)
    current = current.replace(" ,", ",")
    return current.strip().lower()


def classify_reasons(
    region_tags: tuple[str, ...],
    anomaly_tags: tuple[str, ...],
    filename: str,
    suggested_filename: str,
    manual_review_metadata: bool,
) -> list[str]:
    reasons: list[str] = []
    if is_japanese_only(region_tags):
        reasons.append("japanese_only")
    if manual_review_metadata:
        reasons.append("manual_review")
    if anomaly_tags:
        if any(tag.lower() != "[!]" for tag in anomaly_tags):
            reasons.append("manual_review")
        reasons.append("rename_suggestion")
    if suggested_filename != filename:
        reasons.append("rename_suggestion")
    return sorted(set(reasons))


def is_japanese_only(region_tags: tuple[str, ...]) -> bool:
    if not region_tags:
        return False
    tokens = region_tokens(region_tags)
    has_english = any(token in ENGLISH_FRIENDLY_TOKENS for token in tokens)
    has_japanese = any(token in JAPANESE_TOKENS for token in tokens)
    if has_japanese and not has_english:
        return True
    return False


def region_tokens(region_tags: tuple[str, ...]) -> set[str]:
    tokens: set[str] = set()
    for tag in region_tags:
        tokens.update(parse_region_tokens(tag))
    return tokens


def parse_region_tokens(tag: str) -> set[str]:
    lowered = tag.strip().lower()
    tokens = {part.strip().lower() for part in re.split(r"[,/ ]+", lowered) if part.strip()}
    if not tokens:
        return set()
    if tokens <= {"u", "e", "j", "us", "usa", "eu", "europe", "world", "jpn", "japan"}:
        return tokens
    if lowered in {"ue", "eu", "ju", "uj", "jue", "uje", "uje"}:
        return {char.lower() for char in lowered}
    if lowered.isalpha() and len(lowered) <= 3:
        return {char.lower() for char in lowered}
    return tokens


def build_suggested_filename(path: Path, raw_stem: str, system: str, anomaly_tags: tuple[str, ...]) -> str:
    suggestion = strip_system_suffix(system, raw_stem)
    for tag in anomaly_tags:
        suggestion = suggestion.replace(tag, "")
    suggestion = re.sub(r"\s+", " ", suggestion).strip()
    return f"{suggestion}{path.suffix.lower()}"


def build_suggested_destination(path: Path, system: str) -> Path:
    return path.parent / "japan_only" / path.name


def has_manual_review_metadata(stem: str) -> bool:
    for tag in PAREN_TAG_RE.findall(stem):
        lowered = tag.strip().lower()
        if lowered in {"prototype", "beta", "unl", "gc"}:
            return True
        if lowered.startswith("rev "):
            return True
    return False


def build_duplicate_group(system: str, normalized_title: str, files: list[FileFinding]) -> DuplicateGroup:
    ordered = sorted(files, key=duplicate_sort_key)
    keep_candidate = ordered[0]
    remove_candidates = ordered[1:]
    reason = "same normalized title after stripping region/anomaly markers and system suffixes"
    return DuplicateGroup(
        system=system,
        normalized_title=normalized_title,
        files=sorted(files, key=lambda f: f.filename),
        keep_candidate=keep_candidate,
        remove_candidates=remove_candidates,
        reason=reason,
    )


def duplicate_sort_key(finding: FileFinding) -> tuple[int, int, int, str]:
    priority = keep_priority_score(finding.region_tags)
    has_anomaly = 1 if finding.anomaly_tags else 0
    path_depth = len(finding.path.parts)
    return (priority, has_anomaly, path_depth, finding.filename.lower())


def keep_priority_score(region_tags: tuple[str, ...]) -> int:
    lowered = region_tokens(region_tags)
    if any(tag in {"usa", "us", "u"} for tag in lowered):
        return 0
    if "world" in lowered:
        return 1
    if any(tag in {"eu", "europe", "e"} for tag in lowered):
        return 2
    if any(tag in {"j", "jpn", "japan"} for tag in lowered):
        return 4
    return 5


def report_to_dict(report: ScanReport) -> dict:
    return {
        "root": str(report.root),
        "systems": report.systems,
        "files_scanned": report.files_scanned,
        "files_ignored": report.files_ignored,
        "duplicate_groups": [duplicate_group_to_dict(group) for group in report.duplicate_groups],
        "japanese_only": [finding_to_dict(f) for f in report.japanese_only],
        "rename_suggestions": [finding_to_dict(f) for f in report.rename_suggestions],
        "manual_review": [finding_to_dict(f) for f in report.manual_review],
    }


def finding_to_dict(finding: FileFinding) -> dict:
    data = asdict(finding)
    data["path"] = str(finding.path)
    data["suggested_destination"] = str(finding.suggested_destination) if finding.suggested_destination else None
    return data


def duplicate_group_to_dict(group: DuplicateGroup) -> dict:
    return {
        "system": group.system,
        "normalized_title": group.normalized_title,
        "files": [finding_to_dict(f) for f in group.files],
        "keep_candidate": finding_to_dict(group.keep_candidate) if group.keep_candidate else None,
        "remove_candidates": [finding_to_dict(f) for f in group.remove_candidates],
        "reason": group.reason,
    }


def write_reports(report: ScanReport, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "summary.json").write_text(
        json.dumps(report_to_dict(report), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "duplicate_groups.json").write_text(
        json.dumps([duplicate_group_to_dict(g) for g in report.duplicate_groups], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "j_only_or_non_english_only.json").write_text(
        json.dumps([finding_to_dict(f) for f in report.japanese_only], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "rename_suggestions.json").write_text(
        json.dumps([finding_to_dict(f) for f in report.rename_suggestions], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "manual_review.json").write_text(
        json.dumps([finding_to_dict(f) for f in report.manual_review], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output_dir / "summary.md").write_text(render_summary_md(report), encoding="utf-8")
    (output_dir / "duplicate_groups.md").write_text(render_duplicate_groups_md(report.duplicate_groups), encoding="utf-8")
    (output_dir / "j_only_or_non_english_only.md").write_text(
        render_japan_only_checklist_md(report.japanese_only),
        encoding="utf-8",
    )
    (output_dir / "rename_suggestions.md").write_text(
        render_findings_md("Rename suggestions", report.rename_suggestions),
        encoding="utf-8",
    )
    (output_dir / "manual_review.md").write_text(
        render_findings_md("Manual review", report.manual_review),
        encoding="utf-8",
    )


def render_summary_md(report: ScanReport) -> str:
    lines = [
        "# ROM Cleanup Summary",
        "",
        f"- Root: `{report.root}`",
        f"- Systems: {', '.join(report.systems)}",
        f"- Files scanned: {report.files_scanned}",
        f"- Files ignored: {report.files_ignored}",
        f"- Duplicate groups: {len(report.duplicate_groups)}",
        f"- Japan-only or non-English-only files: {len(report.japanese_only)}",
        f"- Rename suggestions: {len(report.rename_suggestions)}",
        f"- Manual review items: {len(report.manual_review)}",
        "",
        "## Reports",
        "",
        "- `duplicate_groups.md`",
        "- `j_only_or_non_english_only.md`",
        "- `rename_suggestions.md`",
        "- `manual_review.md`",
    ]
    return "\n".join(lines) + "\n"


def render_findings_md(title: str, findings: list[FileFinding]) -> str:
    lines = [f"# {title}", ""]
    if not findings:
        lines.append("No matches.")
        return "\n".join(lines) + "\n"
    for finding in findings:
        lines.extend(
            [
                f"## `{finding.filename}`",
                f"- System: `{finding.system}`",
                f"- Path: `{finding.path}`",
                f"- Normalized title: `{finding.normalized_title}`",
                f"- Region tags: `{', '.join(finding.region_tags) if finding.region_tags else 'none'}`",
                f"- Anomaly tags: `{', '.join(finding.anomaly_tags) if finding.anomaly_tags else 'none'}`",
                f"- Suggested rename: `{finding.suggested_filename or 'none'}`",
                f"- Suggested destination: `{finding.suggested_destination if finding.suggested_destination else 'none'}`",
                f"- Reasons: `{', '.join(finding.reasons) if finding.reasons else 'none'}`",
                "",
            ]
        )
    return "\n".join(lines)


def render_japan_only_checklist_md(findings: list[FileFinding]) -> str:
    lines = ["# Japan-only or non-English-only", ""]
    if not findings:
        lines.append("No matches.")
        return "\n".join(lines) + "\n"

    by_system: dict[str, list[FileFinding]] = defaultdict(list)
    for finding in findings:
        by_system[finding.system].append(finding)

    for system in sorted(by_system):
        system_findings = sorted(by_system[system], key=lambda f: (f.normalized_title, f.filename))
        lines.append(f"## `{system}`")
        lines.append("")
        lines.append(f"- Files: {len(system_findings)}")
        lines.append(f"- Suggested destination: `{system}/japan_only/`")
        lines.append("- Move checklist:")
        for finding in system_findings:
            lines.append(
                f"  - [ ] `{finding.filename}` -> `{finding.suggested_destination}`"
            )
        lines.append("")

    return "\n".join(lines)


def render_duplicate_groups_md(groups: list[DuplicateGroup]) -> str:
    lines = ["# Duplicate Groups", ""]
    if not groups:
        lines.append("No duplicate groups found.")
        return "\n".join(lines) + "\n"
    for group in groups:
        lines.extend(
            [
                f"## `{group.system}` - `{group.normalized_title}`",
                f"- Reason: {group.reason}",
                f"- Keep candidate: `{group.keep_candidate.filename if group.keep_candidate else 'none'}`",
                "- Files:",
            ]
        )
        for finding in group.files:
            lines.append(
                f"  - `{finding.filename}` | region: `{', '.join(finding.region_tags) if finding.region_tags else 'none'}` | "
                f"anomaly: `{', '.join(finding.anomaly_tags) if finding.anomaly_tags else 'none'}` | "
                f"rename: `{finding.suggested_filename or 'none'}`"
            )
        lines.append("")
    return "\n".join(lines)
