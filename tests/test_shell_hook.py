"""Shell-hook end-to-end tests: run hooks/memtrace-rail.py as a subprocess
(matrix rows 1, 4, 9, 10, 12) with the fake router.

The hook subprocess resolves terminal backend locality through the installed
Hermes core (``tools.terminal_tool``); these tests install a fake core package
on PYTHONPATH so forwarding decisions are deterministic in every environment
(local by default, ``FAKE_TERMINAL_ENV`` selects a non-local backend).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import FAKE_BIN, allow_reply, deny_reply

HOOK = str(Path(__file__).resolve().parent.parent / "hooks" / "memtrace-rail.py")

_FAKE_CORE_MODULE = """\
import json
import os


def tool_session_cwd(task_id):
    return None


def _get_env_config():
    return {
        "env_type": os.environ.get("FAKE_TERMINAL_ENV", "local"),
        "cwd": os.environ.get("FAKE_CONFIG_CWD", os.getcwd()),
    }


def resolve_task_overrides(task_id):
    return json.loads(os.environ.get("FAKE_TASK_OVERRIDES", "{}"))


def task_env_type(config, overrides):
    bound = overrides.get("env_type")
    if bound in ("device",) or (bound == "ssh" and overrides.get("ssh_host")):
        return bound
    return config["env_type"]
