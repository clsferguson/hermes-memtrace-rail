"""Cwd-anchor regression (root cause t_93b9e076).

Memtrace discovers its data store by walking up from the ROUTER PROCESS cwd,
then resolves the attempt's repo inside that store. When a Hermes worker runs
with a cwd under an unrelated or stale ``.memdb`` (e.g. an orphaned
``~/.hermes/.memdb``), the repo lookup misses and Rail fails open to raw
execution even for an exact indexed hit. The router subprocess must therefore
run in the trusted attempt cwd (the payload's ``cwd``), so store and repo
resolution follow where the command actually executes.

The first test is a unit-level anchor check; the second exercises the REAL
Hermes dispatch (PluginManager hook load + bounded invoke) across the
hit/escape/miss matrix and asserts the anchored cwd on every router call.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from memtrace_rail import route_client
from tests.conftest import allow_reply, deny_reply, install_fake_core
from tests.test_real_loader import (
    FAKE_BIN,
    _find_hermes_workspace,
    _install_readme_layout,
)


def test_router_subprocess_runs_in_trusted_cwd(fake_router, tmp_path):
    trusted = tmp_path / "trusted-cwd"
    trusted.mkdir()
    with fake_router(reply=deny_reply("hit at pregate.py:49")) as router:
        outcome = route_client.call_route(
            {"cwd": str(trusted), "tool_input": {"command": "rg should_forward"}},
            timeout_s=10,
        )
    assert not outcome.fail_open
    call = router.calls()[0]
    # RED before the fix: the fake records the pytest process cwd, not the trusted one.
    assert call["cwd"] == str(trusted)


def test_router_cwd_anchor_falls_back_to_inherit_when_untrusted(fake_router, tmp_path):
    # A blank/absent trusted cwd must not crash or anchor somewhere wrong:
    # subprocess inherits the firing process cwd (cwd=None), exactly as before.
    with fake_router(reply=allow_reply()) as router:
        outcome = route_client.call_route({"tool_input": {"command": "rg foo"}}, timeout_s=10)
    assert not outcome.fail_open
    assert router.calls()[0]["cwd"]  # some real cwd was used, never empty


def test_real_dispatch_anchors_router_cwd_and_preserves_hit_escape_miss(tmp_path, monkeypatch):
    hermes_ws = _find_hermes_workspace()
    if hermes_ws is None:
        pytest.skip("no importable Hermes core found")
    monkeypatch.syspath_prepend(hermes_ws)
    from hermes_cli.plugins import PluginManager

    # Deterministic locality (see test_real_loader): fake core, local backend.
    install_fake_core(monkeypatch, env_type="local")

    home = tmp_path / "hermes-home"
    plugin_dir = _install_readme_layout(home)
    (home / "config.yaml").write_text("plugins:\n  enabled:\n    - memtrace-rail\n")
    monkeypatch.setenv("HERMES_HOME", str(home))
    capture = str(tmp_path / "router-calls.jsonl")
    monkeypatch.setenv("MEMTRACE_RAIL_BIN", FAKE_BIN)
    monkeypatch.setenv("MEMTRACE_RAIL_FAKE_CAPTURE", capture)

    manager = PluginManager(str(home), owner_home=plugin_dir.parent.parent)
    winners = manager._winning_manifests()
    assert "memtrace-rail" in winners, sorted(winners)
    manager._load_plugin(winners["memtrace-rail"])
    loaded = manager._plugins["memtrace-rail"]
    assert loaded.error is None, loaded.error
    assert "pre_tool_call" in loaded.hooks_registered

    workdir = tmp_path / "work"
    workdir.mkdir()

    # Hit: Rail deny -> block carrying the substitution; router ran IN the workdir.
    monkeypatch.setenv("MEMTRACE_RAIL_FAKE_REPLY", deny_reply("hit at pregate.py:49"))
    results = manager.invoke_hook(
        "pre_tool_call", tool_name="terminal",
        args={"command": "rg should_forward", "workdir": str(workdir)},
        task_id="", session_id="s-anchor",
    )
    blocks = [r for r in results if isinstance(r, dict) and r.get("action") == "block"]
    assert blocks, results
    assert blocks[0]["message"].startswith("Memtrace Rail:")
    assert json.loads(Path(capture).read_text().splitlines()[-1])["cwd"] == str(workdir)

    # Escape hatch: forwarded verbatim (no compound tokens); allow reply -> raw proceeds.
    monkeypatch.setenv("MEMTRACE_RAIL_FAKE_REPLY", allow_reply())
    results = manager.invoke_hook(
        "pre_tool_call", tool_name="terminal",
        args={"command": "rg should_forward # raw-search-ok", "workdir": str(workdir)},
        task_id="", session_id="s-anchor",
    )
    assert [r for r in results if isinstance(r, dict) and r.get("action") == "block"] == []
    assert json.loads(Path(capture).read_text().splitlines()[-1])["cwd"] == str(workdir)

    # Miss: unique query; allow reply -> raw proceeds.
    results = manager.invoke_hook(
        "pre_tool_call", tool_name="terminal",
        args={"command": "rg zqx_unique_miss_9f3k", "workdir": str(workdir)},
        task_id="", session_id="s-anchor",
    )
    assert [r for r in results if isinstance(r, dict) and r.get("action") == "block"] == []
    assert json.loads(Path(capture).read_text().splitlines()[-1])["cwd"] == str(workdir)