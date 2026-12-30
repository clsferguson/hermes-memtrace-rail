"""Terminal backend locality resolution through the installed Hermes core.

Rail forwards a discovery command to the Memtrace router only when the
terminal backend is demonstrably the local one: the router resolves its
index store from the attempt cwd on THIS machine, so a docker/ssh/modal/
device backend -- or an unresolvable Hermes core -- must pass through
without a local graph lookup (conservative fail-open).

The resolver mirrors the core's own backend resolution
(``terminal_tool._plan_execution``): the configured backend from
``_get_env_config()``, overridden by a task's bound ``env_type`` override
(``device``, or ``ssh`` with a bound host) via ``resolve_task_overrides``
and ``task_env_type``. Every core symbol is reached through one guarded
import; any failure yields ``""`` (unknown), which the gates treat as
non-local.
"""

from __future__ import annotations

import os

#: Backend env types that are demonstrably local to the machine running Rail.
LOCAL_BACKEND_ENV_TYPES = frozenset({"local"})


def cwd_enterable(path: str) -> bool:
    """True when *path* names a directory this process can actually enter -- the
    core's ``terminal_backends.local._cwd_usable`` contract (``isdir`` AND
    executable; ``isdir`` alone passes ``/root`` for a non-root user).

    Both native-search paths gate their resolved base with this: an unenterable
    base makes the native search report its own error, and Rail must abstain
    rather than emit a deny from an unrelated fallback spawn (Vera t_7d60d312
    finding 2).
    """
    return bool(path) and os.path.isdir(path) and os.access(path, os.X_OK)


def backend_env_type(task_id: str) -> str:
    """The terminal backend env type a task runs on, or ``""`` when unknown."""
    try:
        from tools import terminal_tool

        config = terminal_tool._get_env_config()
        overrides = terminal_tool.resolve_task_overrides(task_id or "")
        return str(terminal_tool.task_env_type(config, overrides))
    except Exception:  # noqa: BLE001 -- guarded core import, fail open to unknown
        return ""


def is_local_backend(task_id: str) -> bool:
    """True only for a demonstrably local backend; unknown/non-local is False."""
    return backend_env_type(task_id) in LOCAL_BACKEND_ENV_TYPES