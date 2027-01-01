"""Native ``search_files`` coverage: narrow env-gated opt-in (Iris t_e2058015).

``search_files`` is a coverage gap in the same class as terminal discovery, but
the documented route contract is command/Bash-dialect only. The opt-in
synthesizes a single ``rg`` command from the tool args and forwards it under the
existing verified contract -- never ``tool_name: "Grep"``.

Acceptance cases under test: default-off passthrough, indexed hit -> block with
the raw search suppressed, raw-search-ok escape, non-content/file-name forms
skipped before backend contact, non-local backend skipped, router outage
fail-open, and ``read_file`` remaining unintercepted.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from memtrace_rail import backend
from memtrace_rail.plugin_hooks import make_pre_tool_call_handler
from memtrace_rail.pregate import forwarded_command, native_search_command
from tests.conftest import FAKE_BIN, allow_reply, deny_reply, install_fake_core
from tests.test_shell_hook import _FAKE_CORE_MODULE, HOOK, _run


@pytest.fixture
def fake_core(tmp_path):
    """An importable fake Hermes core directory (tools/terminal_tool.py)."""
    pkg = tmp_path / "fake-core" / "tools"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "terminal_tool.py").write_text(_FAKE_CORE_MODULE)
    return str(pkg.parent)


@pytest.fixture
def opt_in(monkeypatch):
    """The narrow native-search opt-in (default is off)."""
    monkeypatch.setenv("MEMTRACE_RAIL_NATIVE_SEARCH", "true")


def _search(args: dict) -> dict:
    return {"tool_name": "search_files", "args": args, "task_id": "", "session_id": "s1"}


# --- pure synthesis (no backend contact) ------------------------------------


def test_synthesis_is_off_by_default():
    assert forwarded_command("search_files", {"pattern": "foo"}) is None


def test_opt_in_synthesizes_a_single_rg_command():
    assert native_search_command({"pattern": "npm_get_proxy_host"}) == "rg -e npm_get_proxy_host"


def test_opt_in_quotes_pattern_glob_and_path():
    command = native_search_command({"pattern": "a|b", "file_glob": "*.py", "path": "src dir"})
    assert command == "rg -e 'a|b' --glob '*.py' -- 'src dir'"


@pytest.mark.parametrize(
    "args",
    [
        {"pattern": "foo", "target": "files"},  # file-name search, not content
        {"pattern": "foo", "output_mode": "count"},  # result shape differs
        {"pattern": "foo", "output_mode": "files_only"},
        {"pattern": ""},
        {"pattern": "   "},
        {"pattern": 7},
        {},
        None,
        "not-a-dict",
    ],
)
def test_unrepresentable_forms_are_skipped(args):
    assert native_search_command(args) is None


def test_bounding_args_do_not_change_the_searched_query():
    assert native_search_command(
        {"pattern": "foo", "limit": 5, "offset": 2, "context": 1, "order": "discovery"}
    ) == "rg -e foo"


def test_forwarded_command_keeps_terminal_semantics():
    assert forwarded_command("terminal", {"command": "rg foo"}) == "rg foo"
    assert forwarded_command("terminal", {"command": "git status"}) is None
    assert forwarded_command("read_file", {"path": "x.py"}) is None


# --- native semantic parity: explicit argument roles (Vera t_9790620d 1) -------


def _native_rg(argv: list[str], cwd: Path) -> subprocess.CompletedProcess:
    """The stock native search's role mapping: ``rg -e <pattern> -- <operand>``
    (hermes-agent d8778557 ``tools/builtin/files/search.py``)."""
    return subprocess.run(["rg", *argv], cwd=str(cwd), capture_output=True, text=True, check=False)


def _shell_run(command: str, cwd: Path) -> subprocess.CompletedProcess:
    """Execute a synthesized command the way the router's shell does."""
    return subprocess.run(command, shell=True, cwd=str(cwd), capture_output=True, text=True,
                          check=False)


def test_option_shaped_pattern_literal_is_an_expression_not_a_flag(tmp_path):
    # Integration parity with the real ``rg``: skipped only when the tool is
    # absent (the existing convention); the CI dev workflow installs ripgrep
    # (180a546), so this lane always exercises it.
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    # An ordinary content query using the literal ``--count`` must match that
    # expression: the pre-fix mapping synthesized ``rg --count .``, whose argv
    # collected line counts instead (Vera: on both real pins the stock native
    # search carries the pattern in an explicit ``-e`` role past an operand
    # boundary). The synthesized roles compare to native results end to end.
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "usage.txt").write_text("usage: --count counts lines\nnothing here\n")
    native = _native_rg(["-e", "--count", "--", "."], repo)
    assert native.returncode == 0
    assert "usage: --count counts lines" in native.stdout
    command = native_search_command({"pattern": "--count", "path": "."})
    assert command == "rg -e --count -- ."
    rail = _shell_run(command, repo)
    assert rail.stdout == native.stdout
    old = _shell_run("rg --count .", repo)  # the pre-fix shape
    assert old.stdout != rail.stdout  # counts, not matches


def test_option_shaped_path_operand_survives_the_boundary(tmp_path):
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    # A path operand that looks like an option is only faithful past the ``--``
    # boundary; the stock native search places it there too.
    repo = tmp_path / "repo"
    odd = repo / "-odd"
    odd.mkdir(parents=True)
    (odd / "m.txt").write_text("MARKER_ODD\n")
    native = _native_rg(["-e", "MARKER", "--", "-odd"], repo)
    assert native.returncode == 0
    assert "MARKER_ODD" in native.stdout
    command = native_search_command({"pattern": "MARKER", "path": "-odd"})
    assert command == "rg -e MARKER -- -odd"
    rail = _shell_run(command, repo)
    assert rail.stdout == native.stdout
    old = _shell_run("rg -e MARKER -odd", repo)  # no boundary: parsed as flags
    assert old.returncode != 0 or old.stdout != rail.stdout


def test_pattern_glob_and_path_roles_compare_to_native(tmp_path):
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").write_text("needle_py\n")
    (repo / "b.txt").write_text("needle_txt\n")
    native = _native_rg(["-e", "needle", "--glob", "*.py", "--", "."], repo)
    assert "needle_py" in native.stdout
    assert "needle_txt" not in native.stdout
    command = native_search_command({"pattern": "needle", "file_glob": "*.py", "path": "."})
    assert command == "rg -e needle --glob '*.py' -- ."
    rail = _shell_run(command, repo)
    assert rail.stdout == native.stdout


# --- dispatch level (plugin path A) -----------------------------------------


def test_search_files_makes_no_router_call_when_opted_out(fake_router, local_backend):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(**_search({"pattern": "foo"})) is None
    assert router.calls() == []


def test_indexed_hit_blocks_and_suppresses_the_raw_search(fake_router, local_backend, opt_in):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("Memtrace (find_symbol) result:\ntools.py:106-112")):
        directive = handler(**_search({"pattern": "npm_get_proxy_host"}))
    assert directive is not None
    assert directive["action"] == "block"
    assert directive["message"].startswith("Memtrace Rail:")
    assert "tools.py:106-112" in directive["message"]


def test_forwarded_payload_uses_the_bash_contract(fake_router, local_backend, opt_in):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        handler(tool_name="search_files", args={"pattern": "foo", "file_glob": "*.py",
                                                "path": "src"}, task_id="")
        handler(tool_name="terminal", args={"command": "rg foo", "workdir": "/repo/wt"},
                task_id="", session_id="s1")
    payloads = [json.loads(call["stdin"]) for call in router.calls()]
    assert payloads[0]["tool_name"] == "Bash"
    assert payloads[0]["tool_input"] == {"command": "rg -e foo --glob '*.py' -- src"}
    assert payloads[1]["tool_input"] == {"command": "rg foo"}


def test_option_shaped_pattern_payload_carries_explicit_roles(fake_router, local_backend,
                                                               opt_in):
    # Vera t_9790620d finding 1 payload semantics: the forwarded command keeps
    # the explicit roles end to end, and a usable deny still blocks.
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        directive = handler(tool_name="search_files",
                            args={"pattern": "--count", "path": "."}, task_id="", session_id="s1")
    assert directive is not None
    payload = json.loads(router.calls()[0]["stdin"])
    assert payload["tool_input"]["command"] == "rg -e --count -- ."


def test_raw_search_ok_escape_is_inherited_by_the_router(monkeypatch, fake_router,
                                                         local_backend, opt_in):
    escape = "al" + "low"  # compared against itself: masking-proof
    monkeypatch.setenv("MEMTRACE_RAW_SEARCH", escape)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=allow_reply()) as router:
        assert handler(**_search({"pattern": "foo"})) is None
    assert router.calls()[0]["env"]["MEMTRACE_RAW_SEARCH"] == escape


def test_outage_fails_open_with_none(fake_router, local_backend, opt_in):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x"), bin_path="/nonexistent/memtrace"):
        assert handler(**_search({"pattern": "foo"})) is None


def test_non_local_backend_is_skipped_before_router_contact(monkeypatch, fake_router, opt_in):
    install_fake_core(monkeypatch, env_type="docker")
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(**_search({"pattern": "foo"})) is None
    assert router.calls() == []


def test_file_name_search_is_skipped_before_router_contact(fake_router, local_backend, opt_in):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(**_search({"pattern": "*.py", "target": "files"})) is None
    assert router.calls() == []


def test_read_file_stays_unintercepted_when_opted_in(fake_router, local_backend, opt_in):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(tool_name="read_file", args={"path": "x.py", "offset": 1, "limit": 50},
                       task_id="") is None
    assert router.calls() == []


def test_never_emits_approve_for_search_files(fake_router, local_backend, opt_in):
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")):
        directive = handler(**_search({"pattern": "foo"}))
    assert directive is None or directive.get("action") == "block"


def test_privacy_logs_carry_no_search_pattern(fake_router, local_backend, opt_in, caplog):
    import logging

    handler = make_pre_tool_call_handler()
    with (fake_router(reply=deny_reply("SECRET_SOURCE_MARKER tools.py:1-2")),
          caplog.at_level(logging.DEBUG, logger="memtrace_rail")):
        handler(**_search({"pattern": "SECRET_PATTERN_MARKER"}))
    logged = caplog.text
    assert "SECRET_SOURCE_MARKER" not in logged
    assert "SECRET_PATTERN_MARKER" not in logged


