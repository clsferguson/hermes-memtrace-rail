"""Offline tests for the CalVer dev-channel release tool (scripts/release_version.py).

Covers normalization (padded human-facing tag <-> normalized PEP 440 version),
collision-safe sequencing with month rollover, stamp/plan idempotency and drift
detection, and the live version surface of this repository.
"""

from __future__ import annotations

import importlib.util
import re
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


# --- live surface (channel-aware) --------------------------------------------


def _copy_tree(tmp_path: Path) -> tuple[Path, Path]:
    """A disposable copy of the real manifest/changelog version surfaces."""
    tree = tmp_path / "tree"
    tree.mkdir()
    manifest = tree / "plugin.yaml"
    manifest.write_text((REPO_ROOT / "plugin.yaml").read_text())
    changelog = tree / "CHANGELOG.md"
    changelog.write_text((REPO_ROOT / "CHANGELOG.md").read_text())
    return manifest, changelog


def _stamp_stable(version: str, manifest: Path, changelog: Path, *, date: str) -> None:
    """Stable-channel stamp: the release tool is dev-only by design ("this tool
    never rewrites it on ``main``"), so a separately approved stable promotion
    rewrites the same two surfaces directly (README checklist step 2)."""
    text = manifest.read_text()
    manifest.write_text(re.sub(r"(?m)^version:\s*\S+\s*$", f"version: {version}", text, count=1))
    changelog_text = changelog.read_text()
    if re.search(re.escape(f"## [{version}]"), changelog_text):
        return
    heading = f"## [{version}] - {date}\n\n"
    match = re.search(r"(?m)^## \[", changelog_text)
    assert match is not None, "changelog has no entry heading to insert above"
    changelog.write_text(changelog_text[: match.start()] + heading + changelog_text[match.start():])


def _live_version_guard(manifest: Path, changelog_text: str) -> str:
    """The channel-aware live version guard; returns the detected channel.

    Vera t_9790620d finding 3: the dev-only normalizer previously ran on the
    live manifest twice, so a stable stamp (``2026.12.01``, no dev prerelease
    component) failed both live checks. Each channel keeps its full consistency
    check: dev -- normalized round-trip, padded tag derivation, validate;
    stable -- CalVer shape and verbatim changelog synchronization.
    """
    version = rv._read_manifest_version(manifest)
    entries = rv.changelog_versions(changelog_text)
    assert entries, "CHANGELOG.md must declare at least one entry"
    try:
        normalized = rv.normalize(version)
    except ValueError:
        assert rv.CALVER_RE.match(version), f"stable manifest version is not CalVer: {version!r}"
        assert entries[0] == version, (
            f"CHANGELOG newest entry {entries[0]!r} != manifest {version!r}"
        )
        return "stable"
    assert normalized == version, f"manifest version is not normalized: {version!r}"
    tag = rv.tag_from_version(version)
    assert rv.DEV_TAG_RE.fullmatch(tag)
    assert rv.normalize(tag) == version
    rv.validate(version, tag)
    assert entries[0] == normalized
    return "dev"


def test_live_manifest_version_matches_its_channel():
    channel = _live_version_guard(REPO_ROOT / "plugin.yaml",
                                  (REPO_ROOT / "CHANGELOG.md").read_text())
    assert channel in ("dev", "stable")


def test_live_changelog_newest_entry_equals_manifest():
    version = rv._read_manifest_version(REPO_ROOT / "plugin.yaml")
    entries = rv.changelog_versions((REPO_ROOT / "CHANGELOG.md").read_text())
    assert entries, "CHANGELOG.md must declare at least one entry"
    expected = version if not _is_dev_version(version) else rv.normalize(version)
    assert entries[0] == expected


def _is_dev_version(version: str) -> bool:
    try:
        rv.normalize(version)
    except ValueError:
        return False
    return True


def _history_tags(entries: list[str]) -> list[str]:
    """Tag forms of copied changelog entries, for collision-safe resolve()."""
    tags = []
    for entry in entries:
        if rv.CALVER_RE.fullmatch(entry):
            tags.append(f"v{entry}")
            continue
        try:
            tags.append(rv.tag_from_version(entry))
        except ValueError:
            continue  # an unmappable historical entry cannot collide
    return tags


