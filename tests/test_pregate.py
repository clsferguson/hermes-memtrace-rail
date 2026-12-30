"""Pre-gate tests: matrix rows 5 and 7 (narrow forwarding decisions)."""

from __future__ import annotations

import pytest

from memtrace_rail.plugin_hooks import make_pre_tool_call_handler
from memtrace_rail.pregate import should_forward
from tests.conftest import deny_reply


def test_plain_discovery_commands_forward():
    assert should_forward("terminal", "rg npm_get_proxy_host")
    assert should_forward("terminal", "grep -rn some_symbol src/")
    assert should_forward("terminal", "find . -name tools.py")
    assert should_forward("terminal", "rg foo --type py")


@pytest.mark.parametrize(
    "command",
    [
        # Benign read-only variants the gate is intended to forward.
        "rg npm_get_proxy_host",
        "rg foo --type py",
        "rg --files src/",
        "grep -rn some_symbol src/",
        "grep --include=*.py -r sym .",
        "grep -rnE sym src/",  # bundled read-only short cluster
        "find . -name tools.py",
        "find . -name x -print",
        "find . -type f -printf '%p\\n'",  # stdout-only printf is read-only
        "fd -H pattern",
        "ag sym src/",
        "ack sym",
        "MEMTRACE_RAW_SEARCH=allow rg foo",  # escape-hatch assignment prefix
        "/usr/bin/rg foo",  # path-qualified command normalizes to basename
    ],
)
def test_benign_read_only_variants_forward(command):
    assert should_forward("terminal", command), command


@pytest.mark.parametrize(
    "command",
    [
        # find write-capable predicates/actions (incl. attached =value form).
        "find . -delete",
        "find . -exec rm {} +",
        "find . -execdir rm {} +",
        "find . -ok rm {}",
        "find . -okdir rm {}",
        "find . -fprint out.txt",
        "find . -fls out.txt",
        "find . -fprintf out.txt '%p\\n'",
        "find . -exec=rm {}",
        # fd exec family (short and long, incl. bundled cluster).
        "fd -X rm",
        "fd --exec rm",
        "fd --exec-batch rm",
        "fd -Xl rm",
        # rg preprocessor executes a command per file.
        "rg --pre cat foo",
        # Bundled short cluster carrying an exec-capable character.
        "grep -rnX sym",
    ],
)
def test_write_capable_flags_skip(command):
    assert not should_forward("terminal", command), command


def test_non_terminal_tools_never_forward():
    assert not should_forward("read_file", "rg foo")
    assert not should_forward("search_files", "rg foo")
    assert not should_forward("execute_code", "rg foo")
    assert not should_forward("", "rg foo")
    assert not should_forward(None, "rg foo")


def test_compound_commands_skip():
    assert not should_forward("terminal", "rg x && make")
    assert not should_forward("terminal", "rg a; rg b")
    assert not should_forward("terminal", "rg x | head -50")
    assert not should_forward("terminal", "rg x > out.txt")
    assert not should_forward("terminal", "rg x >> out.txt")
    assert not should_forward("terminal", "rg x < in.txt")
    assert not should_forward("terminal", "rg $(whoami)")
    assert not should_forward("terminal", "rg `git rev-parse HEAD`")


def test_side_effect_first_tokens_skip():
    assert not should_forward("terminal", "git commit -m x")
    assert not should_forward("terminal", "rm -rf build")
    assert not should_forward("terminal", "mv a b")
    assert not should_forward("terminal", "cp a b")
    assert not should_forward("terminal", "pytest -q")
    assert not should_forward("terminal", "sudo rg foo")
    assert not should_forward("terminal", "env | sort")
    assert not should_forward("terminal", "python script.py")
    assert not should_forward("terminal", "npm install")
    assert not should_forward("terminal", "docker compose up")


def test_leading_assignment_does_not_hide_command():
    assert should_forward("terminal", "MEMTRACE_RAW_SEARCH=allow rg foo")
    assert not should_forward("terminal", "MEMTRACE_RAW_SEARCH=allow git status")


def test_empty_or_non_string_commands_skip():
    assert not should_forward("terminal", "")
    assert not should_forward("terminal", "   ")
    assert not should_forward("terminal", None)
    assert not should_forward("terminal", 42)


def test_compound_and_ambiguous_forms_never_reach_the_router(fake_router, local_backend):
    # Multiline, single-ampersand background, subshell parens and process substitution
    # are compound/ambiguous: the pre-gate skips them with ZERO backend contact.
    with fake_router(reply=deny_reply("x")) as router:
        handler = make_pre_tool_call_handler()
        for command in (
            "rg foo\nrm -rf build",          # newline compound
            "rg foo &",                       # single-ampersand background
            "(rg foo)",                       # subshell parens
            "rg foo <(bar)",                  # process substitution
            "unknownop foo",                  # unrecognized operation
            "sudo rg foo",                    # wrapper
            "command rg foo",                 # wrapper
            "bash -c 'rg foo'",               # wrapper with quoted payload
            "find . -delete",                 # write-capable find flag
            "find . -exec rm {} +",           # write-capable find flag
            "fd -X rm",                       # write-capable fd exec flag
            "rg --pre cat foo",               # rg preprocessor executes a command
        ):
            assert handler(tool_name="terminal", args={"command": command}, task_id="") is None, command
    assert router.calls() == []


def test_path_qualified_discovery_normalizes_to_basename(fake_router, local_backend):
    with fake_router(reply=deny_reply("x")) as router:
        handler = make_pre_tool_call_handler()
        assert handler(tool_name="terminal", args={"command": "/usr/bin/rg foo"}, task_id="") is not None
    assert len(router.calls()) == 1


def test_read_only_find_still_forwards(fake_router, local_backend):
    with fake_router(reply=deny_reply("x")) as router:
        handler = make_pre_tool_call_handler()
        assert handler(tool_name="terminal", args={"command": "find . -name x -print"}, task_id="") is not None
    assert len(router.calls()) == 1