# --- shell-hook path B parity -----------------------------------------------


def _payload(args: dict, tool: str = "search_files") -> str:
    return json.dumps({
        "hook_event_name": "pre_tool_call",
        "tool_name": tool,
        "tool_input": args,
        "session_id": "s1",
        "cwd": "/repo",
        "extra": {"kanban_task_id": "t_x"},
    })


def test_path_b_native_search_abstains_without_an_authoritative_workspace(
    tmp_path, fake_core
):
    # Vera t_2a0fbccd finding 3, opt-in parity: the hook child is a fresh process
    # with no per-call workspace on the wire, so an opted-in native search
    # abstains (no directive, no router contact) instead of anchoring a deny to
    # the configured workspace. Terminal forwarding in the same child is pinned
    # by ``test_deny_produces_block_directive_on_stdout``.
    result = _run(_payload({"pattern": "foo"}),
                  {"MEMTRACE_RAIL_NATIVE_SEARCH": "true",
                   "MEMTRACE_RAIL_FAKE_REPLY": deny_reply("tools.py:1-2")},
                  capture_path=str(tmp_path / "c.jsonl"), core=fake_core)
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(tmp_path / "c.jsonl").exists()


def test_path_b_skips_search_files_by_default(tmp_path, fake_core):
    result = _run(_payload({"pattern": "foo"}),
                  {"MEMTRACE_RAIL_FAKE_REPLY": deny_reply("x")},
                  capture_path=str(tmp_path / "c.jsonl"), core=fake_core)
    assert result.stdout.strip() == ""


# --- workspace-correct routing (Vera t_5822103d finding 2) -------------------


def test_native_search_anchors_to_the_config_workspace_not_the_process_cwd(
    monkeypatch, fake_router, opt_in, tmp_path
):
    # Hermes file tools resolve a search path against the task/session/config cwd,
    # never the adapter process cwd. With two competing directories and no
    # session record, Rail must anchor to the workspace (config cwd) rather than
    # substitute a process-cwd result and suppress the native hit.
    config_ws = tmp_path / "cfg-ws"
    config_ws.mkdir()
    install_fake_core(monkeypatch, env_type="local", session_cwd=None,
                      config_cwd=str(config_ws))
    monkeypatch.setattr("os.getcwd", lambda: "/process/cwd")
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit at tools.py:1-2")) as router:
        directive = handler(tool_name="search_files",
                            args={"pattern": "marker", "path": "."},
                            task_id="t1", session_id="s1")
    assert directive is not None  # blocked, not passed through
    payload = json.loads(router.calls()[0]["stdin"])
    assert payload["cwd"] == str(config_ws)
    assert router.calls()[0]["cwd"] == str(config_ws)  # the router spawns there


def test_native_search_prefers_the_session_cwd_over_the_config_cwd(
    monkeypatch, fake_router, opt_in, tmp_path
):
    # A recorded session cwd (which carries a task cwd override) wins, matching
    # Hermes override -> session -> config resolution.
    session_ws = tmp_path / "sess-ws"
    session_ws.mkdir()
    install_fake_core(monkeypatch, env_type="local", session_cwd=str(session_ws),
                      config_cwd=str(tmp_path))
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        handler(tool_name="search_files", args={"pattern": "marker"},
                task_id="t1", session_id="s1")
    payload = json.loads(router.calls()[0]["stdin"])
    assert payload["cwd"] == str(session_ws)


def test_path_b_native_search_abstains_rather_than_trust_the_config_workspace(
    tmp_path, fake_core
):
    # Vera t_2a0fbccd finding 3: the configured workspace is the child's only
    # reachable base, and it is NOT provably the effective one (the parent's
    # live env cwd and session record are invisible here). The child therefore
    # abstains -- zero router contact -- instead of sending/spawning in the
    # configured workspace and emitting a synthetic deny for it.
    config_ws = tmp_path / "cfg-ws"
    config_ws.mkdir()
    capture = str(tmp_path / "c.jsonl")
    payload = json.dumps({
        "hook_event_name": "pre_tool_call",
        "tool_name": "search_files",
        "tool_input": {"pattern": "marker", "path": "."},
        "session_id": "s1",
        "cwd": "/process/cwd",
        "extra": {"kanban_task_id": "t_x"},
    })
    result = _run(payload,
                  {"MEMTRACE_RAIL_NATIVE_SEARCH": "true",
                   "MEMTRACE_RAIL_FAKE_REPLY": deny_reply("tools.py:1-2"),
                   "FAKE_CONFIG_CWD": str(config_ws)},
                  capture_path=capture, core=fake_core)
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""


# --- workspace identity + inherited override (Vera t_2a9ea7e1 comment 472) ----


def _real_core():
    """The installed Hermes core's ``tools.terminal_tool``, or None (test skips)."""
    import sys

    from tests.test_real_loader import _find_hermes_workspace

    hermes_ws = _find_hermes_workspace()
    if hermes_ws is None:
        return None
    sys.path.insert(0, hermes_ws)
    try:
        from tools import terminal_tool
    except Exception:  # noqa: BLE001 -- core deps absent in a minimal env
        return None
    return terminal_tool


@pytest.fixture
def isolated_core(tmp_path, monkeypatch):
    """The real core, with its file-op env caches isolated per test.

    A CWD-only override collapses to the shared ``default`` key, so the cached
    env one test builds for its workspace is reused by the next test's task id
    (``tools/builtin/files/tool.py`` ``_file_ops_cache``): without this, the
    workspace cases below are order-dependent.
    """
    terminal_tool = _real_core()
    if terminal_tool is None:
        pytest.skip("Hermes core tools.terminal_tool not importable in this env")
    from tools.builtin.files import tool as files_tool

    for cache in (files_tool._file_ops_cache, terminal_tool._active_environments):
        cache.clear()
    yield terminal_tool
    for cache in (files_tool._file_ops_cache, terminal_tool._active_environments):
        cache.clear()


def _native_search(terminal_tool, task_id: str, pattern: str) -> str:
    """Run the REAL native ``search_files`` content search; return its text."""
    from tools.builtin.files.tool import _handle_search_files

    result = _handle_search_files({"pattern": pattern, "path": "."}, task_id=task_id)
    return result if isinstance(result, str) else json.dumps(result)