def _next_dev_tag(entries: list[str]) -> str:
    """A dev version guaranteed absent from the copied history: the next
    unused slot for the newest entry's month, exactly as the release tool's
    own collision-safe resolve() would pick it (Vera t_274436f3 finding 3:
    a hardcoded stamp collides once a later release occupies it)."""
    year, month = entries[0].split(".")[:2]
    month = f"{year}.{int(month):02d}"
    return rv.resolve(month, _history_tags(entries))


def _next_stable_tag(entries: list[str]) -> str:
    """A stable version guaranteed absent from the copied history: the first
    unoccupied NN slot of the newest entry's month."""
    year, month = entries[0].split(".")[:2]
    month = f"{year}.{int(month):02d}"
    occupied = {e for e in entries if rv.CALVER_RE.fullmatch(e)}
    for nn in range(100):
        candidate = f"{month}.{nn:02d}"
        if candidate not in occupied:
            return candidate
    raise AssertionError(f"month {month} exhausted stable slots")


def test_copied_tree_dev_bump_passes_the_live_guard(tmp_path):
    # Exercise a real copied-tree dev bump (not just a helper fixture): the
    # release tool stamps the copied manifest and changelog, and the
    # channel-aware guard passes on the dev channel. The stamped version is
    # DERIVED from the copied history (the next unused dev slot), never
    # hardcoded: once a later release occupies dev.N, a hardcoded stamp
    # re-stamps an already-present historical heading while the manifest moves
    # backwards, and the strict guard rightly rejects the mismatch (Vera
    # t_274436f3 finding 3). Both surfaces must really change.
    manifest, changelog = _copy_tree(tmp_path)
    before_text = changelog.read_text()
    entries = rv.changelog_versions(before_text)
    assert entries, "copied changelog must declare at least one entry"
    tag = _next_dev_tag(entries)
    assert tag not in _history_tags(entries)  # absent from the copied history
    rv.stamp(tag, manifest, changelog, date="2026-12-30")
    assert rv._read_manifest_version(manifest) == rv.normalize(tag)
    assert changelog.read_text() != before_text  # the changelog really changes
    assert _live_version_guard(manifest, changelog.read_text()) == "dev"


def test_dev_bump_control_hardcoded_history_rejected(tmp_path):
    # Finding-3 mechanism control (Vera's next-release reproducer): with the
    # copied history advanced one further (a valid dev.4 stamp on top), the
    # OLD hardcoded re-stamp of dev.3 would move the manifest backwards.
    # Reject it before writing either file. The derived next-unused version
    # is absent from the advanced
    # history, changes both surfaces, and passes the guard.
    manifest, changelog = _fixture(tmp_path)
    rv.stamp("v2026.12.00-dev.3", manifest, changelog, date="2026-12-30")
    rv.stamp("v2026.12.00-dev.4", manifest, changelog, date="2026-12-31")
    entries = rv.changelog_versions(changelog.read_text())
    assert entries[0] == "2026.12.0.dev4"
    before = manifest.read_text(), changelog.read_text()
    with pytest.raises(ValueError, match="historical changelog release"):
        rv.stamp("v2026.12.00-dev.3", manifest, changelog, date="2026-12-30")
    assert (manifest.read_text(), changelog.read_text()) == before
    tag = _next_dev_tag(entries)
    assert tag not in _history_tags(entries)
    rv.stamp(tag, manifest, changelog, date="2026-12-30")
    assert rv._read_manifest_version(manifest) == rv.normalize(tag)
    assert _live_version_guard(manifest, changelog.read_text()) == "dev"


