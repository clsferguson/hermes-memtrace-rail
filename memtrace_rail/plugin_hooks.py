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
from collections.abc import Callable
from typing import Any

from . import backend, pregate, route_client, translate
from .workspace import _brief, native_search_cwd, resolve_cwd

logger = logging.getLogger("memtrace_rail")


def make_pre_tool_call_handler() -> Callable[..., dict[str, Any] | None]:
    """Build the Rail pre_tool_call callback (stateless; no retry logic --
    identical-denied-call loops stay bounded by Hermes' native guardrails)."""

    def _pre_tool_call(**kwargs: Any) -> dict[str, Any] | None:
        try:
            tool_name = str(kwargs.get("tool_name") or "")
            args = kwargs.get("args")
            command = pregate.forwarded_command(tool_name, args)
            if command is None:
                return None
            # Locality gate: the router resolves its index store from the attempt
            # cwd on THIS machine, so only a demonstrably local backend is
            # forwarded; unknown/non-local passes through without a graph lookup.
            task_id = str(kwargs.get("task_id") or "")
            # The core normalizes the callback's supported empty task value to
            # "default" (``_get_file_ops``: ``task_id or "default"``); the
            # native-search branch resolves locality, live, override and session
            # state under that SAME identity, so an empty task id reads the
            # default-task record the native search really uses (Vera t_37a220f9
            # finding 3). The terminal route keeps its inherited anchoring.
            raw_task = task_id or "default"
            if not backend.is_local_backend(raw_task):
                return None
            # A native search anchors to the Hermes trusted base (the effective
            # workspace the search really runs in), never the adapter process
            # cwd; the terminal path keeps its inherited
            # workdir/session/process anchoring.
            is_native_search = tool_name == pregate.NATIVE_SEARCH_TOOL
            cwd = (
                native_search_cwd(raw_task)
                if is_native_search
                else resolve_cwd(args, task_id)
            )
            if not cwd:
                return None
            payload = translate.build_route_payload(
                command=command,
                cwd=cwd,
                session_id=str(kwargs.get("session_id") or ""),
            )
            # One contract with the spawn: a native search answers only from its
            # proven base. If that base is gone or unenterable by the time the
            # client spawns, abstain (fail open) rather than emitting a deny from
            # an unrelated fallback directory -- the native search reports its own
            # cwd error there (Vera t_2a0fbccd finding 2).
            outcome = route_client.call_route(payload, strict_cwd=is_native_search)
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