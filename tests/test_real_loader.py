"""Real Hermes loader smoke: the exact README path-A install layout, end to end.

Uses the installed ``hermes_cli`` plugin machinery (manifest parse, directory
module load via ``load_package``, ``register(ctx)``, hook dispatch) -- not a
direct Python import -- in a temporary isolated HERMES_HOME with the fake router
and no live config/gateway. Proves the plugin is loadable as documented, the
``pre_tool_call`` callback is registered, and a Rail deny produces a useful block
carrying the find_symbol result while an allow shape produces no directive.

Skips when no Hermes core is importable (e.g. an isolated venv without one);
the structural layout checks in test_packaging.py run everywhere.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.conftest import install_fake_core

REPO_ROOT = Path(__file__).resolve().parent.parent
FAKE_BIN = str(REPO_ROOT / "tests" / "fake_memtrace.py")


def _find_hermes_workspace() -> str | None:
    """Locate an importable Hermes core workspace root.

    Preference: an already-importable ``hermes_cli`` (the running core), then the
    launcher code root (``~/.hermes/hermes-agent``), then the newest installed
    environment workspace. Returns None when no core is found (test skips).
    """
    try:
        import hermes_cli
        return str(Path(hermes_cli.__file__).resolve().parent.parent)
    except ImportError:
        pass
    candidates = []
    launcher_root = Path.home() / ".hermes" / "hermes-agent"
    if (launcher_root / "hermes_cli" / "plugins.py").is_file():
        candidates.append(launcher_root)
    installs = Path.home() / ".hermes" / "installs"
    if installs.is_dir():
        workspaces = [p for p in installs.glob("*/environments/*/workspace")
                      if (p / "hermes_cli" / "plugins.py").is_file()]
        candidates.extend(sorted(workspaces, key=lambda p: p.stat().st_mtime, reverse=True))
    for candidate in candidates:
        if (candidate / "hermes_cli" / "plugins.py").is_file():
            return str(candidate)
    return None


HERMES_WS = _find_hermes_workspace()

pytestmark = pytest.mark.skipif(HERMES_WS is None, reason="no importable Hermes core found")


def _install_readme_layout(home: Path) -> Path:
    """Copy plugin.yaml + root __init__.py + memtrace_rail/ per README path A."""
    plugin_dir = home / "plugins" / "memtrace-rail"
    plugin_dir.mkdir(parents=True)
    shutil.copy(REPO_ROOT / "plugin.yaml", plugin_dir / "plugin.yaml")
    shutil.copy(REPO_ROOT / "__init__.py", plugin_dir / "__init__.py")
    shutil.copytree(REPO_ROOT / "memtrace_rail", plugin_dir / "memtrace_rail")
    return plugin_dir


def test_real_loader_registers_hook_and_delivers_useful_deny(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(HERMES_WS)
    from hermes_cli.plugins import PluginManager
    from hermes_cli.plugins_discovery import _get_disabled_plugins, _get_enabled_plugins

    # Deterministic locality: the real core's import chain needs full runtime
    # deps (requests, ruamel) an isolated test env may lack; the fake core
    # reports the local backend the handler's gate expects.
    install_fake_core(monkeypatch, env_type="local")

    home = tmp_path / "hermes-home"
    plugin_dir = _install_readme_layout(home)
    (home / "config.yaml").write_text("plugins:\n  enabled:\n    - memtrace-rail\n")
    monkeypatch.setenv("HERMES_HOME", str(home))
    capture = str(tmp_path / "router-calls.jsonl")
    monkeypatch.setenv("MEMTRACE_RAIL_BIN", FAKE_BIN)
    monkeypatch.setenv("MEMTRACE_RAIL_FAKE_CAPTURE", capture)
    monkeypatch.setenv(
        "MEMTRACE_RAIL_FAKE_REPLY",
        json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": "Memtrace answered via find_symbol.\n\nnpm_mcp/tools.py:106-112",
            }
        }),
    )

    manager = PluginManager(str(home), owner_home=home)
    winners = manager._winning_manifests()
    assert "memtrace-rail" in winners, sorted(winners)
    manifest = winners["memtrace-rail"]
    assert manifest.path == str(plugin_dir)
    # The enable-list gate admits it (plugins.enabled names the plugin).
    assert manager._gate_manifest(
        manifest, _get_disabled_plugins(), _get_enabled_plugins(), frozenset(winners)
    )
    manager._load_plugin(manifest)
    loaded = manager._plugins["memtrace-rail"]
    assert loaded.error is None, loaded.error
    assert "pre_tool_call" in loaded.hooks_registered

    # Useful deny end to end through the real bounded dispatcher.
    results = manager.invoke_hook(
        "pre_tool_call", tool_name="terminal", args={"command": "rg npm_get_proxy_host"},
        task_id="", session_id="s1",
    )
    blocks = [r for r in results if isinstance(r, dict) and r.get("action") == "block"]
    assert blocks, results
    message = blocks[0]["message"]
    assert message.startswith("Memtrace Rail:")
    assert "npm_mcp/tools.py:106-112" in message  # the substitution is actually delivered
    # The router received the documented generic-host payload, argv-only.
    call = json.loads(Path(capture).read_text().splitlines()[-1])
    payload = json.loads(call["stdin"])
    assert payload["tool_name"] == "Bash"
    assert payload["tool_input"]["command"] == "rg npm_get_proxy_host"
    assert call["argv"][:5] == ["route", "--hook", "--host", "generic", "--json"]

    # Allow shape: no directive, the tool proceeds raw.
    monkeypatch.setenv(
        "MEMTRACE_RAIL_FAKE_REPLY",
        json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse"}}),
    )
    results = manager.invoke_hook(
        "pre_tool_call", tool_name="terminal", args={"command": "rg zzz_nomatch"},
        task_id="", session_id="s1",
    )
    assert [r for r in results if isinstance(r, dict) and r.get("action") == "block"] == []


def test_real_loader_host_timeout_headroom_applies(tmp_path, monkeypatch):
    # With a custom plugins.hook_callback_timeout below the adapter default, the
    # client timeout read by route_client stays under the host budget (the
    # fail-closed-at-cap boundary the README documents).
    monkeypatch.syspath_prepend(HERMES_WS)
    from memtrace_rail import config

    home = tmp_path / "hermes-home"
    (home / "plugins" / "memtrace-rail").mkdir(parents=True)
    (home / "config.yaml").write_text(
        "plugins:\n  enabled:\n    - memtrace-rail\n  hook_callback_timeout: 4\n"
    )
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("MEMTRACE_RAIL_HOOK_TIMEOUT_S", "30")
    assert config.host_hook_budget_s() == 4.0
    assert config.client_timeout_s() < 4.0