def test_copied_tree_stable_stamp_passes_the_live_guard(tmp_path):
    # The exact reproduced blocker: stamping both surfaces with a stable
    # version used to fail the dev-only live checks ("missing dev
    # prerelease component"); the channel-aware guard passes on stable. The
    # version is DERIVED absent from the copied history -- the same
    # hardcoded-history assumption the dev fixture avoids (Vera t_274436f3
    # finding 3) -- and both surfaces must really change.
    manifest, changelog = _copy_tree(tmp_path)
    before_text = changelog.read_text()
    entries = rv.changelog_versions(before_text)
    assert entries, "copied changelog must declare at least one entry"
    version = _next_stable_tag(entries)
    assert version not in entries
    _stamp_stable(version, manifest, changelog, date="2026-12-31")
    assert rv._read_manifest_version(manifest) == version
    assert changelog.read_text() != before_text  # the changelog really changes
    assert _live_version_guard(manifest, changelog.read_text()) == "stable"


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

# --- automatic workflow metadata selection ---------------------------------

def test_auto_release_selects_next_and_reuses_identical_tag(tmp_path):
    manifest, changelog = _fixture(tmp_path, "2026.12.0.dev2")
    changelog.write_text("## [2026.12.0.dev2] - 2026-12-30\n")
    old_sha, new_sha = "a" * 40, "b" * 40
    tags = {"v2026.12.00-dev.2": old_sha}
    assert rv.automatic_tag(manifest, changelog, tags, new_sha, "2026-12-30") == (
        "v2026.12.00-dev.3"
    )
    assert rv.automatic_tag(manifest, changelog, tags, old_sha, "2027-01-01") == (
        "v2026.12.00-dev.2"
    )
    assert rv.automatic_tag(manifest, changelog, tags, new_sha, "2027-01-01") == (
        "v2027.01.00-dev.1"
    )
    rv.stamp("v2026.12.00-dev.3", manifest, changelog, date="2026-12-30")
    # Resume when the metadata commit was pushed but the tag did not make it.
    assert rv.automatic_tag(manifest, changelog, tags, new_sha, "2026-12-30") == (
        "v2026.12.00-dev.3"
    )


def test_resolve_never_reuses_gap():
    assert rv.resolve("2026.12", ["v2026.12.00-dev.3"]) == "v2026.12.00-dev.4"


def test_remote_tag_parser(tmp_path):
    f = tmp_path / "refs"
    f.write_text(f"{'a' * 40}\trefs/tags/v2026.12.00-dev.2\n")
    assert rv.read_tag_refs(f) == {"v2026.12.00-dev.2": "a" * 40}
    f.write_text("bad\trefs/heads/main\n")
    with pytest.raises(ValueError):
        rv.read_tag_refs(f)


