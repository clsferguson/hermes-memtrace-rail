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