def _core_workspace_env(monkeypatch, tmp_path, config_cwd: str) -> None:
    """Isolated HERMES_HOME + local backend + the given config workspace."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("TERMINAL_ENV", "local")
    monkeypatch.setenv("TERMINAL_CWD", config_cwd)


def test_native_search_keeps_the_config_workspace_identity(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera case 1: a config workspace whose name ends in a space is a DIFFERENT
    # directory from its trimmed sibling. The native search resolves in the
    # untrimmed workspace, so the deny must be anchored -- and the router spawned
    # -- there, never in the trimmed sibling (which holds another marker).
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    plain = tmp_path / "workspace"
    spaced = tmp_path / "workspace "
    plain.mkdir()
    spaced.mkdir()
    (plain / "m.txt").write_text("MARKER_PLAIN\n")
    (spaced / "m.txt").write_text("MARKER_SPACED\n")
    _core_workspace_env(monkeypatch, tmp_path, str(spaced))
    native = _native_search(terminal_tool, "t-space", "MARKER")
    assert "MARKER_SPACED" in native  # the workspace the call really searches
    assert "MARKER_PLAIN" not in native
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        directive = handler(tool_name="search_files",
                            args={"pattern": "MARKER", "path": "."},
                            task_id="t-space", session_id="s1")
    assert directive is not None  # the correct workspace is still intercepted
    payload = json.loads(router.calls()[0]["stdin"])
    # RED before the fix: the trimmed sibling is sent and spawned in.
    assert payload["cwd"] == str(spaced)
    assert router.calls()[0]["cwd"] == str(spaced)


def test_native_search_honors_an_inherited_cwd_override(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera case 2: a CWD-only override registered under the collapsed ``default``
    # key is effective for ANY local task id (the core falls back to it) while the
    # session record for that task id stays empty. The native search resolves in
    # the override workspace, so the deny must be anchored there.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    config_ws = tmp_path / "config-ws"
    override_ws = tmp_path / "override-ws"
    config_ws.mkdir()
    override_ws.mkdir()
    (config_ws / "m.txt").write_text("MARKER_CONFIG\n")
    (override_ws / "m.txt").write_text("MARKER_OVERRIDE\n")
    _core_workspace_env(monkeypatch, tmp_path, str(config_ws))
    terminal_tool.register_task_env_overrides("default", {"cwd": str(override_ws)})
    try:
        # The inherited override is reachable for this task id; its own session
        # record is not -- the exact asymmetry the old resolution missed.
        assert terminal_tool.resolve_task_overrides("t-inherit") == {"cwd": str(override_ws)}
        assert terminal_tool.tool_session_cwd("t-inherit") is None
        native = _native_search(terminal_tool, "t-inherit", "MARKER")
        assert "MARKER_OVERRIDE" in native
        assert "MARKER_CONFIG" not in native
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id="t-inherit", session_id="s1")
        assert directive is not None
        payload = json.loads(router.calls()[0]["stdin"])
        # RED before the fix: the config workspace is sent, not the override.
        assert payload["cwd"] == str(override_ws)
        assert router.calls()[0]["cwd"] == str(override_ws)
    finally:
        terminal_tool.clear_task_env_overrides("default")


def test_path_b_native_search_keeps_the_workspace_identity(tmp_path, fake_core):
    # Vera case 1, path B: the untrimmed config workspace is a DIFFERENT directory
    # from its trimmed sibling (which holds another marker), so a trimmed base is
    # indistinguishable from anchoring to the firing process. The child can prove
    # neither base is the effective one (Vera t_2a0fbccd finding 3), so it abstains
    # with zero contact: no deny is ever anchored to the wrong sibling. Path A
    # carries the identity invariant in ``test_native_search_keeps_the_config_
    # workspace_identity`` (payload AND router spawn in the untrimmed workspace).
    plain = tmp_path / "workspace"
    spaced = tmp_path / "workspace "
    plain.mkdir()
    spaced.mkdir()
    (plain / "m.txt").write_text("MARKER_PLAIN\n")
    (spaced / "m.txt").write_text("MARKER_SPACED\n")
    capture = str(tmp_path / "c.jsonl")
    payload = json.dumps({
        "hook_event_name": "pre_tool_call",
        "tool_name": "search_files",
        "tool_input": {"pattern": "MARKER", "path": "."},
        "session_id": "s1",
        "cwd": str(plain),
        "extra": {"kanban_task_id": "t_x"},
    })
    result = _run(payload,
                  {"MEMTRACE_RAIL_NATIVE_SEARCH": "true",
                   "MEMTRACE_RAIL_FAKE_REPLY": deny_reply("tools.py:1-2"),
                   "FAKE_CONFIG_CWD": str(spaced)},
                  capture_path=capture, core=fake_core)
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    calls = [json.loads(line) for line in Path(capture).read_text().splitlines() if line.strip()] \
        if Path(capture).exists() else []
    assert calls == []  # no wrong-workspace deny: nothing is sent or spawned in


def test_native_search_abstains_when_the_workspace_is_unproven(monkeypatch, fake_router, opt_in):
    # Trimming is an EMPTINESS test only: a whitespace-only config cwd proves no
    # workspace, so the call passes through with zero router contact.
    install_fake_core(monkeypatch, env_type="local", session_cwd=None, config_cwd="   ")
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-blank", session_id="s1") is None
    assert router.calls() == []


# --- live effective base + unusable base (Vera t_7d60d312 findings 1 and 2) ---


def test_native_search_follows_a_live_terminal_cd(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera finding 1: after a REAL terminal ``cd``, the native search runs in the
    # NEW workspace while the registered CWD-only override still names the startup
    # one. The deny must anchor to the live effective base -- the env cwd the
    # search really uses -- not the stale override (the exact parent anchored to
    # the moved session record; the candidate regressed to the startup override).
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "m.txt").write_text("MARKER_A\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws_a))
    terminal_tool.register_task_env_overrides("default", {"cwd": str(ws_a)})
    try:
        seeded = _native_search(terminal_tool, "t-cd-live", "MARKER")
        assert "MARKER_A" in seeded  # the override seeds the first search
        # A normal terminal cd moves the session record AND the live env cwd;
        # the registered override remains.
        terminal_tool._handle_terminal({"command": f"cd '{ws_b}'"}, task_id="t-cd-live")
        assert terminal_tool.tool_session_cwd("t-cd-live") == str(ws_b)
        assert terminal_tool.resolve_task_overrides("t-cd-live").get("cwd") == str(ws_a)
        moved = _native_search(terminal_tool, "t-cd-live", "MARKER")
        assert "MARKER_B" in moved and "MARKER_A" not in moved
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id="t-cd-live", session_id="s1")
        assert directive is not None  # the correct workspace is still intercepted
        payload = json.loads(router.calls()[0]["stdin"])
        # RED before the fix: the startup override is sent and spawned in.
        assert payload["cwd"] == str(ws_b)
        assert router.calls()[0]["cwd"] == str(ws_b)
    finally:
        terminal_tool.clear_task_env_overrides("default")


def test_native_search_abstains_when_the_workspace_is_removed(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera finding 2, path A: the disposable workspace is removed after a
    # successful native search. The native tool reports its own error for the
    # unusable base; Rail must NOT emit a deny from an unrelated fallback spawn
    # -- zero router contact, the native error is preserved.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws = tmp_path / "gone-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_GONE\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        seeded = _native_search(terminal_tool, "t-removed", "MARKER")
        assert "MARKER_GONE" in seeded
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-removed", session_id="s1") is not None
        shutil.rmtree(ws)
        errored = _native_search(terminal_tool, "t-removed", "MARKER")
        assert "MARKER_GONE" not in errored and "error" in errored
        # RED before the fix: the removed base is still sent and a block emitted.
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-removed", session_id="s1") is None
        assert len(router.calls()) == 1  # only the pre-removal call contacted


def test_path_b_native_search_abstains_when_the_workspace_is_removed(tmp_path, fake_core):
    # Vera finding 2, path B: the hook child's only provable base is the config
    # workspace. Once it is removed the native search errors there; the child
    # must abstain (zero router contact) instead of emitting a deny from the
    # independent firing workspace.
    ws = tmp_path / "gone-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_GONE\n")
    capture = str(tmp_path / "c.jsonl")
    payload = json.dumps({
        "hook_event_name": "pre_tool_call",
        "tool_name": "search_files",
        "tool_input": {"pattern": "MARKER", "path": "."},
        "session_id": "s1",
        "cwd": str(tmp_path),
        "extra": {"kanban_task_id": "t_x"},
    })
    shutil.rmtree(ws)
    result = _run(payload,
                  {"MEMTRACE_RAIL_NATIVE_SEARCH": "true",
                   "MEMTRACE_RAIL_FAKE_REPLY": deny_reply("tools.py:1-2"),
                   "FAKE_CONFIG_CWD": str(ws)},
                  capture_path=capture, core=fake_core)
    # RED before the fix: the removed config cwd is sent and a block emitted.
    assert result.returncode == 0
    assert result.stdout.strip() == ""
    assert not Path(capture).exists() or Path(capture).read_text().strip() == ""


# --- workspace-contract failures (Vera t_2a0fbccd findings 1-3) --------------


def test_native_search_ignores_a_cached_env_the_core_refuses(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera finding 1: a same-key cache entry tagged for ANOTHER backend is
    # refused by the core's plan-eligibility check
    # (``_get_file_ops`` -> ``_cached_env_on_backend``/``_lookup_active_env``),
    # so the native search cold-creates from the config workspace. Rail must
    # anchor there, never in the rejected env's workspace.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    config_ws = tmp_path / "config-ws"
    other_ws = tmp_path / "other-ws"
    config_ws.mkdir()
    other_ws.mkdir()
    (config_ws / "m.txt").write_text("MARKER_CONFIG\n")
    (other_ws / "m.txt").write_text("MARKER_OTHER\n")
    _core_workspace_env(monkeypatch, tmp_path, str(config_ws))

    class _RefusedEnv:
        """A disposable cache entry the local plan will not reuse."""

        env_type = "ssh"
        cwd = str(other_ws)

    key = terminal_tool._resolve_container_task_id("t-refused")
    terminal_tool._active_environments[key] = _RefusedEnv()
    try:
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id="t-refused", session_id="s1")
        # RED before the fix: the refused env's workspace is sent and spawned in.
        assert directive is not None  # the effective workspace is still intercepted
        payload = json.loads(router.calls()[0]["stdin"])
        assert payload["cwd"] == str(config_ws)
        assert router.calls()[0]["cwd"] == str(config_ws)
        # The native search really runs in the config workspace: the core refused
        # the tagged entry and cold-created from the cold chain.
        native = _native_search(terminal_tool, "t-refused", "MARKER")
        assert "MARKER_CONFIG" in native and "MARKER_OTHER" not in native
    finally:
        terminal_tool._active_environments.pop(key, None)


def test_native_search_abstains_when_the_base_dies_at_the_handoff(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera finding 2: the workspace is removed AFTER the hook's enterability
    # check and BEFORE the client picks its spawn directory. The native search
    # reports its own cwd error there, so Rail must abstain: no directive and no
    # spawn in an unrelated fallback directory (a second isdir check that merely
    # inherits is not sufficient).
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws = tmp_path / "handoff-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_HANDOFF\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))
    handler = make_pre_tool_call_handler()
    real_enterable = backend.cwd_enterable
    seen: list[str] = []

    def _enterable_once_then_gone(path: str) -> bool:
        seen.append(path)
        return real_enterable(path) if len(seen) == 1 else False

    monkeypatch.setattr(backend, "cwd_enterable", _enterable_once_then_gone)
    with fake_router(reply=deny_reply("hit")) as router:
        seeded = _native_search(terminal_tool, "t-handoff", "MARKER")
        assert "MARKER_HANDOFF" in seeded
        directive = handler(tool_name="search_files",
                            args={"pattern": "MARKER", "path": "."},
                            task_id="t-handoff", session_id="s1")
    # RED before the fix: the block is emitted from the fallback spawn.
    assert directive is None
    # The proven base was re-checked at the spawn and refused there: no fallback.
    assert seen == [str(ws), str(ws)]
    assert router.calls() == []  # nothing spawned in an unrelated directory


def test_path_b_native_search_abstains_after_a_parent_cd(tmp_path, isolated_core):
    # Vera finding 3 with the real core: seed the configured workspace, run a
    # normal terminal ``cd`` to a second one, then compare the native search
    # against a fresh shell-hook child on the supported unbound wire shape. The
    # child sees none of the parent's records and the wire carries no per-call
    # workspace, so it must abstain rather than deny against the stale base.
    from tests.test_real_loader import _find_hermes_workspace

    hermes_ws = _find_hermes_workspace()
    if hermes_ws is None:
        pytest.skip("no importable Hermes core found")
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws_a = tmp_path / "ws-a"
    ws_b = tmp_path / "ws-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "m.txt").write_text("MARKER_A\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    home = tmp_path / "home"
    home.mkdir()
    os.environ["HERMES_HOME"] = str(home)
    os.environ["TERMINAL_ENV"] = "local"
    os.environ["TERMINAL_CWD"] = str(ws_a)
    try:
        seeded = _native_search(terminal_tool, "t-pathb-cd", "MARKER")
        assert "MARKER_A" in seeded
        terminal_tool._handle_terminal({"command": f"cd '{ws_b}'"}, task_id="t-pathb-cd")
        moved = _native_search(terminal_tool, "t-pathb-cd", "MARKER")
        assert "MARKER_B" in moved and "MARKER_A" not in moved
        capture = str(tmp_path / "c.jsonl")
        payload = json.dumps({
            "hook_event_name": "pre_tool_call",
            "tool_name": "search_files",
            "tool_input": {"pattern": "MARKER", "path": "."},
            "session_id": "s1",
            "cwd": str(ws_a),
            "extra": {"kanban_task_id": "t_x"},
        })
        env = {**os.environ, "MEMTRACE_RAIL_BIN": FAKE_BIN,
               "MEMTRACE_RAIL_FAKE_CAPTURE": capture,
               "MEMTRACE_RAIL_FAKE_REPLY": deny_reply("tools.py:1-2"),
               "MEMTRACE_RAIL_NATIVE_SEARCH": "true", "PYTHONPATH": hermes_ws}
        result = subprocess.run([sys.executable, HOOK], check=False, input=payload,
                                capture_output=True, text=True, timeout=30, env=env)
        assert result.returncode == 0
        # RED before the fix: a block anchored to the stale configured workspace.
        assert result.stdout.strip() == ""
        assert not Path(capture).exists() or Path(capture).read_text().strip() == ""
    finally:
        for key in ("HERMES_HOME", "TERMINAL_ENV", "TERMINAL_CWD"):
            os.environ.pop(key, None)


# --- old-core compatibility + Path A proof findings (Vera t_37a220f9 1-3) ----


def _install_old_core_seam(monkeypatch, env: type) -> None:
    """Add the c8187f24-shape legacy env-cache seam to an installed fake core:
    ``_active_environments``/``_env_lock``/``_resolve_container_task_id``/
    ``_last_activity`` present, the eligibility API (``_planned_backends``/
    ``_lookup_active_env``) absent."""
    import sys
    import threading

    fake = sys.modules["tools.terminal_tool"]
    fake._active_environments = {}
    fake._env_lock = threading.Lock()
    fake._resolve_container_task_id = lambda task_id: task_id or "default"
    fake._last_activity = {}
    fake._active_environments["t-oldcore"] = env()


def test_native_search_routes_the_live_env_on_an_old_core_without_the_eligibility_seam(
    monkeypatch, fake_router, opt_in, tmp_path
):
    # Vera t_37a220f9 finding 1: on the real older Hermes core (c8187f24 shape --
    # ``_planned_backends`` absent), the native search reuses the cached env under
    # the collapsed key as-is (the old ``_get_file_ops`` has no backend tag gate),
    # so a startup override A plus a live move to B must route and spawn in B.
    # RED before the fix: the eligibility lookup was unreadable, the cold chain
    # guessed the startup override A, and the synthetic deny blocked there.
    ws_a = tmp_path / "old-a"
    ws_b = tmp_path / "old-b"
    ws_a.mkdir()
    ws_b.mkdir()
    install_fake_core(monkeypatch, env_type="local", overrides={"cwd": str(ws_a)},
                      config_cwd=str(ws_a))

    class _OldCoreEnv:
        env_type = "local"
        cwd = ""

    _OldCoreEnv.cwd = str(ws_b)
    _install_old_core_seam(monkeypatch, _OldCoreEnv)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        directive = handler(tool_name="search_files",
                            args={"pattern": "MARKER", "path": "."},
                            task_id="t-oldcore", session_id="s1")
    assert directive is not None  # the effective workspace is still intercepted
    payload = json.loads(router.calls()[0]["stdin"])
    assert payload["cwd"] == str(ws_b)
    assert router.calls()[0]["cwd"] == str(ws_b)


def test_native_search_abstains_when_the_live_lookup_fails(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera t_37a220f9 finding 1 (contract): a FAILED live-env lookup is not a
    # proven miss -- the core may still reuse an env the cold chain cannot see,
    # so Rail abstains with zero router contact instead of guessing a workspace.
    # RED before the fix: the failure collapsed into the cold chain and the
    # config default was sent and spawned in.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws = tmp_path / "unproven-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_U\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))

    def _boom(task_id):
        raise RuntimeError("planned backends unreadable")

    monkeypatch.setattr(terminal_tool, "_planned_backends", _boom)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-unproven", session_id="s1") is None
    assert router.calls() == []


def test_native_search_accounts_for_the_file_ops_wrapper_rescue(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera t_37a220f9 finding 2: after the real degraded-env eviction drops the
    # live env, the core's file-ops wrapper rescue fills the absent session
    # record from the wrapper's cwd snapshot BEFORE cold-creating, so the native
    # search still runs in the seeded workspace B -- not the config default A.
    # The hook runs first (before that restoration) and must account for the
    # authoritative recovery step. RED before the fix: it sent/spawned in A.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    from terminal_backends.lifecycle import _evict_environment_for_task

    ws_a = tmp_path / "rescue-a"
    ws_b = tmp_path / "rescue-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "m.txt").write_text("MARKER_A\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws_a))
    terminal_tool.register_task_env_overrides("default", {"cwd": str(ws_b)})
    try:
        seeded = _native_search(terminal_tool, "t-rescue", "MARKER")
        assert "MARKER_B" in seeded  # the override seeds the env and wrapper snapshot
        terminal_tool.clear_task_env_overrides("default")
        assert terminal_tool.tool_session_cwd("t-rescue") is None
        _evict_environment_for_task("t-rescue")  # drops the env; the wrapper stays
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id="t-rescue", session_id="s1")
        assert directive is not None
        payload = json.loads(router.calls()[0]["stdin"])
        assert payload["cwd"] == str(ws_b)
        assert router.calls()[0]["cwd"] == str(ws_b)
        # The native search really restores B through the rescue step.
        native = _native_search(terminal_tool, "t-rescue", "MARKER")
        assert "MARKER_B" in native and "MARKER_A" not in native
    finally:
        terminal_tool.clear_task_env_overrides("default")
        terminal_tool.clear_session_cwd("t-rescue")


def test_native_search_normalizes_an_empty_task_id_like_the_core(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera t_37a220f9 finding 3: the callback's supported empty task value is
    # normalized to "default" by the core (``_get_file_ops``: ``task_id or
    # "default"``), so with no live env the native search resolves the
    # default-task session record B. Rail must use the same identity for the
    # session/override resolution instead of skipping the record and guessing
    # the config default A. RED before the fix: it sent/spawned in A.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    from tools.terminal_tool import record_session_cwd

    ws_a = tmp_path / "norm-a"
    ws_b = tmp_path / "norm-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "m.txt").write_text("MARKER_A\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws_a))
    record_session_cwd("default", str(ws_b))
    try:
        assert terminal_tool.tool_session_cwd("default") == str(ws_b)
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id="", session_id="s1")
        assert directive is not None
        payload = json.loads(router.calls()[0]["stdin"])
        assert payload["cwd"] == str(ws_b)
        assert router.calls()[0]["cwd"] == str(ws_b)
        native = _native_search(terminal_tool, "", "MARKER")
        assert "MARKER_B" in native and "MARKER_A" not in native
    finally:
        terminal_tool.clear_session_cwd("default")


# --- real-core differential denies + effective locality (Vera t_6f1a2bc8) ----


def test_native_search_abstains_when_the_rescue_fill_misses_the_read_key(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera t_6f1a2bc8 finding 1: the core's fill-only wrapper rescue writes
    # ``record_session_cwd(raw)``, while the cold creation reads
    # ``tool_session_cwd(raw)`` = ``get_session_cwd(session_cwd_key(raw))``. With
    # a conversation key bound those keys differ, so the native search
    # cold-creates in the config workspace A and the wrapper's B is NOT
    # authoritative: Rail must abstain with zero router contact.
    # RED before the fix: it routed and spawned in B and emitted the synthetic deny.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    from approval.context import reset_current_session_key, set_current_session_key
    from terminal_backends.lifecycle import _evict_environment_for_task
    from tools.builtin.files import tool as files_tool

    ws_a = tmp_path / "split-a"
    ws_b = tmp_path / "split-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "m.txt").write_text("MARKER_A\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    task = "t-split"
    _core_workspace_env(monkeypatch, tmp_path, str(ws_b))
    token = set_current_session_key("synthetic-conversation-key")
    try:
        assert terminal_tool.session_cwd_key(task) != task
        seeded = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_B" in seeded  # the override-free seed really searches B
        key = terminal_tool._resolve_container_task_id(task)
        assert files_tool._file_ops_cache.get(key) is not None
        assert terminal_tool.tool_session_cwd(task) is None  # the record is unfilled
        monkeypatch.setenv("TERMINAL_CWD", str(ws_a))
        _evict_environment_for_task(task)  # drops the live env; the wrapper stays
        assert key not in terminal_tool._active_environments
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            assert handler(tool_name="search_files",
                           args={"pattern": "MARKER", "path": "."},
                           task_id=task, session_id="s1") is None
        assert router.calls() == []  # no wrong-workspace deny
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_A" in native and "MARKER_B" not in native
    finally:
        reset_current_session_key(token)
        files_tool._file_ops_cache.pop(terminal_tool._resolve_container_task_id(task), None)
        terminal_tool.clear_session_cwd(task)


def test_native_search_uses_the_file_tools_lookup_keys_not_the_terminal_helper(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera t_6f1a2bc8 finding 2: an env cached under the ORIGINATING raw task id
    # is not reused once the call collapses to another key -- the native file tool
    # looks up ``_lookup_active_env(key, None, backends)``. Registering a
    # task-specific local override and clearing it through the real API leaves
    # exactly that raw-key entry, and the search cold-creates in the config
    # workspace A. RED before the fix: Rail honored the raw-key env and sent B.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    from tools.builtin.files import tool as files_tool

    ws_a = tmp_path / "rawkey-a"
    ws_b = tmp_path / "rawkey-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "m.txt").write_text("MARKER_A\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    task = "t-rawkey"
    _core_workspace_env(monkeypatch, tmp_path, str(ws_b))
    terminal_tool.register_task_env_overrides(task, {"cwd": str(ws_b), "env_type": "local"})
    try:
        assert terminal_tool._resolve_container_task_id(task) == task
        seeded = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_B" in seeded
        terminal_tool.clear_task_env_overrides(task)
        key = terminal_tool._resolve_container_task_id(task)
        assert key != task  # the call now collapses elsewhere
        assert task in terminal_tool._active_environments
        assert key not in terminal_tool._active_environments
        assert files_tool._file_ops_cache.get(task) is not None
        monkeypatch.setenv("TERMINAL_CWD", str(ws_a))
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id=task, session_id="s1")
        assert directive is not None  # the effective workspace is still intercepted
        payload = json.loads(router.calls()[0]["stdin"])
        # RED before the fix: the raw-key env's workspace B is sent and spawned in.
        assert payload["cwd"] == str(ws_a)
        assert router.calls()[0]["cwd"] == str(ws_a)
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_A" in native and "MARKER_B" not in native
    finally:
        terminal_tool.clear_task_env_overrides(task)
        terminal_tool._active_environments.pop(task, None)


def test_native_search_abstains_on_an_ambiguous_non_absolute_base(
    tmp_path, monkeypatch, fake_router, opt_in
):
    # Vera t_6f1a2bc8 finding 3: a ``~/chosen`` override is entered LITERALLY by
    # the router spawn (relative to the firing directory, where ``~`` is a real
    # directory pointing at A) while the native local constructor expands the home
    # (pointing at B). The spelling identifies the wrong directory, so Rail must
    # abstain. RED before the fix: it sent and spawned in the literal ``~/chosen``.
    base = tmp_path / "firing"
    ws_a, ws_b, home = base / "A", base / "B", base / "expanded-home"
    for directory in (ws_a, ws_b, home):
        directory.mkdir(parents=True)
    (ws_a / "m.txt").write_text("MARKER_A\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    (home / "chosen").symlink_to(ws_b, target_is_directory=True)
    literal = base / "~"
    literal.mkdir()
    (literal / "chosen").symlink_to(ws_a, target_is_directory=True)
    monkeypatch.chdir(base)
    monkeypatch.setenv("HOME", str(home))
    install_fake_core(monkeypatch, env_type="local", overrides={"cwd": "~/chosen"},
                      config_cwd=str(ws_a))
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-tilde", session_id="s1") is None
    assert router.calls() == []  # zero contact: the native search reports its own B


def test_native_search_abstains_on_a_non_local_reuse_on_an_old_core(
    tmp_path, monkeypatch, fake_router, opt_in
):
    # Vera t_6f1a2bc8 finding 4: the older core reuses the collapsed-key env with
    # NO backend tag predicate, so a docker-tagged cached object is the one the
    # search really enters while the configured plan says local. Configured
    # locality proves nothing about that object, so an unknown/non-local reuse must
    # not contact the host router. RED before the fix: it routed and blocked in the
    # tagged object's workspace.
    ws_a = tmp_path / "oldtag-a"
    ws_b = tmp_path / "oldtag-b"
    ws_a.mkdir()
    ws_b.mkdir()
    install_fake_core(monkeypatch, env_type="local", config_cwd=str(ws_a))

    class _TaggedEnv:
        """A cached object on another backend: a fixture label, no Docker call."""

        env_type = "docker"
        cwd = str(ws_b)

    _install_old_core_seam(monkeypatch, _TaggedEnv)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-oldcore", session_id="s1") is None
    assert router.calls() == []


def test_native_search_abstains_on_an_untagged_reuse(
    tmp_path, monkeypatch, fake_router, opt_in
):
    # The same invariant for an env that carries no ``str`` backend tag: the core
    # reuses it (``_cached_env_on_backend`` cannot compare it), so its locality is
    # unknown here and must not be assumed local. RED before the fix: it routed.
    ws_a = tmp_path / "untagged-a"
    ws_b = tmp_path / "untagged-b"
    ws_a.mkdir()
    ws_b.mkdir()
    install_fake_core(monkeypatch, env_type="local", config_cwd=str(ws_a))

    class _UntaggedEnv:
        cwd = str(ws_b)

    _install_old_core_seam(monkeypatch, _UntaggedEnv)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-oldcore", session_id="s1") is None
    assert router.calls() == []


# --- both-core wrong-workspace denies + read-only proof (Vera t_5fa3133e) -----


def test_native_search_abstains_on_an_ambiguous_absolute_spelling(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera t_5fa3133e finding 1: ``TERMINAL_CWD=A/link/..`` with ``A/link ->
    # B/inner``. The native search enters through a bash ``cd`` (logical ``..``:
    # the parent of the literal path A) while the router spawn enters through
    # ``Popen(cwd=)`` (physical: the link target's parent B) -- the literal
    # absolute spelling identifies two directories, so Rail abstains with zero
    # contact before a synthetic hit in B can block. RED before the fix: it sent
    # and spawned the literal spelling and blocked from B.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    base = tmp_path / "amb"
    a, inner = base / "A", base / "B" / "inner"
    a.mkdir(parents=True)
    inner.mkdir(parents=True)
    (a / "m.txt").write_text("MARKER_A\n")
    (inner / "m.txt").write_text("MARKER_B\n")
    (a / "link").symlink_to(inner, target_is_directory=True)
    spelling = str(a / "link" / "..")
    _core_workspace_env(monkeypatch, tmp_path, spelling)
    # The handler runs before any native search seeds the live env, so the
    # literal spelling reaches Rail through the cold chain's config base --
    # exactly the shape Vera reproduced.
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-amb", session_id="s1") is None
    assert router.calls() == []  # ambiguous absolute spelling: zero contact
    native = _native_search(terminal_tool, "t-amb", "MARKER")
    assert "MARKER_A" in native and "MARKER_B" not in native  # native = A
    assert os.path.realpath(spelling) == os.path.realpath(str(base / "B"))


def test_native_search_abstains_on_an_ambiguous_reuse_spelling_on_an_old_core(
    tmp_path, monkeypatch, fake_router, opt_in
):
    # The same identity proof on the old-core shape: a reused object whose cwd
    # is an ambiguous absolute spelling (``A/link/..`` escaping into B) names no
    # provably identical workspace for the spawn, so Rail abstains. RED before
    # the fix: it routed and blocked in the literal spelling.
    base = tmp_path / "amb-old"
    a, inner = base / "A", base / "B" / "inner"
    a.mkdir(parents=True)
    inner.mkdir(parents=True)
    (a / "m.txt").write_text("MARKER_A\n")
    (inner / "m.txt").write_text("MARKER_B\n")
    (a / "link").symlink_to(inner, target_is_directory=True)
    ws_a = tmp_path / "cfg-a"
    ws_a.mkdir()
    (ws_a / "m.txt").write_text("MARKER_CFG\n")
    install_fake_core(monkeypatch, env_type="local", config_cwd=str(ws_a))

    class _AmbiguousReuse:
        env_type = "local"
        cwd = ""

    _AmbiguousReuse.cwd = str(a / "link" / "..")
    _install_old_core_seam(monkeypatch, _AmbiguousReuse)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-oldcore", session_id="s1") is None
    assert router.calls() == []


def test_native_search_does_not_fall_past_a_present_whitespace_override(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera t_5fa3133e finding 2: a whitespace-only cwd override is PRESENT in
    # the core's truthiness chain -- the native search resolves it relative to
    # the firing directory (the child named " ", marker B) and never reaches the
    # config base A. Rail must separate present-but-unproven from absent and not
    # fall through to the lower-priority base. RED before the fix: strip-
    # emptiness dropped the override and blocked in A.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    firing = tmp_path / "firing"
    firing.mkdir()
    (firing / " ").mkdir()
    (firing / " " / "m.txt").write_text("MARKER_SPACE\n")
    config_ws = tmp_path / "config-ws"
    config_ws.mkdir()
    (config_ws / "m.txt").write_text("MARKER_CONFIG\n")
    _core_workspace_env(monkeypatch, tmp_path, str(config_ws))
    monkeypatch.chdir(firing)
    terminal_tool.register_task_env_overrides("t-space-ov", {"cwd": " ", "env_type": "local"})
    try:
        # The handler runs BEFORE any native search seeds the live env, so the
        # cold chain is the only state: the present whitespace override must win
        # (abstain), never fall through to the config base A.
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            assert handler(tool_name="search_files",
                           args={"pattern": "MARKER", "path": "."},
                           task_id="t-space-ov", session_id="s1") is None
        assert router.calls() == []  # present-but-unproven override: abstain
        native = _native_search(terminal_tool, "t-space-ov", "MARKER")
        assert "MARKER_SPACE" in native and "MARKER_CONFIG" not in native
    finally:
        terminal_tool.clear_task_env_overrides("t-space-ov")


def test_native_search_abstains_on_a_whitespace_only_cwd_override_on_an_old_core(
    tmp_path, monkeypatch, fake_router, opt_in
):
    # The same present-vs-absent separation on the old-core shape: the legacy
    # cold chain honors a truthy whitespace override, so an unprovable one wins
    # over the config base and abstains. RED before the fix: it fell through and
    # blocked in the config workspace.
    ws_a = tmp_path / "wspace-a"
    ws_a.mkdir()
    (ws_a / "m.txt").write_text("MARKER_CFG\n")
    install_fake_core(monkeypatch, env_type="local", overrides={"cwd": " "},
                      config_cwd=str(ws_a))
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-oldcore", session_id="s1") is None
    assert router.calls() == []


def test_native_search_abstains_on_a_present_untagged_env_with_empty_cwd(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera t_5fa3133e finding 3: seed an actual native search and retain its
    # cached wrapper in B; change only the cached object's tag to ``None`` and
    # its live cwd to ``''``. The native still searches B through the retained
    # wrapper, but the present object proves nothing here (untagged, no
    # workspace), so Rail abstains with zero contact instead of classifying it
    # as a miss and blocking through the wrapper/cold branch. RED before the
    # fix: it blocked in B after one contact.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws_b = tmp_path / "keep-b"
    ws_b.mkdir()
    (ws_b / "m.txt").write_text("MARKER_B\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws_b))
    task = "t-untagged-empty"
    seeded = _native_search(terminal_tool, task, "MARKER")
    assert "MARKER_B" in seeded
    key = terminal_tool._resolve_container_task_id(task)
    env = terminal_tool._active_environments[key]
    env.env_type = None  # untagged: the core reuses it ungated, locality unknown
    env.cwd = ""  # empty: the object names no workspace
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id=task, session_id="s1") is None
    assert router.calls() == []  # present-but-unproven: no cold-chain block


def test_native_search_abstains_on_a_present_untagged_env_with_empty_cwd_on_an_old_core(
    tmp_path, monkeypatch, fake_router, opt_in
):
    # The same present-but-unproven invariant on the old-core shape: the legacy
    # reuse has no tag predicate, so an untagged object with an empty cwd proves
    # nothing and must abstain rather than block through the cold chain. RED
    # before the fix: the empty cwd collapsed into a proven miss and blocked in
    # the config workspace.
    ws_a = tmp_path / "old-empty-a"
    ws_a.mkdir()
    (ws_a / "m.txt").write_text("MARKER_CFG\n")
    install_fake_core(monkeypatch, env_type="local", config_cwd=str(ws_a))

    class _UntaggedEmptyEnv:
        cwd = ""

    _install_old_core_seam(monkeypatch, _UntaggedEmptyEnv)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-oldcore", session_id="s1") is None
    assert router.calls() == []


class _WriteRecordingActivity(dict):
    """A ``_last_activity`` stand-in that records every attempted lifecycle
    write (set/del/pop/setdefault) with the owning thread, including a no-op
    restoration. Sequential dict equality cannot see write-then-restore-to-
    same-value -- the blind spot through which the #593 invariant survived two
    correction rounds (Quinn #602 Addition 1)."""

    def __init__(self, data):
        super().__init__(data)
        self.writes: list[tuple[str, object, int]] = []

    def __setitem__(self, key, value):
        self.writes.append(("set", key, threading.get_ident()))
        super().__setitem__(key, value)

    def __delitem__(self, key):
        self.writes.append(("del", key, threading.get_ident()))
        super().__delitem__(key)

    def pop(self, key, *args):
        self.writes.append(("pop", key, threading.get_ident()))
        return super().pop(key, *args)

    def setdefault(self, key, default=None):
        self.writes.append(("setdefault", key, threading.get_ident()))
        return super().setdefault(key, default)

    def writes_from(self, thread_ident: int) -> list:
        return [w for w in self.writes if w[2] == thread_ident]


class _LockRecorder:
    """Wraps the core's ``_env_lock``: records acquire/release events with the
    owning thread, counts holds, and fires *on_acquire* on the hook thread's
    first acquire. The lock boundary the pure-read proof still exercises --
    the snapshot get-hook of the candidate design never fires under a pure-read
    mirror (Quinn #602 Q5.3, Vera #612 criteria 3-4)."""

    def __init__(self, lock, hook_thread: int, on_acquire=None):
        self._lock = lock
        self._hook_thread = hook_thread
        self._on_acquire = on_acquire
        self._fired = False
        self.events: list[tuple[str, int]] = []
        self.holds = 0

    def acquire(self):
        self._lock.acquire()
        self.holds += 1
        ident = threading.get_ident()
        self.events.append(("acquire", ident))
        if not self._fired and ident == self._hook_thread:
            self._fired = True
            if self._on_acquire is not None:
                self._on_acquire()

    def release(self):
        self.holds -= 1
        self.events.append(("release", threading.get_ident()))
        self._lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


@pytest.mark.parametrize("seeded", [True, False])
def test_hook_records_no_lifecycle_write_on_a_live_hit(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in, seeded
):
    # Vera #593 read-only invariant, criteria 1-3: the eligibility proof
    # records ZERO attempted lifecycle writes on a live hit, seeded AND absent
    # activity -- the write-then-restore shape of both rejected SHAs is
    # visible to this instrument even though dict equality hides it. The hit
    # still routes and blocks (disabling interception cannot pass). RED at
    # 2e1f0996 AND 810e87b1 (the mutating wrapper writes on hit); GREEN at the
    # replacement and the no-hook baseline.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws = tmp_path / "act-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_A\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))
    task = f"t-activity-{int(seeded)}"  # unique per case: the core's
    # identical-search guardrail counts consecutive repeats process-wide
    terminal_tool.register_task_env_overrides(task, {"cwd": str(ws), "env_type": "local"})
    try:
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_A" in native
        if not seeded:
            terminal_tool._last_activity.pop(
                terminal_tool._resolve_container_task_id(task), None)
        before = dict(terminal_tool._last_activity)
        recorder = _WriteRecordingActivity(before)
        monkeypatch.setattr(terminal_tool, "_last_activity", recorder)
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")):
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id=task, session_id="s1")
        assert directive is not None  # the live hit routes and blocks
        assert recorder.writes == []  # zero Rail-attributable lifecycle writes
        assert dict(recorder) == before  # secondary: dict equality
    finally:
        terminal_tool.clear_task_env_overrides(task)


