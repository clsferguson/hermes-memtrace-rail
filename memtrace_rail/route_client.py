"""Argv-only client for the documented ``memtrace route --hook --host generic`` router.

Invocation rules (injection safety): the memtrace binary is resolved from
``MEMTRACE_RAIL_BIN`` or PATH and called as an argv list -- never ``shell=True``,
never with the payload interpolated into a command string. The Hermes payload
travels as JSON on stdin only. The subprocess inherits the firing agent's
environment unchanged (Rail mode/escape env passthrough). Every failure mode --
missing binary, spawn error, timeout, non-zero exit, unparseable stdout --
returns a fail-open :class:`RouteOutcome` so the tool call proceeds raw.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from . import backend, config


@dataclass(frozen=True)
class RouteOutcome:
    """Result of one router call.

    ``decision`` is the raw ``hookSpecificOutput`` mapping when the router
    replied successfully (it may legitimately carry no ``permissionDecision``,
    which translation treats as allow). ``error`` is set only on a transport
    failure (missing binary, timeout, bad exit, malformed stdout), which the
    caller must treat as fail-open and log, not as a Rail verdict.
    """

    decision: Mapping[str, Any] | None
    error: str | None = None

    @property
    def fail_open(self) -> bool:
        return self.error is not None


def build_argv(*, repo_id: str | None = None) -> list[str]:
    """The documented one-shot router invocation, argv-only."""
    argv = [config.router_bin(), "route", "--hook", "--host", "generic", "--json", "-"]
    if repo_id:
        argv += ["--repo-id", repo_id]
    return argv


def call_route(payload: Mapping[str, Any], *, timeout_s: float | None = None,
               strict_cwd: bool = False) -> RouteOutcome:
    """Send one PreToolUse payload to the router; never raises, always fail-open.

    The router subprocess runs in the payload's trusted attempt ``cwd`` when
    present: Memtrace discovers its data store by walking up from the router
    process cwd, so anchoring there makes store/repo resolution follow where
    the command actually executes instead of the firing worker's cwd (which can
    sit under an unrelated or stale ``.memdb`` and miss every indexed repo).
    An absent/blank/non-directory trusted cwd inherits the process cwd, as
    before (a command that cannot run in its workdir cannot anchor the router
    there either).

    ``strict_cwd`` binds the spawn to the proven base instead: a native-search
    verdict is only meaningful for the workspace the search really runs in, so
    an absent, non-directory or unenterable base abstains with ZERO spawns (a
    fail-open outcome) rather than answering from an inherited firing directory
    -- which would mask the native search's own cwd error for a removed
    workspace (Vera t_2a0fbccd finding 2). The terminal path keeps the documented
    inheritance fallback.
    """
    argv = build_argv(repo_id=config.repo_id_override())
    if timeout_s is None:
        timeout_s = config.client_timeout_s()
    route_cwd = payload.get("cwd") if isinstance(payload, Mapping) else None
    if strict_cwd:
        if not backend.cwd_enterable(route_cwd if isinstance(route_cwd, str) else ""):
            return RouteOutcome(
                None, "native-search base is not enterable at the router spawn; abstaining"
            )
    elif not (isinstance(route_cwd, str) and route_cwd.strip() and os.path.isdir(route_cwd)):
        route_cwd = None
    try:
        proc = subprocess.run(
            argv,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
            cwd=route_cwd,
        )
    except FileNotFoundError:
        return RouteOutcome(None, "memtrace router binary not found; failing open")
    except subprocess.TimeoutExpired:
        return RouteOutcome(None, f"memtrace router timed out after {timeout_s:g}s; failing open")
    except OSError as exc:
        return RouteOutcome(None, f"memtrace router spawn failed ({exc}); failing open")
    if proc.returncode != 0:
        return RouteOutcome(None, f"memtrace router exited {proc.returncode}; failing open")
    try:
        data = json.loads(proc.stdout)
    except (json.JSONDecodeError, TypeError, ValueError):
        return RouteOutcome(None, "memtrace router stdout was not JSON; failing open")
    if not isinstance(data, dict):
        return RouteOutcome(None, "memtrace router stdout was not a JSON object; failing open")
    hook = data.get("hookSpecificOutput")
    if not isinstance(hook, dict):
        return RouteOutcome(None, "memtrace reply had no hookSpecificOutput object; failing open")
    return RouteOutcome(hook)
