"""The ``pre_tool_call`` plugin hook (install path A).

Registered via ``ctx.register_hook("pre_tool_call", ...)``. Hermes invokes the
callback with keyword arguments (``tool_name``, ``args``, ``task_id``,
``session_id``, ...); returning ``{"action": "block", "message": ...}`` stops
the call and delivers the message as the tool result, ``None`` proceeds. Every
failure path returns ``None`` (fail open) so a Rail outage never blocks tool
execution -- Hermes fails closed only past the 30 s ``hook_callback_timeout``
cap, which the bounded subprocess call stays well clear of.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from typing import Any

from . import pregate, route_client, translate

logger = logging.getLogger("memtrace_rail")


def resolve_cwd(args: Any, task_id: str = "") -> str:
    """Trusted cwd for scope resolution: explicit ``workdir`` arg, else the
    terminal session's recorded cwd, else the process cwd. Never guessed.

    The ``tools.terminal_tool`` import is guarded so the adapter degrades to
    the process cwd on any core where that module is unavailable.
    """
    if isinstance(args, dict):
        workdir = args.get("workdir")
        if isinstance(workdir, str) and workdir.strip():
            return workdir.strip()
    if task_id:
        try:
            from tools.terminal_tool import tool_session_cwd

            cwd = tool_session_cwd(task_id)
            if cwd:
                return str(cwd)
        except Exception as exc:  # noqa: BLE001 -- guarded core import, fail open
            logger.debug("memtrace rail: session cwd lookup unavailable (%s)", exc)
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
            logger.debug("memtrace rail adapter error: %s", exc)
            return None

    return _pre_tool_call
