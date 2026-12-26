"""Narrow pre-gate: decides which terminal commands are forwarded to the router.

The pre-gate is cheap and conservative: it forwards ONLY a plain single discovery
command whose first real token (after leading ``NAME=value`` assignments) is a
known discovery binary, with no compound/shell-operator tokens anywhere and no
write-capable flags. Everything else -- compound, multiline, background, unknown,
wrapped and write-capable forms -- is skipped before any backend contact.
Enforcement classification (indexed root, source, generated/vendor, mode floors,
escape hatches) stays inside Memtrace's router; the adapter adds no policy of its
own beyond this bounded prefilter and uses no broad shell regex.
"""

from __future__ import annotations

import re

#: Hermes tool names the adapter forwards. Everything else gets no directive.
FORWARD_TOOLS = frozenset({"terminal"})

#: Shell constructs that make a command compound, substituting or backgrounded.
#: Any hit skips the command (conservative: a quoted pipe would also skip, which
#: is fine -- the pre-gate only decides *what to forward*, not what enforcement
#: applies to). "&" subsumes "&&"; "|" subsumes "||"; "<(" and ">>" hit "<"/">".
_COMPOUND_TOKENS = ("|", "&", ";", ">", "<", "$(", "`", "(", ")", "\n")

#: Discovery binaries the pre-gate forwards, matched by basename after stripping
#: leading assignments and path qualification ("/usr/bin/rg" -> "rg"). Anything
#: not on this list (unknown operations, wrappers like sudo/env/command/bash) is
#: skipped: unrecognized forms never reach the router.
_DISCOVERY_COMMANDS = frozenset(
    {"rg", "ripgrep", "grep", "egrep", "fgrep", "find", "fd", "ag", "ack"}
)

#: Flags on a discovery command that make it write-capable (bounded list, mostly
#: ``find``): skipped even when the binary itself is a known discovery command.
_SIDE_EFFECT_FLAGS = frozenset(
    {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fls"}
)

#: A leading shell assignment: NAME=value with a valid env-name prefix. Strict
#: (unlike "any token containing '='"), so only real assignments are stripped.
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _basename(token: str) -> str:
    return token.rsplit("/", 1)[-1]


def should_forward(tool_name: object, command: object) -> bool:
    """True only for a plain single discovery command on a forwarded tool."""
    if tool_name not in FORWARD_TOOLS:
        return False
    if not isinstance(command, str):
        return False
    text = command.strip()
    if not text:
        return False
    for token in _COMPOUND_TOKENS:
        if token in text:
            return False
    tokens = text.split()
    index = 0
    # Strip leading assignments (escape-hatch prefixes such as
    # MEMTRACE_RAW_SEARCH=*** keep their semantics: the router still honors them).
    while index < len(tokens) and _ASSIGNMENT_RE.match(tokens[index]):
        index += 1
    if index >= len(tokens):
        return False
    if _basename(tokens[index]) not in _DISCOVERY_COMMANDS:
        return False
    return not any(token in _SIDE_EFFECT_FLAGS for token in tokens[index + 1:])