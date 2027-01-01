"""Offline structural tests for the dev-release workflow and channel docs.

These guard the contract without contacting GitHub: owned-fork + exact-ref
guard, minimal permissions, SHA-pinned actions, gate ordering, prerelease-only
promotion, and the unchanged main-only stable CI workflow.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "dev-release.yml"
STABLE_CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"
DOCS = REPO_ROOT / "docs" / "release-channels.md"
TOOL = REPO_ROOT / "scripts" / "release_version.py"


@pytest.fixture(scope="module")
def wf() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def test_workflow_exists_and_is_named(wf):
    assert WORKFLOW.is_file()
    assert wf["name"] == "Dev release"


def test_triggers_are_dev_push_and_explicit_dispatch(wf):
    on = wf[True] if True in wf else wf["on"]  # YAML parses bare `on` as boolean key
    assert on["push"]["branches"] == ["dev"]
    assert "workflow_dispatch" in on
    assert on["workflow_dispatch"]["inputs"]["ref"]["description"].lower().startswith("exact branch ref")


def test_top_level_permissions_are_empty(wf):
    assert wf["permissions"] == {}


def test_owned_fork_and_exact_ref_guard(wf):
    cond = wf["jobs"]["classify"]["if"]
    assert "github.repository == 'clsferguson/hermes-memtrace-rail'" in cond
    assert "github.ref == 'refs/heads/dev'" in cond
    assert "inputs.ref == '' || inputs.ref == 'dev'" in cond


def test_gate_ordering(wf):
    jobs = wf["jobs"]
    assert jobs["test"]["needs"] == "classify"
    assert set(jobs["build-smoke"]["needs"]) == {"classify", "test"}
    assert set(jobs["promote"]["needs"]) == {"classify", "build-smoke"}
    assert jobs["promote"]["if"] == "needs.classify.outputs.skip != 'true'"


def test_least_privilege_per_job(wf):
    for name in ("classify", "test", "build-smoke"):
        assert wf["jobs"][name]["permissions"] == {"contents": "read"}
    assert wf["jobs"]["promote"]["permissions"] == {"contents": "write"}


def test_all_actions_sha_pinned(wf):
    text = WORKFLOW.read_text()
    uses = re.findall(r"uses:\s*(\S+)", text)
    assert uses, "no actions referenced?"
    for entry in uses:
        assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", entry), f"unpinned action: {entry}"


def test_promote_is_prerelease_only_never_latest(wf):
    text = WORKFLOW.read_text()
    promote = text[text.index("  promote:"):]
    assert "--prerelease" in promote
    assert ":latest" not in promote
    assert "gh release upload" in promote  # source artifact ships with the release
    assert "--verify-tag" in promote
    assert "--clobber" not in promote
    assert "gh release download" in promote
    assert "TAG_SHA" in promote and "CANDIDATE_SHA" in promote


def test_promote_verifies_exact_tested_digest(wf):
    promote = WORKFLOW.read_text()[WORKFLOW.read_text().index("  promote:"):]
    assert "needs.build-smoke.outputs.digest" in promote
    assert "Digest mismatch" in promote


def test_build_smoke_uses_real_loader_pattern(wf):
    smoke = WORKFLOW.read_text()
    assert "submodule_search_locations" in smoke
    assert "spec_from_file_location" in smoke
    assert "git archive" in smoke and "gzip -n" in smoke  # deterministic artifact


def test_tool_is_executable_python():
    assert TOOL.is_file()
    assert TOOL.read_text().startswith("#!/usr/bin/env python3")


def test_docs_describe_both_channels():
    text = DOCS.read_text().lower()
    for needle in ("stable channel", "dev channel", "vyyyy.mm.nn-dev.n", "2026.12.0.dev1",
                   "collision-safe", "month rollover", "rollback", "--ref", "prerelease"):
        assert needle in text, f"docs/release-channels.md missing {needle!r}"


def test_stable_ci_unchanged_main_only():
    ci = yaml.safe_load(STABLE_CI.read_text())
    on = ci[True] if True in ci else ci["on"]
    assert on["push"]["branches"] == ["main"]
    assert "pull_request" not in on
    assert "dev" not in str(on)
    assert any(step.get("run") == "python scripts/release_version.py check-stable"
               for step in ci["jobs"]["test"]["steps"])


def test_actionlint_passes():
    actionlint = shutil.which("actionlint") or "/home/cory/bin/actionlint"
    if not Path(actionlint).exists():
        pytest.skip("actionlint not installed")
    proc = subprocess.run(
        [actionlint, str(WORKFLOW), str(STABLE_CI)], check=False, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

def test_each_gate_recreates_and_checks_candidate(wf):
    for name in ("test", "build-smoke", "promote"):
        step = next(step for step in wf["jobs"][name]["steps"]
                    if step.get("name") == "Recreate and verify exact stamped candidate")
        assert step["env"]["CANDIDATE"] == "${{ needs.classify.outputs.candidate-sha }}"
        assert "prepare --version" in step["run"]
        assert 'test "${ACTUAL}" = "${CANDIDATE}"' in step["run"]


def test_dev_promotion_is_serialized_and_guards_branch_head(wf):
    assert wf["concurrency"]["cancel-in-progress"] is False
    for name in ("classify", "test", "build-smoke"):
        assert wf["jobs"][name]["steps"][0]["with"]["persist-credentials"] is False
    promote = WORKFLOW.read_text().split("  promote:", 1)[1]
    assert "git ls-remote --exit-code origin refs/heads/dev" in promote
    assert "git push origin" in promote and "--force" not in promote
    assert "refs/heads/main" not in promote


def test_release_parser_installed_before_candidate_commands(wf):
    for name in ("classify", "test", "build-smoke", "promote"):
        steps = wf["jobs"][name]["steps"]
        install = next(i for i, step in enumerate(steps)
                       if "-r requirements-release.txt" in step.get("run", ""))
        prepare = next(i for i, step in enumerate(steps)
                       if "release_version.py prepare" in step.get("run", ""))
        assert install < prepare
