"""Shared test fixtures: fake-router env plumbing."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
FAKE_BIN = str(REPO_ROOT / "tests" / "fake_memtrace.py")


def deny_reply(reason: str = "Memtrace answered via find_symbol.\n\nfile.py:10-20") -> str:
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    )


def allow_reply() -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse"}})


def context_only_reply() -> str:
    """Daemon-down / unowned shape: context only, no permissionDecision."""
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "additionalContext": "Memtrace Rail: no running daemon declares the workspace.",
            }
        }
    )


class FakeRouter:
    """Context manager pointing MEMTRACE_RAIL_* at the fake router binary."""

    def __init__(self, tmp_path: Path, *, reply: str | None = None, exit_code: str = "0",
                 sleep: str = "0", bin_path: str | None = None, extra_env: dict | None = None):
        self.capture = str(tmp_path / "router-calls.jsonl")
        self.env = {
            "MEMTRACE_RAIL_BIN": bin_path if bin_path is not None else FAKE_BIN,
            "MEMTRACE_RAIL_FAKE_CAPTURE": self.capture,
            "MEMTRACE_RAIL_FAKE_EXIT": exit_code,
            "MEMTRACE_RAIL_FAKE_SLEEP": sleep,
        }
        if reply is not None:
            self.env["MEMTRACE_RAIL_FAKE_REPLY"] = reply
        if extra_env:
            self.env.update(extra_env)

    def __enter__(self) -> FakeRouter:  # noqa: PYI034
        for key, value in self.env.items():
            os.environ[key] = value
        return self

    def __exit__(self, *exc) -> None:
        for key in self.env:
            os.environ.pop(key, None)

    def calls(self) -> list[dict]:
        if not os.path.exists(self.capture):
            return []
        return [json.loads(line) for line in Path(self.capture).read_text().splitlines() if line.strip()]


def install_fake_core(monkeypatch, *, env_type: str = "local", overrides: dict | None = None,
                      session_cwd: str | None = None, config_cwd: str | None = None) -> None:
    """Install a fake importable Hermes core (``tools.terminal_tool``) that
    reports the given terminal backend, mirroring the real core's resolution:
    a bound override (``device``, ``ssh`` with a host) wins over the config.
    ``config_cwd`` is the terminal config cwd (``TERMINAL_CWD``/backend default)
    Hermes file tools resolve a relative search path against; it defaults to the
    process cwd, mirroring the real core's local-backend default.
    """
    import sys
    import types

    fake = types.ModuleType("tools.terminal_tool")
    fake.tool_session_cwd = lambda task_id: session_cwd
    fake._get_env_config = lambda: {
        "env_type": env_type,
        "cwd": config_cwd if config_cwd is not None else os.getcwd(),
    }
    fake.resolve_task_overrides = lambda task_id: dict(overrides or {})

    def task_env_type(config, task_overrides):
        bound = task_overrides.get("env_type")
        if bound in ("device",) or (bound == "ssh" and task_overrides.get("ssh_host")):
            return bound
        return config["env_type"]

    fake.task_env_type = task_env_type
    # Register the fake submodule; when the real ``tools`` package is importable
    # (real-loader tests) shadow the attribute on it so ``tools.registry`` et al.
    # still resolve, otherwise install a minimal fake package so the parent
    # import succeeds in bare test environments.
    monkeypatch.setitem(sys.modules, "tools.terminal_tool", fake)
    tools_mod = sys.modules.get("tools")
    if tools_mod is None:
        try:
            import tools  # noqa: F401
            tools_mod = sys.modules.get("tools")
        except ImportError:
            tools_mod = None
    if tools_mod is not None and hasattr(tools_mod, "__path__"):
        monkeypatch.setattr(tools_mod, "terminal_tool", fake, raising=False)
    else:
        pkg = types.ModuleType("tools")
        pkg.__path__ = []
        pkg.terminal_tool = fake
        monkeypatch.setitem(sys.modules, "tools", pkg)


def block_core_import(monkeypatch) -> None:
    """Make ``tools`` unimportable so the backend locality resolver fails to ""."""
    import sys

    monkeypatch.setitem(sys.modules, "tools", None)


@pytest.fixture
def local_backend(monkeypatch):
    """A demonstrably local terminal backend for dispatch-level tests."""
    install_fake_core(monkeypatch, env_type="local")


@pytest.fixture
def fake_router(tmp_path):
    def _make(**kwargs) -> FakeRouter:
        return FakeRouter(tmp_path, **kwargs)

    return _make