@pytest.mark.parametrize("seeded", [True, False])
def test_hook_records_no_lifecycle_write_on_a_zero_contact_abstention(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in, seeded
):
    # The same instrument when Rail emits NO directive: an untagged reuse is
    # a lookup hit that the mutating wrapper refreshes even though the handler
    # abstains with zero contacts. RED at both rejected SHAs (the wrapper's
    # hit write); GREEN at the replacement (the mirror writes nothing on the
    # hit it proves unproven from).
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws = tmp_path / "act-unproven-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_A\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))
    task = f"t-activity-unproven-{int(seeded)}"
    terminal_tool.register_task_env_overrides(task, {"cwd": str(ws), "env_type": "local"})
    try:
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_A" in native
        key = terminal_tool._resolve_container_task_id(task)
        terminal_tool._active_environments[key].env_type = None
        if not seeded:
            terminal_tool._last_activity.pop(key, None)
        before = dict(terminal_tool._last_activity)
        recorder = _WriteRecordingActivity(before)
        monkeypatch.setattr(terminal_tool, "_last_activity", recorder)
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            assert handler(tool_name="search_files",
                           args={"pattern": "MARKER", "path": "."},
                           task_id=task, session_id="s1") is None
        assert router.calls() == []  # present-but-unproven: abstain, no contact
        assert recorder.writes == []  # zero Rail-attributable lifecycle writes
        assert dict(recorder) == before  # secondary: dict equality
    finally:
        terminal_tool.clear_task_env_overrides(task)