def test_prepare_candidate_reproducible_across_checkouts(tmp_path):
    first = tmp_path / "first"
    first.mkdir()
    _manifest, changelog = _fixture(first, "2026.12.0.dev2")
    changelog.write_text("## [2026.12.0.dev2] - 2026-12-30\n")
    (first / "source.py").write_text("print('unchanged')\n")

    def git(root, *args):
        return subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, text=True,
        ).stdout.strip()

    git(first, "init")
    git(first, "add", ".")
    git(first, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-m", "source")
    base = git(first, "rev-parse", "HEAD")
    second = tmp_path / "second"
    git(tmp_path, "clone", str(first), str(second))
    a = rv.prepare_candidate("2026.12.0.dev3", "2026-12-30", first)
    b = rv.prepare_candidate("2026.12.0.dev3", "2026-12-30", second)
    assert a == b and a != base
    assert git(first, "diff", "--name-only", base, a).splitlines() == [
        "CHANGELOG.md", "plugin.yaml",
    ]
    assert rv.prepare_candidate("2026.12.0.dev3", "2026-12-30", first) == a
    assert git(first, "status", "--porcelain") == ""


@pytest.mark.parametrize("tag", ["v2027.01.00-dev.1", "v2027.09.01-dev.5", "v2027.10.00-dev.1"])
def test_rollover_stamp_plan_and_live_guard(tmp_path, tag):
    manifest, changelog = _fixture(tmp_path)
    rv.stamp(tag, manifest, changelog, date="2027-01-01")
    fields = rv.plan(manifest, changelog, [], "a" * 40)
    assert fields["tag"] == tag
    assert _live_version_guard(manifest, changelog.read_text()) == "dev"
    assert _next_dev_tag(rv.changelog_versions(changelog.read_text()))
    assert _next_stable_tag(rv.changelog_versions(changelog.read_text()))


def test_auto_plan_can_start_from_stable_metadata(tmp_path):
    manifest, changelog = _fixture(tmp_path)
    assert rv.automatic_tag(
        manifest, changelog, {"v2026.12.00": "a" * 40}, "a" * 40, "2026-12-31",
    ) == "v2026.12.01-dev.1"


@pytest.mark.parametrize("tag", ["v2027.00.00-dev.1", "v2027.13.00-dev.1"])
def test_invalid_calendar_month_rejected(tag):
    with pytest.raises(ValueError):
        rv.normalize(tag)
    with pytest.raises(ValueError):
        rv.resolve(tag[1:8], [])


@pytest.mark.parametrize("bad", [
    "2027.01.0.dev2", "2026.12.003.dev4", "2027.1.00",
    "2027.13.00", "v2027.01.00", "2027.1.0.dev02",
])
def test_release_gates_reject_malformed_newest_heading(tmp_path, bad):
    manifest, changelog = _fixture(tmp_path, "2026.12.0.dev3")
    changelog.write_text(f"## [{bad}] - 2027-01-01\n## [2026.12.0.dev3]\n")
    with pytest.raises(ValueError, match="invalid changelog release heading"):
        rv.plan(manifest, changelog, [], "a" * 40)
    with pytest.raises(ValueError, match="invalid changelog release heading"):
        rv.automatic_tag(manifest, changelog, {}, "a" * 40, "2027-01-01")
    before = manifest.read_text()
    with pytest.raises(ValueError, match="invalid changelog release heading"):
        rv.stamp("v2027.01.00-dev.1", manifest, changelog)
    assert manifest.read_text() == before


def test_nonrelease_headings_are_ignored_and_preserved(tmp_path):
    manifest, changelog = _fixture(tmp_path)
    changelog.write_text("# Changes\n## [Unreleased]\nNotes\n## Overview\n"
                         "## [2026.12.00] - 2026-12-28\n")
    assert rv.changelog_versions(changelog.read_text()) == ["2026.12.00"]
    assert rv.require_stable(manifest, changelog) == "2026.12.00"
    rv.stamp("v2027.01.00-dev.1", manifest, changelog)
    assert changelog.read_text().index("## [Unreleased]") < changelog.read_text().index("## [2027.1.0.dev1]")
    assert rv.changelog_versions(changelog.read_text()) == ["2027.1.0.dev1", "2026.12.00"]


def test_stable_channel_gate_rejects_dev_metadata(tmp_path):
    manifest, changelog = _fixture(tmp_path)
    assert _run("check-stable", "--manifest", str(manifest), "--changelog", str(changelog)).returncode == 0
    rv.stamp("v2026.12.00-dev.1", manifest, changelog)
    assert rv.plan(manifest, changelog, [], "a" * 40)["channel"] == "dev"
    result = _run("check-stable", "--manifest", str(manifest), "--changelog", str(changelog))
    assert result.returncode == 2
    assert "stable channel requires" in result.stderr


@pytest.mark.parametrize("version", ["2026.12.00", "2026.12.0.dev3"])
@pytest.mark.parametrize("heading", [
    "  ## [2027.01.02.dev2]",
    "   ## [2027-01.02]",
    "## [2027. 01.02]",
    "## [2027 .01.02]",
    " ## [2027.01.02",
    "  ## [2027.01.02]",
])
def test_release_gate_rejects_newest_heading_on_both_channels(tmp_path, version, heading):
    manifest, changelog = _fixture(tmp_path, version)
    changelog.write_text(f"{heading}\n## [{version}]\n")
    if rv.CALVER_RE.fullmatch(version):
        result = _run("check-stable", "--manifest", str(manifest), "--changelog", str(changelog))
        assert result.returncode == 2
        assert "changelog" in result.stderr
    else:
        with pytest.raises(ValueError, match="changelog"):
            rv.plan(manifest, changelog, [], "a" * 40)
    with pytest.raises(ValueError, match="changelog"):
        rv.automatic_tag(manifest, changelog, {}, "a" * 40, "2027-01-01")


@pytest.mark.parametrize("version", ["2026.12.00", "2026.12.0.dev3"])
@pytest.mark.parametrize("fence", ["\x60\x60\x60", "\x60\x60\x60\x60", "~~~", "~~~~"])
def test_code_examples_and_numbered_topics_are_not_releases(tmp_path, version, fence):
    manifest, changelog = _fixture(tmp_path, version)
    example = (
        f"## [3. Troubleshooting]\n\n  {fence}markdown\n"
        "## [2027.01.02.dev2]\n"
        f"{fence[0] * (len(fence) - 1)}\n"
        f"## [{version}]\n"
        f"{fence}   \n\n"
    )
    real = f"## [{version}] - 2026-12-28\n"
    changelog.write_text(example + real)
    assert rv.changelog_versions(changelog.read_text()) == [version]
    if rv.CALVER_RE.fullmatch(version):
        assert _run("check-stable", "--manifest", str(manifest), "--changelog", str(changelog)).returncode == 0
    else:
        assert rv.plan(manifest, changelog, [], "a" * 40)["version"] == version
    assert rv.automatic_tag(manifest, changelog, {}, "a" * 40, "2027-01-01") == "v2027.01.00-dev.1"
    rv.stamp("v2027.01.00-dev.1", manifest, changelog, date="2027-01-01")
    assert changelog.read_text() == example + "## [2027.1.0.dev1] - 2027-01-01\n\n" + real
    assert rv.changelog_versions(changelog.read_text()) == ["2027.1.0.dev1", version]
    assert rv.plan(manifest, changelog, [], "a" * 40)["version"] == "2027.1.0.dev1"


@pytest.mark.parametrize("history", [
    ["2026.12.0.dev3", "2026.12.00", "2026.12.0.dev4"],
    ["2026.12.0.dev3", "2026.12.00", "2026.12.0.dev3"],
    ["2026.12.00", "2026.12.0.dev3", "2026.12.00"],
])
def test_release_guards_reject_nonadjacent_order_or_duplicate(tmp_path, history):
    manifest, changelog = _fixture(tmp_path, history[0])
    changelog.write_text("".join(f"## [{entry}]\n" for entry in history))
    with pytest.raises(ValueError, match="out of order|duplicate"):
        rv.automatic_tag(manifest, changelog, {}, "a" * 40, "2027-01-01")
    if rv.CALVER_RE.fullmatch(history[0]):
        assert _run("check-stable", "--manifest", str(manifest), "--changelog", str(changelog)).returncode == 2
    else:
        with pytest.raises(ValueError, match="out of order|duplicate"):
            rv.plan(manifest, changelog, [], "a" * 40)


def test_same_slot_stable_boundary_preserves_descending_dev_sequence(tmp_path):
    manifest, changelog = _fixture(tmp_path, "2026.12.0.dev3")
    changelog.write_text("## [2026.12.0.dev3]\n## [2026.12.00]\n## [2026.12.0.dev2]\n")
    assert rv.plan(manifest, changelog, [], "a" * 40)["version"] == "2026.12.0.dev3"


def test_stamp_rejects_insertion_inside_unclosed_fence(tmp_path):
    manifest, changelog = _fixture(tmp_path)
    changelog.write_text("~~~markdown\n## [2026.12.00]\n")
    before = manifest.read_text(), changelog.read_text()
    with pytest.raises(ValueError, match="visible newest"):
        rv.stamp("v2027.01.00-dev.1", manifest, changelog)
    assert (manifest.read_text(), changelog.read_text()) == before


# --- CommonMark block structure regression matrix (Vera #750) ---------------

def _fixture_cli(root, *args):
    import os

    return subprocess.run(
        [sys.executable, str(TOOL), *args], cwd=root,
        env=dict(os.environ, COMMIT_SHA="a" * 40),
        input="", capture_output=True, text=True, check=False,
    )


def _channel_commands(version):
    lane = ("check-stable",) if rv.CALVER_RE.fullmatch(version) else ("plan",)
    return [lane, ("auto-plan", "--refs-file", "refs", "--date", "2027-01-01")]


@pytest.mark.parametrize("version", ["2027.01.01", "2027.1.1.dev2"])
def test_comment_fence_markers_cannot_hide_malformed_release(tmp_path, version):
    manifest, changelog = _fixture(tmp_path, version)
    (tmp_path / "refs").write_text("")
    changelog.write_text(
        "<!--\n~~~\n-->\n\n## [2027.01.02.dev9]\n\n<!--\n~~~\n-->\n\n"
        f"## [{version}]\n"
    )
    before = manifest.read_bytes(), changelog.read_bytes()
    for command in [*_channel_commands(version), ("stamp", "--version", "v2027.01.02-dev.1")]:
        result = _fixture_cli(tmp_path, *command)
        assert result.returncode == 2, result.stdout + result.stderr
        assert "invalid changelog release heading" in result.stderr
        assert (manifest.read_bytes(), changelog.read_bytes()) == before


@pytest.mark.parametrize("version", ["2027.01.01", "2027.1.1.dev2"])
@pytest.mark.parametrize("prefix", [
    "<!--\n## [2027.01.02]\n-->\n\n",
    "- Example\n\n  ~~~\n  demo\n    ~~~\n\n",
    "~~~\ndemo\n~~~\u00a0\n## [2027.01.02.dev9]\n~~~\n\n",
    "> ## [2027.01.02.dev9]\n\n- Example\n\n  ## [2027.01.02.dev9]\n\n",
    ("<!--\n~~~\n-->\n\n- Example\n\n  ~~~\n  demo\n    ~~~\n\n"
    "~~~\n~~~\u00a0\n## [2027.01.02.dev9]\n~~~\n\n"),
    "Ordinary text with a Unicode separator\u2028still on one line.\n\n",
])
def test_root_heading_gate_and_stamp_use_actual_block_positions(tmp_path, version, prefix):
    manifest, changelog = _fixture(tmp_path, version)
    (tmp_path / "refs").write_text("")
    real = f"## [{version}]\n"
    changelog.write_text(prefix + real)
    for command in _channel_commands(version):
        result = _fixture_cli(tmp_path, *command)
        assert result.returncode == 0, result.stdout + result.stderr
    target = "v2027.01.02-dev.1"
    result = _fixture_cli(tmp_path, "stamp", "--version", target)
    assert result.returncode == 0, result.stderr
    stamped = changelog.read_text()
    assert stamped.startswith(prefix + "## [2027.1.2.dev1] - ")
    assert stamped.endswith(real)
    assert rv.changelog_versions(stamped) == ["2027.1.2.dev1", version]
    assert _fixture_cli(tmp_path, "plan").returncode == 0
    before = manifest.read_bytes(), changelog.read_bytes()
    assert _fixture_cli(tmp_path, "stamp", "--version", target).returncode == 0
    assert (manifest.read_bytes(), changelog.read_bytes()) == before


@pytest.mark.parametrize("prefix", ["<!--\n", "~~~markdown\n", "<script>\n"])
def test_stamp_rejects_invisible_append_without_mutating_files(tmp_path, prefix):
    manifest, changelog = _fixture(tmp_path)
    changelog.write_text(prefix + "## [2026.12.00]\n")
    before = manifest.read_bytes(), changelog.read_bytes()
    result = _fixture_cli(tmp_path, "stamp", "--version", "v2027.01.00-dev.1")
    assert result.returncode == 2
    assert "visible newest" in result.stderr
    assert (manifest.read_bytes(), changelog.read_bytes()) == before


def test_commonmark_source_offsets_accept_crlf_and_cr():
    text = "<!--\r\n~~~\r\n-->\r\n\r  ## [2027.01.01]\r"
    assert rv._release_headings(text) == [(text.index("  ##"), "2027.01.01")]
