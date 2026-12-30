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
import shlex

from . import config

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

#: Write-capable/exec option names, matched with argv semantics rather than
#: substring heuristics: a long option's name (before any ``=value``) must be
#: in this set or start with ``exec`` (fd's ``--exec``/``--exec-batch`` family);
#: ``find`` predicates are single-dash words (``-delete``, ``-fprintf``) and are
#: matched by name for the ``find`` command only; a bundled short cluster
#: (``-rnX``) is write-capable when it contains ``X`` (fd's exec short form --
#: no forwarded discovery binary uses ``-X`` for a read-only option). ``rg
#: --pre`` executes a per-file command, so its name is in the set too.
_WRITE_OPTION_NAMES = frozenset(
    {"delete", "exec", "execdir", "ok", "okdir", "fprint", "fls", "fprintf", "pre"}
)
_WRITE_SHORT_CHARS = frozenset("X")

#: A leading shell assignment: NAME=value with a valid env-name prefix. Strict
#: (unlike "any token containing '='"), so only real assignments are stripped.
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _basename(token: str) -> str:
    return token.rsplit("/", 1)[-1]


def _is_write_capable_option(command: str, token: str) -> bool:
    """Whether one argv token of *command* is a write-capable/exec option.

    Args:
      command: the discovery command's basename (e.g. ``"find"``, ``"fd"``).
      token: a raw command-line token, e.g. ``"-delete"``, ``"--exec=rm"``,
        ``"-rnX"``.
    Returns:
      bool: True when the token makes the command write-capable (skip it).
    """
    if not token.startswith("-") or token == "-":
        return False
    body = token[1:]
    if command == "find":
        # GNU find predicates/tests/actions are single-dash words:
        # -delete, -exec, -fprintf, ... (attached =value forms included).
        return body.split("=", 1)[0] in _WRITE_OPTION_NAMES
    if body.startswith("-"):
        # Long option --name[=value]: known write names and the exec family.
        name = body[1:].split("=", 1)[0]
        return name in _WRITE_OPTION_NAMES or name.startswith("exec")
    # Bundled short-flag cluster -abc...: any exec-capable character skips.
    return any(char in _WRITE_SHORT_CHARS for char in body)


def should_forward(tool_name: object, command: object) -> bool:
    """True only for a plain single discovery command on a forwarded tool.

    Callers additionally gate on backend locality (``backend.is_local_backend``)
    before contacting the router; this prefilter decides the command shape only.
    """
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
    command_name = _basename(tokens[index])
    if command_name not in _DISCOVERY_COMMANDS:
        return False
    return not any(
        _is_write_capable_option(command_name, token) for token in tokens[index + 1:]
    )


#: The native tool the opt-in forwards, mapped onto the documented command
#: contract by synthesis (``tool_name: "Grep"`` is not documented for the
#: generic host, so the adapter never sends it).
NATIVE_SEARCH_TOOL = "search_files"

#: ``search_files`` result-shape knobs that change what the call *returns*
#: rather than what it searches for. Only the default content form is a
#: discovery query the router can answer with symbol context; a file-name
#: search (``target: "files"``) or an aggregated/counting result is a different
#: operation, so it is skipped before any backend contact.
_SEARCH_TARGETS = frozenset({"content"})
_SEARCH_OUTPUT_MODES = frozenset({"content"})


def native_search_command(args: object) -> str | None:
    """Synthesize the single ``rg`` command for a ``search_files`` call.

    Returns ``None`` for every form the adapter will not represent: non-dict
    args, a blank/non-string pattern, a file-name target, or a non-content
    result shape. Bounding/pagination knobs (``limit``, ``offset``, ``context``,
    ``order``) do not change what is searched, so they are ignored rather than
    skipped. Argument roles mirror the stock native search (Vera t_9790620d
    finding 1): the pattern travels in an explicit ``-e`` operand, the glob in
    ``--glob`` and the search path past the ``--`` boundary, so an option-shaped
    literal is always the expression the query means, never a flag. Values are
    shell-quoted, so a metacharacter stays one argv token and can never
    introduce a compound form.
    """
    if not isinstance(args, dict):
        return None
    if args.get("target", "content") not in _SEARCH_TARGETS:
        return None
    if args.get("output_mode", "content") not in _SEARCH_OUTPUT_MODES:
        return None
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern.strip():
        return None
    parts = ["rg", "-e", shlex.quote(pattern)]
    file_glob = args.get("file_glob")
    if isinstance(file_glob, str) and file_glob.strip():
        parts += ["--glob", shlex.quote(file_glob)]
    path = args.get("path")
    if isinstance(path, str) and path.strip():
        parts += ["--", shlex.quote(path)]
    return " ".join(parts)


def forwarded_command(tool_name: object, args: object) -> str | None:
    """The command to forward for one tool call, or ``None`` to pass through.

    Terminal keeps its existing shape gate; ``search_files`` is forwarded only
    when ``config.native_search_enabled()`` opts in and its args synthesize a
    representable content search. Both install paths share this decision so the
    opt-in cannot drift between the plugin hook and the shell hook.
    """
    if tool_name == NATIVE_SEARCH_TOOL:
        if not config.native_search_enabled():
            return None
        return native_search_command(args)
    command = args.get("command") if isinstance(args, dict) else None
    return command if should_forward(tool_name, command) else None