@pytest.mark.parametrize("seeded", [True, False])
def test_hook_records_no_lifecycle_write_on_an_old_core_reuse(
    tmp_path, monkeypatch, fake_router, opt_in, seeded
):
    # Old-core shape guard: the legacy env-cache read writes nothing, so a
    # routed live hit leaves ``_last_activity`` untouched (the old core's own
    # fast-path refresh belongs to the native search, not the hook's proof).
    # GREEN at candidate AND replacement -- the legacy branch is unchanged.
    ws = tmp_path / "old-act-ws"
    ws.mkdir()
    install_fake_core(monkeypatch, env_type="local", config_cwd=str(ws))

    class _ActiveReuse:
        env_type = "local"
        cwd = ""

    _ActiveReuse.cwd = str(ws)
    _install_old_core_seam(monkeypatch, _ActiveReuse)
    if seeded:
        sys.modules["tools.terminal_tool"]._last_activity["t-oldcore"] = 1.0
    before = dict(sys.modules["tools.terminal_tool"]._last_activity)
    recorder = _WriteRecordingActivity(before)
    monkeypatch.setattr(sys.modules["tools.terminal_tool"], "_last_activity", recorder)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")):
        directive = handler(tool_name="search_files",
                            args={"pattern": "MARKER", "path": "."},
                            task_id="t-oldcore", session_id="s1")
    assert directive is not None  # the live hit routes and blocks
    assert recorder.writes == []  # the legacy read writes nothing
    assert dict(recorder) == before  # secondary: dict equality


