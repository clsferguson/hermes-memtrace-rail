"""The shell-hook entry point (install path B): stdin JSON -> stdout directive.

Hermes feeds the hook a JSON payload on stdin (``hook_event_name``,
``tool_name``, ``tool_input``, ``cwd``, ``session_id``, ``profile``, ``extra``)
and reads a directive from stdout (``{"action": "block", "message": ...}``);
exit 0 with no directive proceeds. The payload ``cwd`` is the firing process's
cwd (Hermes wire field), used only when no explicit ``workdir`` is given; an
absolute ``workdir`` in ``tool_input`` is trusted as given, a relative one has
no session-cwd base reachable from a hook subprocess and fails open. Any failure
exits 0 silently: Rail semantics fail open. The first-use consent prompt per
``(event, command)`` is Hermes' own; this script never approves itself.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, TextIO

from . import pregate, route_client, translate

#: Events this script answers. Anything else gets no directive.
_ANSWERED_EVENTS = frozenset({"pre_tool_call", ""})


def _resolve_cwd(payload: dict[str, Any]) -> str:
    """Trusted cwd for the call, anchored like the plugin path (no guessing)."""
    tool_input = payload.get("tool_input")
    workdir = tool_input.get("workdir") if isinstance(tool_input, dict) else None
    if isinstance(workdir, str) and workdir.strip():
        workdir = workdir.strip()
        if not os.path.isabs(workdir):
            # Relative with no reachable session-cwd record: ambiguous base.
            return ""
        return workdir
    cwd = payload.get("cwd")
    return cwd if isinstance(cwd, str) and cwd.strip() else ""


def run(stdin: TextIO) -> dict[str, Any] | None:
    """Read one hook payload, return a directive dict or ``None`` (fail open)."""
    try:
        payload = json.loads(stdin.read())
        if not isinstance(payload, dict):
            return None
        event = str(payload.get("hook_event_name") or "")
        if event not in _ANSWERED_EVENTS:
            return None
        tool_name = str(payload.get("tool_name") or "")
        tool_input = payload.get("tool_input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if not pregate.should_forward(tool_name, command):
            return None
        cwd = _resolve_cwd(payload)
        if not cwd:
            return None
        route_payload = translate.build_route_payload(
            command=command,
            cwd=cwd,
            session_id=str(payload.get("session_id") or ""),
        )
        outcome = route_client.call_route(route_payload)
        if outcome.fail_open:
            return None
        return translate.directive_from_decision(outcome.decision)
    except Exception:  # noqa: BLE001 -- fail open on any adapter error
        return None


def main() -> int:
    directive = run(sys.stdin)
    if directive is not None:
        sys.stdout.write(json.dumps(directive, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
