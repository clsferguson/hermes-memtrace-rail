"""Shell-hook end-to-end tests: run hooks/memtrace-rail.py as a subprocess
(matrix rows 1, 4, 9, 10, 12) with the fake router."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from tests.conftest import FAKE_BIN, allow_reply, deny_reply

HOOK = str(Path(__file__).resolve().parent.parent / "hooks" / "memtrace-rail.py")


def _payload(command: str, cwd: str = "/repo", event: str = "pre_tool_call",
             tool: str = "terminal") -> str:
    return json.dumps({
        "hook_event_name": event,
        "tool_name": tool,
        "tool_input": {"command": command},
        "session_id": "s1",
        "cwd": cwd,
        "profile": "developer",
        "extra": {"kanban_task_id": "t_x"},
    })


def _run(payload: str, env_extra: dict | None = None, capture_path: str = "/tmp/x.jsonl",
         timeout: float = 30):
    env = {**os.environ, "MEMTRACE_RAIL_BIN": FAKE_BIN,
           "MEMTRACE_RAIL_FAKE_CAPTURE": capture_path}
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, HOOK], check=False, input=payload, capture_output=True,
                          text=True, timeout=timeout, env=env)


def test_deny_produces_block_directive_on_stdout(tmp_path):
    result = _run(_payload("rg npm_get_proxy_host"),
                  {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("tools.py:106-112")},
                  capture_path=str(tmp_path / "capture.jsonl"))
    assert result.returncode == 0
    directive = json.loads(result.stdout)
    assert directive["action"] == "block"
    assert directive["message"].startswith("Memtrace Rail:")
    assert "tools.py:106-112" in directive["message"]


def test_allow_produces_empty_stdout_exit_zero(tmp_path):
    result = _run(_payload("rg zzz"), {"MEMTRACE_RAIL_FAKE_REPLY": allow_reply()},
                  capture_path=str(tmp_path / "capture.jsonl"))
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_malformed_stdin_fails_open(tmp_path):
    result = _run("this is not json{{{", capture_path=str(tmp_path / "capture.jsonl"))
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_missing_router_fails_open(tmp_path):
    result = _run(_payload("rg foo"), {"MEMTRACE_RAIL_BIN": "/nonexistent/memtrace"},
                  capture_path=str(tmp_path / "capture.jsonl"))
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_other_events_and_tools_get_no_directive(tmp_path):
    result = _run(_payload("rg foo", event="post_tool_call"),
                  capture_path=str(tmp_path / "capture.jsonl"))
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    result = _run(_payload("rg foo", tool="read_file"),
                  capture_path=str(tmp_path / "capture.jsonl"))
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_payload_cwd_and_command_pass_through_verbatim(tmp_path):
    # Quotes survive verbatim (no compound tokens, so the pre-gate forwards).
    nasty = "rg 'a\"b' \"c'd\""
    capture = str(tmp_path / "capture.jsonl")
    result = _run(_payload(nasty, cwd="/repo/.worktrees/t_9"),
                  {"MEMTRACE_RAIL_FAKE_REPLY": allow_reply()}, capture_path=capture)
    assert result.returncode == 0
    call = json.loads(Path(capture).read_text().splitlines()[-1])
    sent = json.loads(call["stdin"])
    assert sent["cwd"] == "/repo/.worktrees/t_9"
    assert sent["tool_input"]["command"] == nasty


def test_multiline_command_makes_no_backend_contact(tmp_path):
    # Newlines make the command compound: the pre-gate skips it before any
    # router call (the router would only see one line's verdict for the rest).
    capture = str(tmp_path / "capture.jsonl")
    result = _run(_payload("rg foo\nrm -rf build"),
                  {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("x")}, capture_path=capture)
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""


def test_absolute_workdir_in_tool_input_overrides_payload_cwd(tmp_path):
    capture = str(tmp_path / "capture.jsonl")
    payload = json.dumps({
        "hook_event_name": "pre_tool_call",
        "tool_name": "terminal",
        "tool_input": {"command": "rg foo", "workdir": "/explicit/wt"},
        "session_id": "s1",
        "cwd": "/process/cwd",
    })
    result = _run(payload, {"MEMTRACE_RAIL_FAKE_REPLY": allow_reply()}, capture_path=capture)
    assert result.returncode == 0
    sent = json.loads(json.loads(Path(capture).read_text().splitlines()[-1])["stdin"])
    assert sent["cwd"] == "/explicit/wt"


def test_relative_workdir_without_session_base_fails_open(tmp_path):
    # A hook subprocess cannot reach the session cwd record; an unanchored
    # relative workdir is ambiguous -> no forwarding, no backend contact.
    capture = str(tmp_path / "capture.jsonl")
    payload = json.dumps({
        "hook_event_name": "pre_tool_call",
        "tool_name": "terminal",
        "tool_input": {"command": "rg foo", "workdir": "sub/dir"},
        "session_id": "s1",
        "cwd": "/process/cwd",
    })
    result = _run(payload, {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("x")}, capture_path=capture)
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""
