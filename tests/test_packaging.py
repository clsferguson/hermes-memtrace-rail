"""Packaging sanity: manifest, license, README, hook script, no bundling."""

from __future__ import annotations

import os
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_plugin_manifest_declares_the_rail_hook():
    manifest = yaml.safe_load((REPO_ROOT / "plugin.yaml").read_text())
    assert manifest["name"] == "memtrace-rail"
    assert manifest["kind"] == "standalone"
    assert "pre_tool_call" in manifest["provides_hooks"]
    # No tools, no second daemon, no reindex claims in the manifest surface.
    assert "provides_tools" not in manifest


def test_license_and_readme_present():
    assert (REPO_ROOT / "LICENSE").read_text().startswith("MIT License")
    readme = (REPO_ROOT / "README.md").read_text().lower()
    for needle in ("memtrace", "opt-in", "fail open", "limitations"):
        assert needle in readme


def test_hook_script_is_executable_python():
    hook = REPO_ROOT / "hooks" / "memtrace-rail.py"
    assert hook.read_text().startswith("#!/usr/bin/env python3")
    assert os.access(hook, os.X_OK)


def test_no_memtrace_source_is_bundled():
    # Only the adapter package ships; no vendored memtrace code.
    py_files = sorted(p.name for p in (REPO_ROOT / "memtrace_rail").glob("*.py"))
    assert py_files == ["__init__.py", "config.py", "plugin_hooks.py", "pregate.py",
                        "route_client.py", "shell_hook.py", "translate.py"]