"""


@pytest.fixture
def fake_core(tmp_path):
    """An importable fake Hermes core directory (tools/terminal_tool.py)."""
    pkg = tmp_path / "fake-core" / "tools"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "terminal_tool.py").write_text(_FAKE_CORE_MODULE)
    return str(pkg.parent)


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
         timeout: float = 30, core: str | None = None):
    env = {**os.environ, "MEMTRACE_RAIL_BIN": FAKE_BIN,
           "MEMTRACE_RAIL_FAKE_CAPTURE": capture_path}
    if env_extra:
        env.update(env_extra)
    if core is not None:
        # Deterministic locality: only the fake core is importable.
        env["PYTHONPATH"] = core
    return subprocess.run([sys.executable, HOOK], check=False, input=payload, capture_output=True,
                          text=True, timeout=timeout, env=env)


def test_deny_produces_block_directive_on_stdout(tmp_path, fake_core):
    result = _run(_payload("rg npm_get_proxy_host"),
                  {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("tools.py:106-112")},
                  capture_path=str(tmp_path / "capture.jsonl"), core=fake_core)
    assert result.returncode == 0
    directive = json.loads(result.stdout)
    assert directive["action"] == "block"
    assert directive["message"].startswith("Memtrace Rail:")
    assert "tools.py:106-112" in directive["message"]


def test_allow_produces_empty_stdout_exit_zero(tmp_path, fake_core):
    result = _run(_payload("rg zzz"), {"MEMTRACE_RAIL_FAKE_REPLY": allow_reply()},
                  capture_path=str(tmp_path / "capture.jsonl"), core=fake_core)
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_malformed_stdin_fails_open(tmp_path):
    result = _run("this is not json{{{", capture_path=str(tmp_path / "capture.jsonl"))
    assert result.returncode == 0
    assert result.stdout.strip() == ""


def test_missing_router_fails_open(tmp_path, fake_core):
    result = _run(_payload("rg foo"), {"MEMTRACE_RAIL_BIN": "/nonexistent/memtrace"},
                  capture_path=str(tmp_path / "capture.jsonl"), core=fake_core)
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


def test_payload_cwd_and_command_pass_through_verbatim(tmp_path, fake_core):
    # Quotes survive verbatim (no compound tokens, so the pre-gate forwards).
    nasty = "rg 'a\"b' \"c'd\""
    capture = str(tmp_path / "capture.jsonl")
    result = _run(_payload(nasty, cwd="/repo/.worktrees/t_9"),
                  {"MEMTRACE_RAIL_FAKE_REPLY": allow_reply()}, capture_path=capture,
                  core=fake_core)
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


def test_absolute_workdir_in_tool_input_overrides_payload_cwd(tmp_path, fake_core):
    capture = str(tmp_path / "capture.jsonl")
    payload = json.dumps({
        "hook_event_name": "pre_tool_call",
        "tool_name": "terminal",
        "tool_input": {"command": "rg foo", "workdir": "/explicit/wt"},
        "session_id": "s1",
        "cwd": "/process/cwd",
    })
    result = _run(payload, {"MEMTRACE_RAIL_FAKE_REPLY": allow_reply()}, capture_path=capture,
                  core=fake_core)
    assert result.returncode == 0
    sent = json.loads(json.loads(Path(capture).read_text().splitlines()[-1])["stdin"])
    assert sent["cwd"] == "/explicit/wt"


def test_relative_workdir_without_session_base_fails_open(tmp_path, fake_core):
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
    result = _run(payload, {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("x")},
                  capture_path=capture, core=fake_core)
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""


def test_remote_backend_payload_gets_no_directive_no_contact(tmp_path, fake_core):
    # A non-local (docker) backend: the router resolves its index from THIS
    # machine's cwd, so the payload passes through with zero backend contact.
    capture = str(tmp_path / "capture.jsonl")
    result = _run(_payload("rg foo"),
                  {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("x"),
                   "FAKE_TERMINAL_ENV": "docker"},
                  capture_path=capture, core=fake_core)
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""


def test_bound_device_task_gets_no_directive_no_contact(tmp_path, fake_core):
    # A device-bound task never falls back to the configured local backend.
    capture = str(tmp_path / "capture.jsonl")
    result = _run(_payload("rg foo"),
                  {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("x"),
                   "FAKE_TASK_OVERRIDES": json.dumps({"env_type": "device"})},
                  capture_path=capture, core=fake_core)
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""


def test_device_bound_task_abstains_when_the_binding_is_invisible(tmp_path, fake_core):
    # Vera t_5822103d finding 1: the hook child cannot see the parent's
    # in-memory task-override registry, so a device-bound task resolves as the
    # configured local backend and would be routed as local. The wire carries no
    # authoritative backend field, so a task-bound call must abstain (zero router
    # contact). FAKE_TASK_OVERRIDES is left unset to mirror that fresh-child
    # invisibility; the payload carries the bound task id.
    capture = str(tmp_path / "c.jsonl")
    payload = json.dumps({
        "hook_event_name": "pre_tool_call",
        "tool_name": "terminal",
        "tool_input": {"command": "rg foo"},
        "session_id": "s1",
        "cwd": "/repo",
        "extra": {"task_id": "t-device"},
    })
    result = _run(payload,
                  {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("x"),
                   "FAKE_TERMINAL_ENV": "local"},
                  capture_path=capture, core=fake_core)
    assert result.returncode == 0
    assert result.stdout.strip() == ""  # abstain: no block directive
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""


def test_device_bound_task_real_core_parent_child(tmp_path):
    # Vera finding 1 with the real core: a parent registers a device override for
    # the task; the hook child imports the core fresh and cannot see that
    # in-memory registry, so the bound task must abstain rather than route as the
    # configured local backend.
    import sys

    from tests.test_real_loader import _find_hermes_workspace

    hermes_ws = _find_hermes_workspace()
    if hermes_ws is None:
        pytest.skip("no importable Hermes core found")
    sys.path.insert(0, hermes_ws)
    try:
        from tools import terminal_tool
    except Exception:  # noqa: BLE001 -- core deps (e.g. pydantic) absent in a minimal env
        pytest.skip("Hermes core tools.terminal_tool not importable in this env")

    terminal_tool.register_task_env_overrides("t-device", {"env_type": "device"})
    assert terminal_tool.resolve_task_overrides("t-device")["env_type"] == "device"

    capture = str(tmp_path / "c.jsonl")
    payload = json.dumps({
        "hook_event_name": "pre_tool_call",
        "tool_name": "terminal",
        "tool_input": {"command": "rg foo"},
        "session_id": "s1",
        "cwd": "/repo",
        "extra": {"task_id": "t-device"},
    })
    env = {**os.environ, "MEMTRACE_RAIL_BIN": FAKE_BIN,
           "MEMTRACE_RAIL_FAKE_CAPTURE": capture,
           "MEMTRACE_RAIL_FAKE_REPLY": deny_reply("x"),
           "PYTHONPATH": hermes_ws}
    result = subprocess.run([sys.executable, HOOK], check=False, input=payload,
                            capture_output=True, text=True, timeout=30, env=env)
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""


def test_missing_core_passes_through_conservatively(tmp_path):
    # No importable Hermes core: locality is unknown -> conservative
    # pass-through with zero backend contact (documented compatibility risk).
    capture = str(tmp_path / "capture.jsonl")
    empty = tmp_path / "empty"
    empty.mkdir()
    result = _run(_payload("rg foo"),
                  {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("x")},
                  capture_path=capture, core=str(empty))
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""
