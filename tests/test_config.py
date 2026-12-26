"""Config tests: env overrides, timeout clamping, repo-id pinning, PATH lookup."""

from __future__ import annotations

from memtrace_rail import config


def test_defaults(monkeypatch):
    monkeypatch.delenv("MEMTRACE_RAIL_BIN", raising=False)
    monkeypatch.delenv("MEMTRACE_RAIL_HOOK_TIMEOUT_S", raising=False)
    monkeypatch.delenv("MEMTRACE_RAIL_REPO_ID", raising=False)
    monkeypatch.setattr(config.shutil, "which", lambda name: "/usr/bin/memtrace")
    assert config.router_bin() == "/usr/bin/memtrace"
    assert config.hook_timeout_s() == 5.0
    assert config.repo_id_override() is None


def test_timeout_clamped_to_bounds(monkeypatch):
    monkeypatch.setenv("MEMTRACE_RAIL_HOOK_TIMEOUT_S", "999")
    assert config.hook_timeout_s() == config.MAX_TIMEOUT_S
    monkeypatch.setenv("MEMTRACE_RAIL_HOOK_TIMEOUT_S", "0")
    assert config.hook_timeout_s() == config.MIN_TIMEOUT_S
    monkeypatch.setenv("MEMTRACE_RAIL_HOOK_TIMEOUT_S", "not-a-number")
    assert config.hook_timeout_s() == config.DEFAULT_TIMEOUT_S


def test_nonfinite_timeout_values_fall_back_to_default(monkeypatch):
    for raw in ("nan", "inf", "-inf", "Infinity", "NaN"):
        monkeypatch.setenv("MEMTRACE_RAIL_HOOK_TIMEOUT_S", raw)
        assert config.hook_timeout_s() == config.DEFAULT_TIMEOUT_S, raw


def test_client_timeout_leaves_headroom_below_host_budget(monkeypatch):
    # The host's pre_tool_call callback budget (plugins.hook_callback_timeout,
    # default 30s) fails CLOSED at the cap. The client timeout must stay strictly
    # below it with headroom for spawn/JSON/cleanup overhead -- even when the env
    # knob asks for the maximum 30s.
    monkeypatch.setenv("MEMTRACE_RAIL_HOOK_TIMEOUT_S", "30")
    monkeypatch.setattr(config, "host_hook_budget_s", lambda: 30.0)
    client = config.client_timeout_s()
    assert client < 30.0
    assert client == 30.0 - config.HOST_HEADROOM_S
    # A smaller custom host budget clamps the client timeout further below it.
    monkeypatch.setattr(config, "host_hook_budget_s", lambda: 5.0)
    assert config.client_timeout_s() < 5.0
    # A host budget too small for headroom + floor degrades to the floor, never above.
    monkeypatch.setattr(config, "host_hook_budget_s", lambda: 1.0)
    assert config.client_timeout_s() == config.MIN_TIMEOUT_S


def test_host_budget_reads_hermes_config_when_importable(monkeypatch):
    import sys
    import types

    fake_cfg = types.ModuleType("hermes_cli.config")
    fake_cfg.load_config_readonly = lambda: {"plugins": {"hook_callback_timeout": 7.5}}
    fake_pkg = types.ModuleType("hermes_cli")
    fake_pkg.config = fake_cfg
    monkeypatch.setitem(sys.modules, "hermes_cli", fake_pkg)
    monkeypatch.setitem(sys.modules, "hermes_cli.config", fake_cfg)
    assert config.host_hook_budget_s() == 7.5
    # Malformed/negative/non-finite configured budgets fall back to the documented default.
    for bad in ({"plugins": {"hook_callback_timeout": "x"}},
                {"plugins": {"hook_callback_timeout": -1}},
                {"plugins": {"hook_callback_timeout": float("nan")}},
                {"plugins": {}}, {}):
        fake_cfg.load_config_readonly = lambda b=bad: b
        assert config.host_hook_budget_s() == config.DEFAULT_HOST_BUDGET_S


def test_bin_override_wins_over_path(monkeypatch):
    monkeypatch.setenv("MEMTRACE_RAIL_BIN", "/custom/memtrace")
    assert config.router_bin() == "/custom/memtrace"


def test_unresolved_bin_falls_back_to_bare_name(monkeypatch):
    monkeypatch.delenv("MEMTRACE_RAIL_BIN", raising=False)
    monkeypatch.setattr(config.shutil, "which", lambda name: None)
    assert config.router_bin() == "memtrace"  # call time fails open, not import time


def test_repo_id_override_only_when_set(monkeypatch):
    monkeypatch.setenv("MEMTRACE_RAIL_REPO_ID", "  npm-mcp-server  ")
    assert config.repo_id_override() == "npm-mcp-server"
    monkeypatch.setenv("MEMTRACE_RAIL_REPO_ID", "   ")
    assert config.repo_id_override() is None