# --- Vera t_452aa798 final findings: read-only eligibility + PathLike override --


# --- Vera #593 pure-read proof: lock serialization + real-seam refusal -------


@pytest.mark.parametrize("seeded", [True, False])
def test_hook_and_overlapping_native_refresh_serialize_on_env_lock(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in, seeded
):
    # Vera #612 criteria 3-4 + Quinn #602 Addition 2: the original
    # native-refresh-before-hook-entry interleave, re-pointed to the lock
    # boundary -- the pure-read proof never reads ``_last_activity``, so the
    # candidate's snapshot get-hook would pass for the wrong reason. A real
    # native call on the same key overlaps the hook's lock entry: the native
    # stamp survives, Rail records zero writes on its own thread, the lock
    # serializes (the worker's acquire follows the hook's release), and
    # completion is bounded. Event ordering, not sleeps. RED at both rejected
    # SHAs via the write recorder (the wrapper writes on the hit); GREEN at
    # the replacement.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws = tmp_path / "race-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_A\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))
    task = f"t-race-lock-{int(seeded)}"  # unique per case: the core's
    # identical-search guardrail counts consecutive repeats process-wide
    terminal_tool.register_task_env_overrides(task, {"cwd": str(ws), "env_type": "local"})
    key = terminal_tool._resolve_container_task_id(task)
    try:
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_A" in native
        if not seeded:
            terminal_tool._last_activity.pop(key, None)
        recorder = _WriteRecordingActivity(dict(terminal_tool._last_activity))
        monkeypatch.setattr(terminal_tool, "_last_activity", recorder)
        main_tid = threading.get_ident()
        started = threading.Event()
        finished = threading.Event()
        recorded = []
        errors = []
        worker_holder = []

        def _run_worker():
            worker_holder.append(threading.Thread(target=_native_worker))
            worker_holder[0].start()
            started.wait(timeout=10)

        def _native_worker():
            started.set()
            try:
                assert "MARKER_A" in _native_search(terminal_tool, task, "MARKER_A")
                recorded.append(recorder.get(key))
            except BaseException as exc:  # noqa: BLE001
                errors.append(exc)
            finally:
                finished.set()

        lock_recorder = _LockRecorder(terminal_tool._env_lock, main_tid, _run_worker)
        monkeypatch.setattr(terminal_tool, "_env_lock", lock_recorder)
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")):
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id=task, session_id="s1")
        assert directive is not None  # the live hit still routes (interception exercised)
        worker_holder[0].join(timeout=10)
        assert not errors, errors
        assert finished.is_set()  # bounded completion
        fresh = recorded[0]
        assert fresh is not None
        # The native search's fresh timestamp survived the hook's proof.
        assert recorder.get(key) == fresh
        # Rail recorded zero writes on its own thread; the worker's writes are
        # the native search's, not the hook's.
        assert recorder.writes_from(main_tid) == []
        # Lock serialization: the worker's acquire follows the hook's release.
        hook_release = next(i for i, (op, tid) in enumerate(lock_recorder.events)
                            if op == "release" and tid == main_tid)
        worker_acquire = next(i for i, (op, tid) in enumerate(lock_recorder.events)
                              if op == "acquire" and tid != main_tid)
        assert worker_acquire > hook_release
    finally:
        terminal_tool.clear_task_env_overrides(task)


