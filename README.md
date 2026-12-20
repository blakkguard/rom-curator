This app was created with Codex under the direction of Blakkguard.

# ROM Curator

ROM Curator is a small Python command-line tool for safely cleaning up staged emulator ROM libraries.

It scans ROM folders, generates reviewable reports, and provides conservative cleanup commands for quarantine moves and safe filename cleanup. It is designed for a personal playable ROM library, not archival preservation.

The tool does not download ROMs, verify ROM checksums, inspect archive contents, or permanently delete files.

## Purpose

ROM collections often contain many duplicate-looking files:

* alternate dumps
* bad dumps
* hacks
* pirate variants
* region variants
* version/revision variants
* beta/prototype builds
* translation variants
* GoodTools-style tags such as `[!]`, `[b1]`, `[h1]`, `[a1]`, `[C]`, `[S]`, `(V1.0)`, `(REV 00)`, `(M5)`

ROM Curator helps sort those into useful reports so the user can clean a library without blindly deleting anything.

## Safety rules

ROM Curator is intentionally conservative.

* Scan first.
* Review reports before moving or renaming.
* Write actions default to dry-run.
* Files are quarantined instead of deleted.
* Rename collisions are skipped.
* Archive contents are not inspected.
* Manual-review buckets are not automatically moved.

## Supported systems

The current scanner expects system folders such as:

```text
nes/
snes/
genesis/
gbx/
gba/
n64/
```

`gbx` is used for Game Boy and Game Boy Color together.

Supported filename extensions include:

```text
.gb
.gbc
.gba
.nes
.fds
.sfc
.smc
.gen
.md
.bin
.smd
.sms
.gg
.z64
.n64
.v64
.zip
.7z
```

Archive files are handled by filename only.

## Basic scan

```bash
python -m rom_cleanup scan --root ~/Desktop/roms
```

Reports are written to:

```text
reports/
```

Important reports include:

```text
summary.md
inventory.md
duplicates.md
remove_candidates.md
remove_candidates_high_confidence.md
remove_candidates_review_first.md
older_versions.md
edition_variants_review.md
regional_duplicates_review.md
safe_rename.md
rename_suggestions.md
japan_only.md
manual_review.md
beta.md
quarantine_plan.md
quarantine_review_first.md
consistency.md
```

## Cleanup workflow

Recommended workflow:

```bash
python -m rom_cleanup scan --root ~/Desktop/roms
```

Review:

```text
reports/summary.md
reports/remove_candidates_high_confidence.md
reports/older_versions.md
reports/safe_rename.md
reports/edition_variants_review.md
reports/regional_duplicates_review.md
```

Move high-confidence remove candidates:

```bash
python -m rom_cleanup move-remove-candidates --dry-run
python -m rom_cleanup move-remove-candidates --apply
```

Rescan:

```bash
python -m rom_cleanup scan --root ~/Desktop/roms
```

Move older versions:

```bash
python -m rom_cleanup move-older-versions --dry-run
python -m rom_cleanup move-older-versions --apply
```

Rescan:

```bash
python -m rom_cleanup scan --root ~/Desktop/roms
```

Apply safe filename renames:

```bash
python -m rom_cleanup apply-safe-renames --dry-run
python -m rom_cleanup apply-safe-renames --apply
```

Final scan:

```bash
python -m rom_cleanup scan --root ~/Desktop/roms
```

## Review buckets

Some files are intentionally left for manual review.

### Edition variants

`edition_variants_review.md` is for cases that may represent meaningful different releases, such as:

* publisher variants
* rumble vs non-rumble releases
* preview builds
* sound-test builds
* promo variants
* numbered dump variants
* N64 original vs GameCube release variants

These should not be bulk-quarantined.

### Regional duplicates

`regional_duplicates_review.md` is for region comparisons such as:

* USA vs Europe
* USA vs USA/Europe
* USA/Europe vs Japan/USA/Europe
* Brazil or Korean variants
* SG-1000 or Master System-style entries inside a Genesis-era folder

These should be reviewed manually.

## Common tag meanings

```text
[!]      verified good dump marker
[b1]     bad dump
[h1]     hack
[a1]     alternate dump
[p1]     pirate variant
[T+Chi]  Chinese translation
[T+Rus]  Russian translation
[C]      Game Boy Color or color-compatible
[S]      Super Game Boy support
(M4)     4-language release
(M5)     5-language release
(Beta)   beta build
(Proto)  prototype build
```

## Current commands

```bash
python -m rom_cleanup --help
```

Available commands:

```text
scan
apply-renames
move-japan-only
move-remove-candidates
move-older-versions
apply-safe-renames
```

Some commands may be placeholders depending on development status.

## Development

Run tests with:

```bash
python -m pytest
```


