"""The ``pre_tool_call`` plugin hook (install path A).

Registered via ``ctx.register_hook("pre_tool_call", ...)``. Hermes invokes the
callback with keyword arguments (``tool_name``, ``args``, ``task_id``,
``session_id``, ...); returning ``{"action": "block", "message": ...}`` stops the
call and delivers the message as the tool result, ``None`` proceeds. Every
failure path returns ``None`` (fail open) so a Rail outage never blocks tool
execution -- the host fails closed only past its ``hook_callback_timeout`` cap,
which ``config.client_timeout_s()`` keeps the bounded subprocess call clear of.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

from . import pregate, route_client, translate

logger = logging.getLogger("memtrace_rail")

#: Bound on exception text reaching debug logs (privacy: no unbounded payloads).
_LOG_TEXT_LIMIT = 160


def _brief(exc: BaseException) -> str:
    text = str(exc) or type(exc).__name__
    return text[:_LOG_TEXT_LIMIT]


def _session_cwd(task_id: str) -> str:
    """Recorded cwd of the terminal session (native persistent-shell state), "" if none."""
    if not task_id:
        return ""
    try:
        from tools.terminal_tool import tool_session_cwd

        cwd = tool_session_cwd(task_id)
        if cwd:
            return str(cwd)
    except Exception as exc:  # noqa: BLE001 -- guarded core import, fail open
        logger.debug("memtrace rail: session cwd lookup unavailable (%s)", _brief(exc))
    return ""


def resolve_cwd(args: Any, task_id: str = "") -> str:
    """Trusted cwd for scope resolution, anchored like the native terminal tool.

    - explicit absolute ``workdir``: trusted as given (operator intent);
    - explicit relative ``workdir``: anchored against the session's recorded cwd
      (the persistent shell a relative path resolves in natively); with no
      session record the base is ambiguous, so ``""`` (skip, fail open) -- never
      guessed against the process cwd, which on remote/isolated backends can be
      an unrelated machine directory;
    - no ``workdir``: the session's recorded cwd, else the process cwd (the
      local-backend default; non-local backends are a documented limitation).
    """
    session_cwd = _session_cwd(task_id)
    if isinstance(args, dict):
        workdir = args.get("workdir")
        if isinstance(workdir, str) and workdir.strip():
            workdir = workdir.strip()
            if os.path.isabs(workdir):
                return workdir
            if session_cwd and os.path.isabs(session_cwd):
                return os.path.normpath(os.path.join(session_cwd, workdir))
            return ""
    if session_cwd:
        return session_cwd
    try:
        return os.getcwd()
    except OSError:
        return ""


def make_pre_tool_call_handler() -> Callable[..., dict[str, Any] | None]:
    """Build the Rail pre_tool_call callback (stateless; no retry logic --
    identical-denied-call loops stay bounded by Hermes' native guardrails)."""

    def _pre_tool_call(**kwargs: Any) -> dict[str, Any] | None:
        try:
            tool_name = str(kwargs.get("tool_name") or "")
            args = kwargs.get("args")
            command = args.get("command") if isinstance(args, dict) else None
            if not pregate.should_forward(tool_name, command):
                return None
            cwd = resolve_cwd(args, str(kwargs.get("task_id") or ""))
            if not cwd:
                return None
            payload = translate.build_route_payload(
                command=command,
                cwd=cwd,
                session_id=str(kwargs.get("session_id") or ""),
            )
            outcome = route_client.call_route(payload)
            if outcome.fail_open:
                logger.debug("memtrace rail fail-open: %s", outcome.error)
                return None
            directive = translate.directive_from_decision(outcome.decision)
            if directive is not None:
                logger.debug("memtrace rail block for terminal command")
            return directive
        except Exception as exc:  # noqa: BLE001 -- fail open on any adapter error
            logger.debug("memtrace rail adapter error: %s", _brief(exc))
            return None

    return _pre_tool_call