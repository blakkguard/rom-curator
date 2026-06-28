from pathlib import Path

from rom_cleanup.core import analyze_file, apply_safe_renames, move_older_versions, move_remove_candidates, scan, SYSTEMS, write_reports


def test_n64_strip_system_suffix_and_hash_marker(tmp_path: Path):
    path = tmp_path / "n64" / "Super Mario 64 # N64.zip"
    path.parent.mkdir(parents=True)
    path.write_text("x", encoding="utf-8")
    finding = analyze_file("n64", path)
    assert finding.normalized_title == "super mario 64"
    assert finding.suggested_rename == "Super Mario 64.zip"


def test_japanese_only_detection(tmp_path: Path):
    path = tmp_path / "snes" / "Medarot 2 - Kabuto Version (J) [C][!].gbc"
    path.parent.mkdir(parents=True)
    path.write_text("x", encoding="utf-8")
    finding = analyze_file("snes", path)
    assert finding.recommended_action == "move_to_japan_only"
    assert finding.suggested_destination == path.parent / "japan_only" / path.name


def test_remove_candidates_do_not_get_renames(tmp_path: Path):
    root = tmp_path
    system_root = root / "gbx"
    system_root.mkdir()
    for name in ["Aladdin (U).gbc", "Aladdin (U) [b1].gbc"]:
        (system_root / name).write_text("x", encoding="utf-8")
    report = scan(root, ["gbx"])
    assert report.duplicate_groups
    group = report.duplicate_groups[0]
    assert group.keep_candidate.filename == "Aladdin (U).gbc"
    remove_candidate = next(f for f in report.remove_candidates if f.filename == "Aladdin (U) [b1].gbc")
    assert remove_candidate.suggested_rename is None
    assert remove_candidate.kept_counterpart == "gbx/Aladdin (U).gbc"
    assert remove_candidate.confidence == "high"


def test_duplicate_grouping_prefers_highest_version(tmp_path: Path):
    root = tmp_path
    system_root = root / "snes"
    system_root.mkdir()
    for name in ["Test Game (U) (V1.0).zip", "Test Game (U) (V1.1).zip"]:
        (system_root / name).write_text("x", encoding="utf-8")
    report = scan(root, ["snes"])
    group = report.duplicate_groups[0]
    assert group.keep_candidate.filename == "Test Game (U) (V1.1).zip"
    assert any(f.filename == "Test Game (U) (V1.0).zip" for f in report.older_versions)


def test_gbx_prefers_gbc_over_gb(tmp_path: Path):
    root = tmp_path
    system_root = root / "gbx"
    system_root.mkdir()
    for name in ["Color Game (U) [C].gb", "Color Game (U) [C].gbc"]:
        (system_root / name).write_text("x", encoding="utf-8")
    report = scan(root, ["gbx"])
    group = report.duplicate_groups[0]
    assert group.keep_candidate.filename == "Color Game (U) [C].gbc"
    assert any(f.filename == "Color Game (U) [C].gb" for f in group.remove_candidates)


def test_beta_files_are_marked_beta_keep(tmp_path: Path):
    path = tmp_path / "genesis" / "Bare Knuckle II (Beta).zip"
    path.parent.mkdir(parents=True)
    path.write_text("x", encoding="utf-8")
    finding = analyze_file("genesis", path)
    assert finding.beta is True
    assert finding.recommended_action == "beta_keep"


def test_review_first_duplicate_is_split_from_high_confidence_quarantine(tmp_path: Path):
    root = tmp_path
    system_root = root / "n64"
    system_root.mkdir()
    for name in ["Tetris (Nintendo).zip", "Tetris (Tengen).zip"]:
        (system_root / name).write_text("x", encoding="utf-8")
    report = scan(root, ["n64"])
    assert report.remove_candidates_review_first == []
    assert any(f.recommended_action == "manual_review" for f in report.edition_variants_review)
    review = report.edition_variants_review[0]
    assert review.confidence == "review_first"
    assert review.kept_counterpart is None


def test_beta_duplicate_goes_to_manual_review(tmp_path: Path):
    root = tmp_path
    system_root = root / "n64"
    system_root.mkdir()
    for name in ["Robotech - Crystal Dreams.zip", "Robotech - Crystal Dreams (Beta2).zip"]:
        (system_root / name).write_text("x", encoding="utf-8")
    report = scan(root, ["n64"])
    beta = next(f for f in report.inventory if f.filename == "Robotech - Crystal Dreams (Beta2).zip")
    assert beta.recommended_action == "beta_keep"
    assert beta.confidence == "high"
    assert beta.kept_counterpart is None


def test_consistency_report_passes_and_is_written(tmp_path: Path):
    root = tmp_path
    system_root = root / "snes"
    system_root.mkdir()
    for name in ["Test Game (U) [!].zip", "Test Game (U) [b1].zip", "Test Game (Nintendo).zip", "Test Game (Tengen).zip"]:
        (system_root / name).write_text("x", encoding="utf-8")
    report = scan(root, ["snes"])
    output = root / "reports"
    write_reports(report, output)
    assert (output / "consistency.md").read_text(encoding="utf-8") == "PASS\n"
    consistency = (output / "consistency.json").read_text(encoding="utf-8")
    assert '"overall_pass": true' in consistency
    assert "remove_candidates_high_confidence.md" in {p.name for p in output.iterdir()}
    assert "remove_candidates_review_first.md" in {p.name for p in output.iterdir()}
    assert "older_versions.md" in {p.name for p in output.iterdir()}
    assert "edition_variants_review.md" in {p.name for p in output.iterdir()}
    assert "regional_duplicates_review.md" in {p.name for p in output.iterdir()}
    assert "safe_rename.md" in {p.name for p in output.iterdir()}
    assert "quarantine_review_first.md" in {p.name for p in output.iterdir()}


