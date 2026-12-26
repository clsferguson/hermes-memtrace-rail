"""Environment-driven configuration for the Memtrace Rail adapter.

Every knob is an optional environment variable; nothing here reads or writes
Hermes config, and no Memtrace internals are touched. Env passthrough is
deliberate: ``MEMTRACE_RAIL``, ``MEMTRACE_RAW_SEARCH``,
``MEMTRACE_RAIL_TIMEOUT_MS``, ``MEMTRACE_RAIL_MIN_SCORE`` and
``MEMTRACE_RAIL_SEARCH_URL`` are inherited by the router subprocess unchanged,
so Rail mode and escape-hatch semantics stay the user's.
"""

from __future__ import annotations

import os
import shutil

#: Default subprocess bound. Deliberately below the 30 s Hermes
#: ``plugins.hook_callback_timeout`` cap: a slow router must fail open inside
#: the callback window, never past it (pre_tool_call fails CLOSED at the cap).
DEFAULT_TIMEOUT_S = 5.0
MIN_TIMEOUT_S = 0.1
MAX_TIMEOUT_S = 30.0


def router_bin() -> str:
    """Resolve the memtrace CLI: explicit override, else PATH lookup.

    No hardcoded private path is baked in; ``MEMTRACE_RAIL_BIN`` is the only
    override, and an unresolved name simply fails open at call time.
    """
    override = os.environ.get("MEMTRACE_RAIL_BIN", "").strip()
    if override:
        return override
    return shutil.which("memtrace") or "memtrace"


def hook_timeout_s() -> float:
    """Subprocess timeout for the router call, clamped to [0.1, 30] seconds."""
    raw = os.environ.get("MEMTRACE_RAIL_HOOK_TIMEOUT_S", "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TIMEOUT_S
    return max(MIN_TIMEOUT_S, min(MAX_TIMEOUT_S, value))


def repo_id_override() -> str | None:
    """Explicit ``--repo-id`` override; ``None`` lets Memtrace resolve cwd->repo.

    The adapter never guesses a repo or branch: scope resolution stays with
    Memtrace's cwd->index discovery unless the user pins it here.
    """
    value = os.environ.get("MEMTRACE_RAIL_REPO_ID", "").strip()
    return value or None
