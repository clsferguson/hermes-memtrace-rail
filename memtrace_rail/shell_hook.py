"""The shell-hook entry point (install path B): stdin JSON -> stdout directive.

Hermes feeds the hook a JSON payload on stdin (``hook_event_name``,
``tool_name``, ``tool_input``, ``cwd``, ``session_id``, ``profile``, ``extra``)
and reads a directive from stdout (``{"action": "block", "message": ...}``);
exit 0 with no directive proceeds. The payload ``cwd`` is the firing process's
cwd (Hermes wire field), used only when no explicit ``workdir`` is given; an
absolute ``workdir`` in ``tool_input`` is trusted as given, a relative one has
no session-cwd base reachable from a hook subprocess and fails open. A native
``search_files`` call always abstains here: the wire carries no per-call
workspace and the parent's live env/session records are invisible to this child,
so the configured cwd cannot be proved to be the effective workspace it searches
in (Vera t_2a0fbccd finding 3). Any failure
exits 0 silently: Rail semantics fail open. The first-use consent prompt per
``(event, command)`` is Hermes' own; this script never approves itself.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, TextIO

from . import backend, pregate, route_client, translate

#: Events this script answers. Anything else gets no directive.
_ANSWERED_EVENTS = frozenset({"pre_tool_call", ""})


def _resolve_cwd(payload: dict[str, Any], tool_name: str = "") -> str:
    """Trusted cwd for the call, anchored like the plugin path (no guessing)."""
    if tool_name == pregate.NATIVE_SEARCH_TOOL:
        # Vera t_2a0fbccd finding 3: a native search runs in the PARENT's
        # effective workspace -- its live terminal env cwd after a ``cd``, else
        # the cold chain (cwd override -> session record -> config cwd). This
        # child is a fresh process: the parent's in-memory records are
        # invisible here and the wire carries no per-call workspace field (its
        # ``cwd`` is the firing process's directory, an unrelated workspace on a
        # multi-directory host -- Vera t_5822103d finding 2). The configured
        # cwd is therefore NOT provably the effective one, so the call abstains
        # (no directive, no router contact) instead of anchoring a deny to a
        # workspace the native search never used. Terminal commands keep their
        # documented workdir/payload-cwd anchoring.
        return ""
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
        command = pregate.forwarded_command(tool_name, tool_input)
        if command is None:
            return None
        # Locality gate. This hook runs in a fresh child process, so it cannot
        # see the parent's in-memory task-override registry: a task-bound
        # ``device``/``ssh`` backend is invisible here and resolves as the
        # configured local backend, routing a device-bound call as local (Vera
        # t_5822103d finding 1). The wire carries no authoritative backend
        # field, so a task-bound call abstains -- locality cannot be proven in
        # the child. Only the unbound case resolves authoritatively through the
        # core (the configured backend); an unresolvable core yields "" (unknown)
        # -> conservative pass-through.
        extra = payload.get("extra")
        task_id = str((extra.get("task_id") if isinstance(extra, dict) else "") or "")
        if task_id or not backend.is_local_backend(task_id):
            return None
        cwd = _resolve_cwd(payload, tool_name)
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