@pytest.mark.parametrize("seeded", [True, False])
def test_hook_records_no_write_when_admission_refuses_at_the_real_seam(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in, seeded
):
    # Vera #593 refusal control + Quinn #602 Addition 2: inject the refusal at
    # the ACTUAL admission seam (``admit_env``) on a present eligible object --
    # the replacement no longer calls ``_lookup_active_env``, so the old
    # wrapper-level patch would pass for the wrong reason. The seam is reached
    # under the hook's lock, an otherwise-routable lower-priority base is
    # registered, and the hook abstains with zero contacts and records zero
    # writes on seeded AND absent activity. RED at 2e1f0996 (the wrapper writes
    # before ``admit_env`` can refuse, and the finally-restore writes again);
    # GREEN at the replacement (the mirror raises having written nothing).
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    from terminal_backends import hosted_scope as hs
    ws = tmp_path / "raise-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_A\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))
    task = f"t-raise-refusal-{int(seeded)}"
    terminal_tool.register_task_env_overrides(task, {"cwd": str(ws), "env_type": "local"})
    key = terminal_tool._resolve_container_task_id(task)
    try:
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_A" in native
        if not seeded:
            terminal_tool._last_activity.pop(key, None)
        before = dict(terminal_tool._last_activity)
        recorder = _WriteRecordingActivity(before)
        monkeypatch.setattr(terminal_tool, "_last_activity", recorder)
        lock_recorder = _LockRecorder(terminal_tool._env_lock, threading.get_ident())
        monkeypatch.setattr(terminal_tool, "_env_lock", lock_recorder)
        reached_under_lock = []

        def _refuse(env):
            reached_under_lock.append(lock_recorder.holds > 0)
            raise hs.CrossAgentHandleRefused("injected refusal at the admission seam")

        monkeypatch.setattr(hs, "admit_env", _refuse)
        # An otherwise-routable lower-priority base is registered: without the
        # hook's abstention the cold chain would route it.
        assert terminal_tool.resolve_task_overrides(task).get("cwd") == str(ws)
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            assert handler(tool_name="search_files",
                           args={"pattern": "MARKER", "path": "."},
                           task_id=task, session_id="s1") is None
        assert router.calls() == []  # abstain, zero contact
        assert reached_under_lock == [True]  # the refusal seam was reached under the lock
        assert recorder.writes == []  # zero Rail-attributable writes
        assert dict(recorder) == before  # secondary: dict equality
    finally:
        terminal_tool.clear_task_env_overrides(task)


# --- Vera #593 reaper overlap: hit / miss / refusal (Iris #597 criterion 2,
# --- Quinn #602 Addition 2, Vera #612 criteria 1-2) --------------------------


@pytest.mark.parametrize("outcome", ["hit", "miss", "refusal"])
def test_reaper_phase0_overlap_retains_busy_env_under_the_proof(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in, outcome
):
    # The REAL 300s sweep on a real local object: seed a stamp 301s old at the
    # default lifetime, inject the reaper's lock-free phase-0 busy-env refresh
    # (lifecycle.py:184) between the proof's cached-env read and the stale
    # sweep, and assert the same invocation's selection RETAINS the object,
    # keeps the exact reaper stamp and records no teardown -- with an
    # equivalent no-hook control. The interception is exercised per outcome
    # (hit/miss route with the expected cwd; refusal abstains with zero
    # contact), so disabling interception cannot pass. Expected classification:
    # miss teardown RED at 2e1f0996, GREEN at 810e87b1/no-hook; hit teardown
    # RED at BOTH, GREEN no-hook; ALL GREEN at the replacement (the proof
    # writes nothing, so phase-0 survives every outcome).
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    from terminal_backends import lifecycle as lc
    ws = tmp_path / "reaper-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_R\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))
    task = f"t-reaper-{outcome}"
    terminal_tool.register_task_env_overrides(task, {"cwd": str(ws), "env_type": "local"})
    key = terminal_tool._resolve_container_task_id(task)
    try:
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_R" in native  # a REAL local env object exists
        env = terminal_tool._active_environments[key]
        if outcome == "miss":
            env.env_type = "docker"  # inert incompatible tag on a real local object
        # Start from a clean activity dict so the sweep can only act on our key.
        terminal_tool._last_activity.clear()
        terminal_tool._last_activity[key] = time.time() - 301  # stale at 300s
        # Gated phase-0 write between the proof read and the stale sweep: the
        # reaper's lock-free busy-env refresh, injected right after the core's
        # cached-env read for this key.
        real_cached = terminal_tool._cached_env_on_backend
        injected = []

        def _cached_with_phase0(k, backends):
            result = real_cached(k, backends)
            if not injected and k == key:
                injected.append(time.time())
                terminal_tool._last_activity[key] = injected[0]
            return result

        monkeypatch.setattr(terminal_tool, "_cached_env_on_backend", _cached_with_phase0)
        if outcome == "refusal":
            from terminal_backends import hosted_scope as hs
            monkeypatch.setattr(hs, "admit_env",
                                lambda env: (_ for _ in ()).throw(
                                    hs.CrossAgentHandleRefused("injected refusal")))
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id=task, session_id="s1")
        if outcome == "refusal":
            assert directive is None and router.calls() == []  # abstain, zero contact
        else:
            assert directive is not None  # the expected positive route
            payload = json.loads(router.calls()[0]["stdin"])
            assert payload["cwd"] == str(ws)  # reuse (hit) or proved cold fallback (miss)
        assert injected, "the phase-0 write never landed between proof read and sweep"
        # The same invocation's stale sweep, with teardown recorded.
        retired = []
        real_teardown = lc._teardown_env
        lc._teardown_env = lambda env, task_id, **kw: retired.append(task_id)
        try:
            lc._cleanup_inactive_envs(300)
        finally:
            lc._teardown_env = real_teardown
        assert key in terminal_tool._active_environments  # object retained
        assert retired == []  # no teardown recording
        # The same sweep acted on the REFRESHED stamp, never the 301s seed:
        # the survivor is fresh at sweep time (at the rejected SHAs the
        # finally-restore erases the refresh back to the stale seed and the
        # object is torn down above instead).
        survivor = terminal_tool._last_activity.get(key)
        assert survivor is not None and time.time() - survivor < 300
        # Equivalent no-hook control: the same seeded shape with the phase-0
        # refresh and the sweep, and no hook call at all, retains identically.
        terminal_tool._last_activity.clear()
        terminal_tool._last_activity[key] = time.time() - 301
        terminal_tool._last_activity[key] = time.time()  # phase-0, no hook
        retired2 = []
        lc._teardown_env = lambda env, task_id, **kw: retired2.append(task_id)
        try:
            lc._cleanup_inactive_envs(300)
        finally:
            lc._teardown_env = real_teardown
        assert key in terminal_tool._active_environments and retired2 == []
    finally:
        terminal_tool.clear_task_env_overrides(task)


# --- Unreadable modern primitives: abstention, not miss/legacy/synthetic -----


@pytest.mark.parametrize("fault", ["cached_missing", "lock_missing", "admit_missing",
                                   "cached_raises", "hosted_raises",
                                   "planned_missing", "planned_noncallable", "planned_raises",
                                   "lookup_two_positional", "lookup_required_positional",
                                   "lookup_required_keyword", "lookup_unreadable_signature"])
