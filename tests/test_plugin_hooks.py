"""Plugin hook runtime tests: registration, block/allow/no-directive, fail-open
(matrix rows 1, 2, 6, 8, 12 and the no-policy-bypass contract)."""

from __future__ import annotations

import json

from memtrace_rail import register
from memtrace_rail.plugin_hooks import make_pre_tool_call_handler, resolve_cwd
from tests.conftest import allow_reply, deny_reply, install_fake_core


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


def test_deny_returns_block_directive_with_rail_prefix(fake_router, local_backend):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("Memtrace (find_symbol) result:\ntools.py:106-112")):
        directive = handler(tool_name="terminal", args={"command": "rg npm_get_proxy_host"},
                            task_id="", session_id="s1", telemetry_schema_version="1")
    assert directive is not None
    assert directive["action"] == "block"
    assert directive["message"].startswith("Memtrace Rail:")
    assert "tools.py:106-112" in directive["message"]


def test_allow_and_no_hit_return_none(fake_router, local_backend):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=allow_reply()):
        assert handler(tool_name="terminal", args={"command": "rg zzz_nomatch"},
                       task_id="", session_id="s1") is None


def test_non_terminal_tool_makes_no_router_call(fake_router, local_backend):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(tool_name="read_file", args={"path": "x.py"}, task_id="") is None
        assert handler(tool_name="terminal", args={"command": "git status"}, task_id="") is None
    assert router.calls() == []  # zero backend contact for skipped commands


def test_outage_fails_open_with_none(fake_router, local_backend):
    handler = make_pre_tool_call_handler()
    with fake_router(bin_path="/nonexistent/memtrace"):
        assert handler(tool_name="terminal", args={"command": "rg foo"}, task_id="") is None


def test_workdir_arg_is_the_trusted_cwd(fake_router, local_backend):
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


def test_missing_cwd_skips(fake_router, monkeypatch, local_backend):
    handler = make_pre_tool_call_handler()
    monkeypatch.setattr("os.getcwd", lambda: (_ for _ in ()).throw(OSError("no cwd")))
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(tool_name="terminal", args={"command": "rg foo"}, task_id="") is None
    assert router.calls() == []


def test_handler_never_emits_approve(fake_router, local_backend):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")):
        directive = handler(tool_name="terminal", args={"command": "rg foo"}, task_id="")
    assert directive is None or directive.get("action") == "block"


def test_relative_workdir_is_anchored_to_the_session_cwd(monkeypatch, fake_router):
    # Native terminal semantics: a relative workdir runs inside the session's
    # persistent shell, so it anchors against the recorded session cwd -- never
    # against the adapter process cwd (which may be an unrelated machine/dir).
    install_fake_core(monkeypatch, session_cwd="/session/cwd")
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        handler(tool_name="terminal",
                args={"command": "rg foo", "workdir": "sub/dir"}, task_id="t1")
    payload = json.loads(router.calls()[0]["stdin"])
    assert payload["cwd"] == "/session/cwd/sub/dir"


def test_relative_workdir_without_session_base_fails_open(monkeypatch, fake_router):
    # No session cwd record: the relative workdir has no trusted base -> skip
    # forwarding entirely (no backend contact), rather than guessing a repo.
    install_fake_core(monkeypatch, session_cwd=None)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(tool_name="terminal",
                       args={"command": "rg foo", "workdir": "sub"}, task_id="t1") is None
    assert router.calls() == []


def test_session_cwd_preferred_over_process_cwd(monkeypatch, fake_router):
    install_fake_core(monkeypatch, session_cwd="/recorded/cwd")
    monkeypatch.setattr("os.getcwd", lambda: "/process/cwd")
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        handler(tool_name="terminal", args={"command": "rg foo"}, task_id="t1")
    payload = json.loads(router.calls()[0]["stdin"])
    assert payload["cwd"] == "/recorded/cwd"


def test_slow_router_fails_open_inside_the_callback_window(fake_router, monkeypatch, local_backend):
    # A router slower than the client timeout must fail open (None) rather than
    # let the host abandon the callback at its fail-closed cap.
    monkeypatch.setenv("MEMTRACE_RAIL_HOOK_TIMEOUT_S", "0.05")
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("late"), sleep="0.4"):
        assert handler(tool_name="terminal", args={"command": "rg foo"}, task_id="") is None


def test_privacy_logs_carry_no_source_bodies(fake_router, caplog, local_backend):
    # The block directive carries the router result to the MODEL; debug logs must
    # not repeat source bodies or credentials on exceptional output paths.
    import logging

    handler = make_pre_tool_call_handler()
    with (fake_router(reply=deny_reply("SECRET_SOURCE_MARKER file.py:1-2")),
          caplog.at_level(logging.DEBUG, logger="memtrace_rail")):
        directive = handler(tool_name="terminal", args={"command": "rg foo"}, task_id="")
    assert directive is not None
    logged = caplog.text
    assert "SECRET_SOURCE_MARKER" not in logged
    assert "rg foo" not in logged


def test_modern_lookup_requires_exactly_three_bindable_arguments():
    from memtrace_rail.workspace import _eligibility_surface, _lookup_shape_supported

    def old(key, fallback):
        pass

    def modern(key, fallback, backends, *, optional=None):
        pass

    def extra_positional(key, fallback, backends, required):
        pass

    def extra_keyword(key, fallback, backends, *, required):
        pass

    assert not _eligibility_surface(None, None, old)
    for lookup in (modern, extra_positional, extra_keyword):
        assert _eligibility_surface(None, None, lookup)
    assert _lookup_shape_supported(modern)
    for lookup in (old, extra_positional, extra_keyword):
        assert not _lookup_shape_supported(lookup)
