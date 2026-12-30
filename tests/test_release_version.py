"""Offline tests for the CalVer dev-channel release tool (scripts/release_version.py).

Covers normalization (padded human-facing tag <-> normalized PEP 440 version),
collision-safe sequencing with month rollover, stamp/plan idempotency and drift
detection, and the live version surface of this repository.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOL = REPO_ROOT / "scripts" / "release_version.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("rail_release_version", TOOL)
    module = importlib.util.module_from_spec(spec)
    sys.modules["rail_release_version"] = module
    spec.loader.exec_module(module)
    return module


rv = _load_tool()


# --- normalize -------------------------------------------------------------

def test_normalize_padded_tag_to_pep440():
    assert rv.normalize("v2026.12.00-dev.1") == "2026.12.0.dev1"
    assert rv.normalize("2026.12.00-dev.1") == "2026.12.0.dev1"
    assert rv.normalize("2026.12.0.dev1") == "2026.12.0.dev1"  # already normalized
    assert rv.normalize("v2026.12.00-dev.12") == "2026.12.0.dev12"
    assert rv.normalize("v2026.1.0-dev.1") == "2026.1.0.dev1"  # unpadded core segments


def test_normalize_rejects_non_dev_forms():
    for bad in ("", "v2026.12.00", "2026.12.0", "not-a-version", "v2026.13.-dev.1"):
        with pytest.raises(ValueError):
            rv.normalize(bad)


# --- tag_from_version ------------------------------------------------------

def test_tag_from_version_round_trip():
    assert rv.tag_from_version("2026.12.0.dev1") == "v2026.12.00-dev.1"
    assert rv.tag_from_version("2026.12.0.dev12") == "v2026.12.00-dev.12"
    assert rv.normalize(rv.tag_from_version("2026.12.0.dev1")) == "2026.12.0.dev1"


def test_tag_from_version_rejects_bad_cores():
    for bad in ("2026.12.dev1", "2026.12.0.1.dev1", "2026.12.0"):
        with pytest.raises(ValueError):
            rv.tag_from_version(bad)


# --- resolve ---------------------------------------------------------------

def test_resolve_first_unused_in_empty_slot():
    assert rv.resolve("2026.12", []) == "v2026.12.00-dev.1"


def test_resolve_skips_stable_occupied_slot():
    tags = ["v2026.12.00"]
    assert rv.resolve("2026.12", tags) == "v2026.12.01-dev.1"


def test_resolve_advances_dev_sequence_within_slot():
    tags = ["v2026.12.00-dev.1", "v2026.12.00-dev.2"]
    assert rv.resolve("2026.12", tags) == "v2026.12.00-dev.3"


def test_resolve_month_rollover_starts_at_zero():
    tags = [f"v2026.12.{nn:02d}" for nn in range(100)]
    assert rv.resolve("2027.01", tags) == "v2027.01.00-dev.1"


def test_resolve_rejects_bad_month():
    with pytest.raises(ValueError):
        rv.resolve("2026-12", [])


def test_resolve_defaults_to_current_utc_month():
    import datetime as dt

    tag = rv.resolve(None, [])
    assert tag.startswith(f"v{dt.datetime.now(dt.UTC):%Y.%m}.")


# --- classify --------------------------------------------------------------

def test_classify_valid():
    fields = rv.classify("v2026.12.00-dev.1", "a" * 40)
    assert fields == {
        "version": "2026.12.0.dev1",
        "normalized": "2026.12.0.dev1",
        "stable": "false",
        "channel": "dev",
        "candidate_tag": f"sha-{'a' * 12}",
    }


def test_classify_rejects_bad_tag_or_sha():
    with pytest.raises(ValueError):
        rv.classify("v2026.12.00", "a" * 40)
    with pytest.raises(ValueError):
        rv.classify("v2026.12.00-dev.1", "not-hex")


# --- validate --------------------------------------------------------------

def test_validate_accepts_equivalent_forms():
    rv.validate("2026.12.0.dev1", "v2026.12.00-dev.1")  # must not raise
    rv.validate("2026.12.00-dev.1", "v2026.12.00-dev.1")


def test_validate_rejects_mismatch():
    with pytest.raises(ValueError):
        rv.validate("2026.12.0.dev1", "v2026.12.01-dev.1")


# --- stamp (tmp fixtures) --------------------------------------------------

def _fixture(tmp_path: Path, manifest_version: str = "2026.12.00") -> tuple[Path, Path]:
    manifest = tmp_path / "plugin.yaml"
    manifest.write_text(
        "name: memtrace-rail\nlabel: Memtrace Rail\nkind: standalone\n"
        f"version: {manifest_version}\nauthor: clsferguson\n"
    )
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\npreamble\n\n## [2026.12.00] - 2026-12-28\n\nFirst release.\n"
    )
    return manifest, changelog


def test_stamp_rewrites_manifest_and_inserts_heading(tmp_path):
    manifest, changelog = _fixture(tmp_path)
    rv.stamp("v2026.12.00-dev.1", manifest, changelog, date="2026-12-29")
    assert "version: 2026.12.0.dev1\n" in manifest.read_text()
    text = changelog.read_text()
    assert "## [2026.12.0.dev1] - 2026-12-29" in text
    assert text.index("## [2026.12.0.dev1]") < text.index("## [2026.12.00]")


def test_stamp_is_idempotent(tmp_path):
    manifest, changelog = _fixture(tmp_path)
    rv.stamp("2026.12.0.dev1", manifest, changelog, date="2026-12-29")
    before = changelog.read_text()
    rv.stamp("2026.12.0.dev1", manifest, changelog, date="2026-12-30")
    assert changelog.read_text() == before  # no duplicate heading, no date churn


def test_stamp_rejects_ambiguous_manifest(tmp_path):
    manifest, changelog = _fixture(tmp_path)
    manifest.write_text(manifest.read_text() + "version: extra\n")
    with pytest.raises(ValueError):
        rv.stamp("2026.12.0.dev1", manifest, changelog)


# --- plan ------------------------------------------------------------------

def test_plan_derives_tag_and_reports_absence(tmp_path):
    manifest, changelog = _fixture(tmp_path, "2026.12.0.dev1")
    changelog.write_text(
        "# Changelog\n\n## [2026.12.0.dev1] - 2026-12-29\n\nDev prerelease.\n\n"
        "## [2026.12.00] - 2026-12-28\n\nFirst release.\n"
    )
    fields = rv.plan(manifest, changelog, [], "b" * 40)
    assert fields["tag"] == "v2026.12.00-dev.1"
    assert fields["version"] == "2026.12.0.dev1"
    assert fields["tag_exists"] == "false"
    assert fields["candidate_tag"] == f"sha-{'b' * 12}"


def test_plan_detects_existing_tag(tmp_path):
    manifest, changelog = _fixture(tmp_path, "2026.12.0.dev1")
    changelog.write_text("## [2026.12.0.dev1] - 2026-12-29\n")
    fields = rv.plan(manifest, changelog, ["v2026.12.00-dev.1"], "c" * 40)
    assert fields["tag_exists"] == "true"


def test_plan_rejects_changelog_drift(tmp_path):
    manifest, changelog = _fixture(tmp_path, "2026.12.0.dev1")
    changelog.write_text("## [2026.12.00] - 2026-12-28\n")
    with pytest.raises(ValueError):
        rv.plan(manifest, changelog, [], "d" * 40)


def test_plan_rejects_non_dev_manifest(tmp_path):
    manifest, changelog = _fixture(tmp_path, "2026.12.00")
    changelog.write_text("## [2026.12.00] - 2026-12-28\n")
    with pytest.raises(ValueError):
        rv.plan(manifest, changelog, [], "e" * 40)


# --- live surface ----------------------------------------------------------

def test_live_manifest_is_a_dev_prerelease_matching_the_tag():
    manifest = REPO_ROOT / "plugin.yaml"
    version = rv._read_manifest_version(manifest)
    assert rv.normalize(version) == version
    tag = rv.tag_from_version(version)
    assert rv.DEV_TAG_RE.fullmatch(tag)
    assert rv.normalize(tag) == version
    rv.validate(version, tag)


def test_live_changelog_newest_entry_equals_manifest():
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text()
    entries = rv.CHANGELOG_HEADING_RE.findall(changelog)
    assert entries, "CHANGELOG.md must declare at least one entry"
    assert entries[0] == rv.normalize(rv._read_manifest_version(REPO_ROOT / "plugin.yaml"))


# --- CLI -------------------------------------------------------------------

def _run(*args: str, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(TOOL), *args], check=False, input=stdin, capture_output=True, text=True,
    )


def test_cli_normalize_and_tag():
    assert _run("normalize", "v2026.12.00-dev.1").stdout.strip() == "2026.12.0.dev1"
    assert _run("tag-from-version", "--version", "2026.12.0.dev1").stdout.strip() == "v2026.12.00-dev.1"


def test_cli_resolve_reads_stdin_tags():
    proc = _run("resolve", "--month", "2026.12", stdin="v2026.12.00\n")
    assert proc.stdout.strip() == "v2026.12.01-dev.1"


def test_cli_validate_exit_codes():
    assert _run("validate", "--version", "2026.12.0.dev1", "--tag", "v2026.12.00-dev.1").returncode == 0
    assert _run("validate", "--version", "2026.12.0.dev1", "--tag", "v2026.12.01-dev.1").returncode == 2


def test_cli_classify_env_mode():
    import os

    env = dict(os.environ, DEV_RELEASE_TAG="v2026.12.00-dev.1", COMMIT_SHA="f" * 40)
    proc = subprocess.run(
        [sys.executable, str(TOOL)], check=False, input="", capture_output=True, text=True, env=env,
    )
    assert proc.returncode == 0
    assert "channel=dev" in proc.stdout
    assert "stable=false" in proc.stdout


def test_cli_unknown_mode_fails():
    assert _run("bogus").returncode != 0