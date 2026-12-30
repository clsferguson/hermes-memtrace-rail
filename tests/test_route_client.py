"""Router-client tests: argv invocation, injection safety, fail-open paths,
env passthrough, timeout, bounded state (matrix rows 3, 4, 9, 10, 11)."""

from __future__ import annotations

import json
import os

from memtrace_rail import route_client
from tests.conftest import allow_reply, context_only_reply, deny_reply


def test_argv_is_documented_invocation_and_payload_travels_on_stdin(fake_router):
    with fake_router(reply=deny_reply("hit at tools.py:1-5")) as router:
        payload = {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": "/repo",
                   "tool_name": "Bash", "tool_input": {"command": "rg foo"}}
        outcome = route_client.call_route(payload, timeout_s=10)
    assert not outcome.fail_open
    assert outcome.decision["permissionDecision"] == "deny"
    call = router.calls()[0]
    assert call["argv"] == ["route", "--hook", "--host", "generic", "--json", "-"]
    assert json.loads(call["stdin"]) == payload  # verbatim JSON, nothing interpolated


def test_injection_safety_command_never_reaches_a_shell(fake_router):
    nasty = "rg $(whoami) `id` 'quote\"back' \"double\"\nnewLine && rm -rf /"
    with fake_router(reply=allow_reply()) as router:
        route_client.call_route({"hook_event_name": "PreToolUse", "cwd": "/repo",
                                "tool_name": "Bash", "tool_input": {"command": nasty}},
                                timeout_s=10)
    call = router.calls()[0]
    # The command arrives as a JSON string value; argv carries no payload text.
    assert json.loads(call["stdin"])["tool_input"]["command"] == nasty
    assert all(part not in arg for arg in call["argv"] for part in ("rg", "$(", "&&", nasty))


def test_repo_id_only_when_explicitly_pinned(fake_router):
    with fake_router(reply=allow_reply()) as router:
        route_client.call_route({"cwd": "/repo"}, timeout_s=10)
    assert "--repo-id" not in router.calls()[0]["argv"]


def test_timeout_fails_open(fake_router):
    with fake_router(reply=allow_reply(), sleep="0.5"):
        outcome = route_client.call_route({"cwd": "/repo"}, timeout_s=0.05)
    assert outcome.fail_open
    assert outcome.decision is None
    assert "timed out" in (outcome.error or "")


def test_nonzero_exit_fails_open(fake_router):
    with fake_router(reply=allow_reply(), exit_code="3"):
        outcome = route_client.call_route({"cwd": "/repo"}, timeout_s=10)
    assert outcome.fail_open
    assert "exited 3" in (outcome.error or "")


def test_malformed_stdout_fails_open(fake_router):
    with fake_router(reply="not-json{{{"):
        outcome = route_client.call_route({"cwd": "/repo"}, timeout_s=10)
    assert outcome.fail_open
    assert "not JSON" in (outcome.error or "")


def test_missing_binary_fails_open(fake_router):
    with fake_router(bin_path="/nonexistent/memtrace"):
        outcome = route_client.call_route({"cwd": "/repo"}, timeout_s=10)
    assert outcome.fail_open
    assert "not found" in (outcome.error or "")


def test_daemon_down_context_shape_is_not_a_verdict(fake_router):
    with fake_router(reply=context_only_reply()):
        outcome = route_client.call_route({"cwd": "/repo"}, timeout_s=10)
    assert not outcome.fail_open  # transport succeeded
    assert outcome.decision.get("permissionDecision") is None  # no verdict -> allow


def test_env_passthrough_preserved_for_router_subprocess(fake_router):
    router = fake_router(reply=allow_reply(),
                         extra_env={"MEMTRACE_RAIL": "rail", "MEMTRACE_RAW_SEARCH": "allow"})
    with router:
        route_client.call_route({"cwd": "/repo"}, timeout_s=10)
    env = router.calls()[0]["env"]
    assert env.get("MEMTRACE_RAIL") == "rail"
    assert env.get("MEMTRACE_RAW_SEARCH") == "allow"


def test_bounded_state_no_caching_between_calls(fake_router):
    router = fake_router(reply=deny_reply("x"))
    with router:
        first = route_client.call_route({"cwd": "/repo"}, timeout_s=10)
        second = route_client.call_route({"cwd": "/repo"}, timeout_s=10)
    assert len(router.calls()) == 2  # every call hits the router; nothing memoized
    assert first.decision == second.decision


def test_strict_cwd_spawns_in_the_explicit_base_only(fake_router, tmp_path):
    # Vera t_2a0fbccd finding 2: a native-search call anchors the router spawn to
    # its proven base and nothing else. The legacy inheritance path (terminal
    # commands) is untouched, so a strict call whose base is unusable must abstain
    # with ZERO spawns rather than answer from the firing directory.
    base = tmp_path / "strict-ws"
    base.mkdir()
    (base / "m.txt").write_text("MARKER\n")
    with fake_router(reply=deny_reply("hit")) as router:
        outcome = route_client.call_route({"cwd": str(base)}, timeout_s=10, strict_cwd=True)
    assert not outcome.fail_open
    assert router.calls()[0]["cwd"] == str(base)


def test_strict_cwd_abstains_without_a_fallback_spawn(fake_router, tmp_path):
    gone = tmp_path / "gone-ws"
    gone.mkdir()
    gone.rmdir()
    with fake_router(reply=deny_reply("hit")) as router:
        outcome = route_client.call_route({"cwd": str(gone)}, timeout_s=10, strict_cwd=True)
    assert outcome.fail_open
    assert outcome.decision is None
    assert router.calls() == []  # no spawn in the inherited firing directory
    # The terminal path keeps its documented legacy inheritance.
    with fake_router(reply=deny_reply("hit")) as router:
        legacy = route_client.call_route({"cwd": str(gone)}, timeout_s=10)
    assert not legacy.fail_open
    assert len(router.calls()) == 1
    assert router.calls()[0]["cwd"] == os.getcwd()  # inherits the process cwd
