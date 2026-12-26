"""Pre-gate tests: matrix rows 5 and 7 (narrow forwarding decisions)."""

from __future__ import annotations

from memtrace_rail.pregate import should_forward


def test_plain_discovery_commands_forward():
    assert should_forward("terminal", "rg npm_get_proxy_host")
    assert should_forward("terminal", "grep -rn some_symbol src/")
    assert should_forward("terminal", "find . -name tools.py")
    assert should_forward("terminal", "rg foo --type py")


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