def test_move_older_versions_defaults_to_dry_run(tmp_path: Path):
    from rom_cleanup.cli import build_parser

    parser = build_parser()
    args = parser.parse_args(["move-older-versions"])
    assert args.dry_run is True
    assert args.apply is False


def test_move_older_versions_dry_run_and_apply(tmp_path: Path):
    root = tmp_path
    system_root = root / "snes"
    system_root.mkdir()
    candidate = system_root / "Test Game (U) (V1.0).zip"
    keep = system_root / "Test Game (U) (V1.1).zip"
    keep.write_text("x", encoding="utf-8")
    candidate.write_text("x", encoding="utf-8")
    report = scan(root, ["snes"])
    write_reports(report, root / "reports")

    dry_run = move_older_versions(root, apply_changes=False)
    assert dry_run["dry_run"] is True
    assert candidate.exists()
    assert dry_run["summary"]["planned"] == 1
    assert (root / "reports" / "older_versions_move_log.md").exists()
    assert (root / "reports" / "older_versions_move_log.json").exists()

    planned_destination = root / "_quarantine" / "older_versions" / "snes" / "Test Game (U) (V1.0).zip"
    planned_destination.parent.mkdir(parents=True, exist_ok=True)
    planned_destination.write_text("existing", encoding="utf-8")

    applied = move_older_versions(root, apply_changes=True)
    assert applied["dry_run"] is False
    assert not candidate.exists()
    assert planned_destination.exists()
    assert (root / "_quarantine" / "older_versions" / "snes" / "Test Game (U) (V1.0).duplicate-1.zip").exists()


def test_apply_safe_renames_defaults_to_dry_run(tmp_path: Path):
    from rom_cleanup.cli import build_parser

    parser = build_parser()
    args = parser.parse_args(["apply-safe-renames"])
    assert args.dry_run is True
    assert args.apply is False


def test_apply_safe_renames_dry_run_and_apply(tmp_path: Path):
    root = tmp_path
    system_root = root / "gbx"
    system_root.mkdir()
    rename_one = system_root / "Game One (U) [!].gbc"
    rename_one.write_text("x", encoding="utf-8")
    report = scan(root, ["gbx"])
    write_reports(report, root / "reports")
    collision_target = system_root / "Game One (U).gbc"
    collision_target.write_text("existing", encoding="utf-8")

    dry_run = apply_safe_renames(root, apply_changes=False)
    assert dry_run["dry_run"] is True
    assert rename_one.exists()
    assert dry_run["summary"]["planned"] == 1
    assert (root / "reports" / "safe_rename_log.md").exists()
    assert (root / "reports" / "safe_rename_log.json").exists()

    applied = apply_safe_renames(root, apply_changes=True)
    assert applied["dry_run"] is False
    assert rename_one.exists()
    assert collision_target.exists()
    assert any(entry["result"] == "collision" for entry in applied["entries"])


def test_apply_safe_renames_renames_without_collision(tmp_path: Path):
    root = tmp_path
    system_root = root / "n64"
    system_root.mkdir()
    source = system_root / "Super Mario 64 # N64.zip"
    source.write_text("x", encoding="utf-8")
    report = scan(root, ["n64"])
    write_reports(report, root / "reports")

    applied = apply_safe_renames(root, apply_changes=True)
    assert applied["dry_run"] is False
    assert not source.exists()
    assert (system_root / "Super Mario 64.zip").exists()


def test_move_remove_candidates_dry_run_and_apply(tmp_path: Path):
    root = tmp_path
    system_root = root / "snes"
    system_root.mkdir()
    clean = system_root / "Test Game (U) [!].zip"
    candidate = system_root / "Test Game (U) [b1].zip"
    clean.write_text("x", encoding="utf-8")
    candidate.write_text("x", encoding="utf-8")
    report = scan(root, ["snes"])
    write_reports(report, root / "reports")

    dry_run = move_remove_candidates(root, apply_changes=False)
    assert dry_run["dry_run"] is True
    assert candidate.exists()
    assert dry_run["summary"]["planned"] == 1
    assert (root / "reports" / "quarantine_move_log.md").exists()
    assert (root / "reports" / "quarantine_move_log.json").exists()

    planned_destination = root / "_quarantine" / "remove_candidates" / "snes" / "Test Game (U) [b1].zip"
    planned_destination.parent.mkdir(parents=True, exist_ok=True)
    planned_destination.write_text("existing", encoding="utf-8")

    applied = move_remove_candidates(root, apply_changes=True)
    assert applied["dry_run"] is False
    assert not candidate.exists()
    assert planned_destination.exists()
    assert (root / "_quarantine" / "remove_candidates" / "snes" / "Test Game (U) [b1].duplicate-1.zip").exists()
