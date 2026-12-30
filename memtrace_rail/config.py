"""Environment-driven configuration for the Memtrace Rail adapter.

Every knob is an optional environment variable; nothing here reads or writes
Hermes config beyond one guarded read of ``plugins.hook_callback_timeout`` (the
host's own hook-callback budget), and no Memtrace internals are touched. Env
passthrough is deliberate: ``MEMTRACE_RAIL``, ``MEMTRACE_RAW_SEARCH``,
``MEMTRACE_RAIL_TIMEOUT_MS``, ``MEMTRACE_RAIL_MIN_SCORE`` and
``MEMTRACE_RAIL_SEARCH_URL`` are inherited by the router subprocess unchanged,
so Rail mode and escape-hatch semantics stay the user's.
"""

from __future__ import annotations

import logging
import math
import os
import shutil

_logger = logging.getLogger("memtrace_rail")

#: Default subprocess bound. Deliberately below the 30 s Hermes
#: ``plugins.hook_callback_timeout`` default: a slow router must fail open inside
#: the callback window, never past it (pre_tool_call fails CLOSED at the cap).
DEFAULT_TIMEOUT_S = 5.0
MIN_TIMEOUT_S = 0.1
MAX_TIMEOUT_S = 30.0

#: Hermes' documented default ``plugins.hook_callback_timeout`` (seconds), used
#: when the Hermes core is not importable to read the configured value.
DEFAULT_HOST_BUDGET_S = 30.0
#: Headroom (seconds) kept below the host hook budget for subprocess spawn,
#: JSON handling and cleanup overhead, so the adapter's own timeout fires
#: (fail open) before the host abandons the callback (fail closed).
HOST_HEADROOM_S = 2.0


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
    """Subprocess timeout requested by ``MEMTRACE_RAIL_HOOK_TIMEOUT_S``, clamped.

    Missing, unparseable and non-finite (NaN/inf) values fall back to the default;
    finite values are clamped to [0.1, 30] seconds.
    """
    raw = os.environ.get("MEMTRACE_RAIL_HOOK_TIMEOUT_S", "").strip()
    if not raw:
        return DEFAULT_TIMEOUT_S
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_TIMEOUT_S
    if not math.isfinite(value):
        return DEFAULT_TIMEOUT_S
    return max(MIN_TIMEOUT_S, min(MAX_TIMEOUT_S, value))


def host_hook_budget_s() -> float:
    """The applicable host hook budget: ``plugins.hook_callback_timeout`` when the
    Hermes core is importable, else the documented 30 s default.

    Guarded import, fail-safe: any error (core absent, unreadable config,
    malformed/negative/non-finite value) falls back to the default.
    """
    try:
        from hermes_cli.config import load_config_readonly

        plugins_cfg = (load_config_readonly() or {}).get("plugins")
        if isinstance(plugins_cfg, dict):
            raw = plugins_cfg.get("hook_callback_timeout")
            if raw is not None:
                value = float(raw)
                if math.isfinite(value) and value > 0:
                    return value
    except Exception as exc:  # noqa: BLE001 -- guarded core import, fail safe to default
        _logger.debug("memtrace rail: host hook budget lookup failed (%s); using default", exc)
    return DEFAULT_HOST_BUDGET_S


def client_timeout_s() -> float:
    """The router subprocess timeout actually used: headroom below the host budget.

    ``min(env-clamped timeout, host budget - HOST_HEADROOM_S)``, floored at
    ``MIN_TIMEOUT_S``. A host budget too small for headroom plus floor degrades to
    the floor -- the host's fail-closed-at-cap boundary is then unavoidable and is
    documented, not silently claimed away.
    """
    available = host_hook_budget_s() - HOST_HEADROOM_S
    if available < MIN_TIMEOUT_S:
        return MIN_TIMEOUT_S
    return min(hook_timeout_s(), available)


def repo_id_override() -> str | None:
    """Explicit ``--repo-id`` override; ``None`` lets Memtrace resolve cwd->repo.

    The adapter never guesses a repo or branch: scope resolution stays with
    Memtrace's cwd->index discovery unless the user pins it here.
    """
    value = os.environ.get("MEMTRACE_RAIL_REPO_ID", "").strip()
    return value or None


#: Truthy tokens for the native ``search_files`` opt-in. Anything else (unset,
#: blank, ``0``/``off``/typo) leaves the tool unforwarded: the default is off.
_TRUE_TOKENS = frozenset({"1", "true", "yes", "on"})


def native_search_enabled() -> bool:
    """Whether ``search_files`` calls are forwarded (narrow opt-in, default off).

    ``search_files`` is a coverage gap in the same class as terminal discovery,
    but the documented route contract is command-only, so forwarding it requires
    synthesizing an ``rg`` command (see ``pregate.native_search_command``). The
    opt-in is explicit because that synthesis is an adapter-side mapping, not a
    contract Memtrace documents for a ``Grep``/``Read`` ``tool_name``.
    """
    return os.environ.get("MEMTRACE_RAIL_NATIVE_SEARCH", "").strip().lower() in _TRUE_TOKENS