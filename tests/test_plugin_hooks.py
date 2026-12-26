"""Plugin hook runtime tests: registration, block/allow/no-directive, fail-open
(matrix rows 1, 2, 6, 8, 12 and the no-policy-bypass contract)."""

from __future__ import annotations

import json

from memtrace_rail import register
from memtrace_rail.plugin_hooks import make_pre_tool_call_handler, resolve_cwd
from tests.conftest import allow_reply, deny_reply


class MockContext:
    """Minimal stand-in for the Hermes PluginContext hook surface."""

    def __init__(self):
        self.hooks: dict[str, list] = {}

    def register_hook(self, hook_name, callback, **kwargs):
        self.hooks.setdefault(hook_name, []).append(callback)
        return object()


def test_register_wires_exactly_one_pre_tool_call_hook():
    ctx = MockContext()
    register(ctx)
    assert list(ctx.hooks) == ["pre_tool_call"]
    assert len(ctx.hooks["pre_tool_call"]) == 1


def test_deny_returns_block_directive_with_rail_prefix(fake_router):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("Memtrace (find_symbol) result:\ntools.py:106-112")):
        directive = handler(tool_name="terminal", args={"command": "rg npm_get_proxy_host"},
                            task_id="", session_id="s1", telemetry_schema_version="1")
    assert directive is not None
    assert directive["action"] == "block"
    assert directive["message"].startswith("Memtrace Rail:")
    assert "tools.py:106-112" in directive["message"]


def test_allow_and_no_hit_return_none(fake_router):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=allow_reply()):
        assert handler(tool_name="terminal", args={"command": "rg zzz_nomatch"},
                       task_id="", session_id="s1") is None


def test_non_terminal_tool_makes_no_router_call(fake_router):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(tool_name="read_file", args={"path": "x.py"}, task_id="") is None
        assert handler(tool_name="terminal", args={"command": "git status"}, task_id="") is None
    assert router.calls() == []  # zero backend contact for skipped commands


def test_outage_fails_open_with_none(fake_router):
    handler = make_pre_tool_call_handler()
    with fake_router(bin_path="/nonexistent/memtrace"):
        assert handler(tool_name="terminal", args={"command": "rg foo"}, task_id="") is None


def test_workdir_arg_is_the_trusted_cwd(fake_router):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        handler(tool_name="terminal",
                args={"command": "rg foo", "workdir": "/repo/.worktrees/t_abc"}, task_id="")
    payload = json.loads(router.calls()[0]["stdin"])
    assert payload["cwd"] == "/repo/.worktrees/t_abc"


def test_resolve_cwd_falls_back_to_process_cwd(monkeypatch):
    # No hermes core importable in tests -> guarded import fails -> os.getcwd().
    monkeypatch.setattr("os.getcwd", lambda: "/fallback/cwd")
    assert resolve_cwd({}, "") == "/fallback/cwd"
    assert resolve_cwd({"workdir": "  /explicit  "}, "") == "/explicit"


def test_missing_cwd_skips(fake_router, monkeypatch):
    handler = make_pre_tool_call_handler()
    monkeypatch.setattr("os.getcwd", lambda: (_ for _ in ()).throw(OSError("no cwd")))
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(tool_name="terminal", args={"command": "rg foo"}, task_id="") is None
    assert router.calls() == []


def test_handler_never_emits_approve(fake_router):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")):
        directive = handler(tool_name="terminal", args={"command": "rg foo"}, task_id="")
    assert directive is None or directive.get("action") == "block"
