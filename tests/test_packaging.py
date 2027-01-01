"""Packaging sanity: manifest, license, README, hook script, no bundling."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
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


def test_root_entrypoint_exports_register():
    # Hermes directory plugins load <plugin-dir>/__init__.py as hermes_plugins.<slug>
    # and call its register(ctx); the repo root must ship that entry point next to
    # plugin.yaml (install path A copies plugin.yaml + __init__.py + memtrace_rail/).
    init = REPO_ROOT / "__init__.py"
    assert init.is_file()
    spec = importlib.util.spec_from_file_location("rail_root_probe", init)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(getattr(module, "register", None))


def test_installed_layout_loads_through_the_real_loader(tmp_path):
    # Build the exact README path-A layout in a temp dir and load its root
    # __init__.py the way hermes_cli.plugins_loader.load_package does: a parent
    # namespace module, spec_from_file_location with
    # submodule_search_locations=[plugin_dir], registered in sys.modules, exec.
    import types

    plugin_dir = tmp_path / "memtrace-rail"
    plugin_dir.mkdir()
    shutil.copy(REPO_ROOT / "plugin.yaml", plugin_dir / "plugin.yaml")
    shutil.copy(REPO_ROOT / "__init__.py", plugin_dir / "__init__.py")
    shutil.copytree(REPO_ROOT / "memtrace_rail", plugin_dir / "memtrace_rail")
    init_file = plugin_dir / "__init__.py"
    assert init_file.is_file()  # load_package raises FileNotFoundError otherwise
    parent = types.ModuleType("rail_probe")
    parent.__path__ = []
    parent.__package__ = "rail_probe"
    sys.modules["rail_probe"] = parent
    try:
        spec = importlib.util.spec_from_file_location(
            "rail_probe.layout", init_file, submodule_search_locations=[str(plugin_dir)],
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules["rail_probe.layout"] = module
        spec.loader.exec_module(module)
        assert callable(module.register)
    finally:
        for name in list(sys.modules):
            if name == "rail_probe" or name.startswith("rail_probe."):
                sys.modules.pop(name, None)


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
    assert py_files == ["__init__.py", "backend.py", "config.py", "plugin_hooks.py",
                        "pregate.py", "route_client.py", "shell_hook.py", "translate.py", "workspace.py"]
