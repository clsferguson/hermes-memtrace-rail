"""Payload construction and Hermes-directive translation.

Rail's ``SuppressRawWithResult`` maps to a Hermes ``pre_tool_call`` block: the
raw command never executes and the model receives the Memtrace result as the
tool-result error text (Hermes elides block messages at
``DEFAULT_RESULT_SIZE_CHARS`` = 100_000, ample for source windows). Every other
outcome -- allow, miss, observe, nudge, malformed, outage -- maps to no
directive (fail open). The adapter never emits ``approve`` (that escalates to
the human-approval gate, which is not Rail's job) and never ``modify``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: Every Rail block message carries this prefix, so a denial is always
#: distinguishable from an ordinary tool failure (no hacking-mode ambiguity).
BLOCK_PREFIX = "Memtrace Rail:"

GUIDANCE = (
    "Raw search suppressed by Memtrace Rail. Use the symbol context above "
    "(find_symbol result / bounded get_source_window read) instead of retrying "
    "the raw command."
)


def build_route_payload(*, command: str, cwd: str, session_id: str = "") -> dict[str, Any]:
    """Build the documented generic-route PreToolUse payload.

    ``cwd`` is the trusted actual working directory from the hook payload --
    passed through, never guessed. ``tool_name`` is ``"Bash"`` because the
    generic router speaks the Claude-style discovery dialect.
    """
    return {
        "hook_event_name": "PreToolUse",
        "session_id": session_id or "",
        "cwd": cwd,
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }


def directive_from_decision(decision: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Translate one router decision into a Hermes directive, or ``None`` to allow."""
    if not isinstance(decision, Mapping):
        return None
    if decision.get("permissionDecision") != "deny":
        return None
    reason = decision.get("permissionDecisionReason")
    reason = reason.strip() if isinstance(reason, str) else ""
    message = BLOCK_PREFIX
    if reason:
        message += " " + reason
    message += "\n\n" + GUIDANCE
    return {"action": "block", "message": message}