def test_modern_shape_with_unreadable_primitives_abstains_without_fallthrough(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in, fault
):
    # Vera #612 criteria 3-4 (second half) + Vera t_9790620d finding 2:
    # separately fault the modern proof inputs -- the eligibility PLANNER
    # (missing, noncallable, raising) and the cached/lock/admit/hosted
    # primitives -- to DISTINGUISH abstention from a genuine miss, a legacy
    # fall-through or a synthetic miss. A recognized modern shape with an
    # unavailable proof input abstains with zero contacts and zero writes --
    # never a fall-through to the legacy read (which would route the seeded
    # env after one contact where the native operation reports its own
    # planner error) and never a collapse into the cold chain (which would
    # route the registered override). Contract item 1: never an
    # AttributeError-driven silent decision change.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws = tmp_path / "fault-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_F\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))
    task = f"t-fault-{fault}"
    terminal_tool.register_task_env_overrides(task, {"cwd": str(ws), "env_type": "local"})
    try:
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_F" in native  # an eligible env exists: a legacy fall-through WOULD route it
        lookup_calls = []
        if fault == "cached_missing":
            monkeypatch.delattr(terminal_tool, "_cached_env_on_backend")
        elif fault == "lock_missing":
            monkeypatch.delattr(terminal_tool, "_env_lock")
        elif fault == "admit_missing":
            from terminal_backends import hosted_scope as hs
            monkeypatch.delattr(hs, "admit_env")
        elif fault == "cached_raises":
            def _boom(k, backends):
                raise RuntimeError("cached env unreadable")
            monkeypatch.setattr(terminal_tool, "_cached_env_on_backend", _boom)
        elif fault == "hosted_raises":
            from terminal_backends import hosted_scope as hs
            real_hosted_scope = hs.hosted_scope

            def _boom_scope():
                raise RuntimeError("scope unreadable")
            monkeypatch.setattr(hs, "hosted_scope", _boom_scope)
        elif fault == "planned_missing":
            monkeypatch.delattr(terminal_tool, "_planned_backends")
        elif fault == "planned_noncallable":
            monkeypatch.setattr(terminal_tool, "_planned_backends", "not-callable")
        elif fault == "planned_raises":
            def _boom_planned(task_id):
                raise RuntimeError("planner unavailable")
            monkeypatch.setattr(terminal_tool, "_planned_backends", _boom_planned)
        elif fault == "lookup_two_positional":
            def _two_pos(key, fallback):
                lookup_calls.append((key, fallback))
            monkeypatch.setattr(terminal_tool, "_lookup_active_env", _two_pos)
        elif fault == "lookup_required_positional":
            def _four_pos(key, fallback, backends, required):
                lookup_calls.append((key, fallback, backends, required))
            monkeypatch.setattr(terminal_tool, "_lookup_active_env", _four_pos)
        elif fault == "lookup_required_keyword":
            def _required_kw(key, fallback, backends, *, required):
                lookup_calls.append((key, fallback, backends, required))
            monkeypatch.setattr(terminal_tool, "_lookup_active_env", _required_kw)
        else:  # lookup_unreadable_signature
            class _OpaqueTwoPos:
                # Unreadable signature shape: inspect.signature raises TypeError
                # on the __signature__ attribute, so the call shape is
                # unidentifiable (Vera t_274436f3 finding 2).
                __signature__ = 42

                def __call__(self, key, fallback):
                    lookup_calls.append((key, fallback))
            monkeypatch.setattr(terminal_tool, "_lookup_active_env", _OpaqueTwoPos())
        if fault.startswith("planned_"):
            # Native differential for the planner faults (Vera finding 2: on
            # real d8778557 an eligible env plus a changed-only planner made
            # the native operation report the unavailable planner, never
            # search). The non-planner primitives fault INSIDE the cached
            # lookup, where the core cold-creates and searches instead.
            errored = _native_search(terminal_tool, task, "MARKER")
            assert "MARKER_F" not in errored
        if fault.startswith("lookup_"):
            # Native differential (Vera t_274436f3 finding 2): with the
            # pre-fault file-ops wrapper popped, the native lookup call
            # passes THREE positional arguments; the incompatible or
            # unreadable call shape makes the native operation report its
            # own TypeError, never search -- and the proof must not call
            # the mutating native lookup to discover that.
            from tools.builtin.files import tool as files_tool
            files_tool._file_ops_cache.pop(
                terminal_tool._resolve_container_task_id(task), None)
            try:
                errored = _native_search(terminal_tool, task, "MARKER")
            except TypeError:
                errored = "TypeError"
            assert "MARKER_F" not in errored
            assert lookup_calls == []
        # Zero-write instrument on the abstention: the hook records no lifecycle
        # write on its own thread (#593 pure-read invariant, extended to the
        # planner-fault shapes).
        before = dict(terminal_tool._last_activity)
        recorder = _WriteRecordingActivity(before)
        monkeypatch.setattr(terminal_tool, "_last_activity", recorder)
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            assert handler(tool_name="search_files",
                           args={"pattern": "MARKER", "path": "."},
                           task_id=task, session_id="s1") is None
        assert router.calls() == []  # abstain: zero contact (neither legacy nor cold route)
        assert recorder.writes == []  # zero Rail-attributable lifecycle writes
        assert dict(recorder) == before  # secondary: dict equality
    finally:
        if fault == "hosted_raises":
            # Restore the seam before the core's own cleanup reads it.
            import terminal_backends.hosted_scope as hs
            hs.hosted_scope = real_hosted_scope
        terminal_tool.clear_task_env_overrides(task)


# --- Mutating wrapper removed entirely + eligible reuse beats override -------


def test_pure_read_proof_never_calls_the_mutating_lookup_wrapper(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Contract architecture: the mutating-wrapper call is removed entirely.
    # The proof calls the primitives directly; ``_lookup_active_env`` is
    # presence-checked (modern-shape detection) but never invoked. RED at
    # 2e1f0996 (the wrapper is called once per hit); GREEN at the replacement.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws = tmp_path / "wrapper-ws"
    ws.mkdir()
    (ws / "m.txt").write_text("MARKER_W\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws))
    task = "t-wrapper-never"
    terminal_tool.register_task_env_overrides(task, {"cwd": str(ws), "env_type": "local"})
    try:
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_W" in native
        calls = []
        real_lookup = terminal_tool._lookup_active_env

        def _counting(*args, **kwargs):
            calls.append(args)
            return real_lookup(*args, **kwargs)

        monkeypatch.setattr(terminal_tool, "_lookup_active_env", _counting)
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")):
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id=task, session_id="s1")
        assert directive is not None  # routes via the eligible reuse
        assert calls == []  # the mutating wrapper was never called
    finally:
        terminal_tool.clear_task_env_overrides(task)


def test_eligible_reuse_beats_the_override_like_the_core(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Contract item 6 seam case: an eligible live env in B plus a registered
    # override in A -- the core consults the override only on a proven miss,
    # so the reuse wins and routes in B. Identical decisions at candidate and
    # replacement (the override machinery is untouched by the correction);
    # the native search agrees.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws_a = tmp_path / "reuse-a"
    ws_b = tmp_path / "reuse-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "m.txt").write_text("MARKER_A\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws_a))
    task = "t-reuse-beats"
    terminal_tool.register_task_env_overrides(task, {"cwd": str(ws_b), "env_type": "local"})
    try:
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_B" in native  # the override seeds the eligible env in B
        key = terminal_tool._resolve_container_task_id(task)
        # Re-register an override in A (env_type keeps the task key isolated per
        # the core's predicate). The registration updates the live env's cwd
        # too, so restore B: the override is consulted only on a proven MISS,
        # and the eligible reuse in B must beat it -- a fall-through to the
        # cold chain would route A instead.
        terminal_tool.register_task_env_overrides(task, {"cwd": str(ws_a), "env_type": "local"})
        terminal_tool._active_environments[key].cwd = str(ws_b)
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            directive = handler(tool_name="search_files",
                                args={"pattern": "MARKER", "path": "."},
                                task_id=task, session_id="s1")
        assert directive is not None
        payload = json.loads(router.calls()[0]["stdin"])
        assert payload["cwd"] == str(ws_b)  # eligible reuse beats the override
        native2 = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_B" in native2 and "MARKER_A" not in native2
    finally:
        terminal_tool.clear_task_env_overrides(task)


def test_native_search_does_not_fall_past_a_present_pathlike_override(
    tmp_path, monkeypatch, isolated_core, fake_router, opt_in
):
    # Vera t_452aa798 finding 2: a valid truthy ``Path`` override wins the
    # core's truthiness chain, so the native search resolves in B while Rail's
    # isinstance-str gate read it as ABSENT and fell through to the distinct
    # config workspace A -- a wrong-workspace deny after one router contact on
    # both pinned cores (public main never intercepts). A winning unsupported
    # type must abstain, never fall through. RED before the fix: routed and
    # spawned in A.
    terminal_tool = isolated_core
    if shutil.which("rg") is None:
        pytest.skip("ripgrep unavailable for the native search")
    ws_a = tmp_path / "pathlike-a"
    ws_b = tmp_path / "pathlike-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "m.txt").write_text("MARKER_A\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    _core_workspace_env(monkeypatch, tmp_path, str(ws_a))
    task = "t-pathlike-ov"
    terminal_tool.register_task_env_overrides(
        task, {"cwd": Path(str(ws_b)), "env_type": "local"})
    try:
        # The handler runs BEFORE any native search seeds the live env, so the
        # cold chain is the only state: the present Path override must win
        # (abstain), never fall through to the config base A.
        handler = make_pre_tool_call_handler()
        with fake_router(reply=deny_reply("hit")) as router:
            assert handler(tool_name="search_files",
                           args={"pattern": "MARKER", "path": "."},
                           task_id=task, session_id="s1") is None
        assert router.calls() == []  # present-but-unproven override: abstain
        native = _native_search(terminal_tool, task, "MARKER")
        assert "MARKER_B" in native and "MARKER_A" not in native
    finally:
        terminal_tool.clear_task_env_overrides(task)


def test_native_search_does_not_fall_past_a_present_pathlike_override_on_an_old_core(
    tmp_path, monkeypatch, fake_router, opt_in
):
    # The same no-fall-through contract on the old-core shape: the legacy cold
    # chain honors the truthy Path override, so the unprovable type abstains
    # rather than blocking in the config workspace. RED before the fix: it fell
    # through and blocked in the config workspace after one contact.
    ws_a = tmp_path / "pathlike-old-a"
    ws_b = tmp_path / "pathlike-old-b"
    ws_a.mkdir()
    ws_b.mkdir()
    (ws_a / "m.txt").write_text("MARKER_CFG\n")
    (ws_b / "m.txt").write_text("MARKER_B\n")
    install_fake_core(monkeypatch, env_type="local", overrides={"cwd": Path(str(ws_b))},
                      config_cwd=str(ws_a))
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        assert handler(tool_name="search_files",
                       args={"pattern": "MARKER", "path": "."},
                       task_id="t-oldcore", session_id="s1") is None
    assert router.calls() == []


@pytest.mark.parametrize("falsy", [0, ""])
def test_native_search_falls_past_a_falsy_non_str_override_like_the_core(
    tmp_path, monkeypatch, fake_router, opt_in, falsy
):
    # Control: the core's chain ``overrides.get("cwd") or recorded or config``
    # treats a FALSY override (0, "") as absent, so Rail must fall through to
    # the proven config workspace and route -- not over-abstain. GREEN at both.
    ws_a = tmp_path / "falsy-ws"
    ws_a.mkdir()
    (ws_a / "m.txt").write_text("MARKER_CFG\n")
    install_fake_core(monkeypatch, env_type="local", overrides={"cwd": falsy},
                      config_cwd=str(ws_a))
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("hit")) as router:
        directive = handler(tool_name="search_files",
                            args={"pattern": "MARKER", "path": "."},
                            task_id="t-oldcore", session_id="s1")
    assert directive is not None  # the config workspace is proven: route
    payload = json.loads(router.calls()[0]["stdin"])
    assert payload["cwd"] == str(ws_a)
