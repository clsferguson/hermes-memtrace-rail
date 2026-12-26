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


@pytest.fixture
def fake_router(tmp_path):
    def _make(**kwargs) -> FakeRouter:
        return FakeRouter(tmp_path, **kwargs)

    return _make
