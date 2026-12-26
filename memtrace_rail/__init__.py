"""Opt-in Memtrace Rail adapter for Hermes Agent (plugin entry point).

Install path A: copy this repository's ``plugin.yaml``, root ``__init__.py``
and ``memtrace_rail/`` package into ``~/.hermes/plugins/memtrace-rail/`` (a
Hermes directory plugin must ship the root ``__init__.py`` exporting
``register(ctx)``; it re-exports this package's entry point). Install path B
(config-only): point a ``hooks: pre_tool_call:`` entry at
``hooks/memtrace-rail.py``. Both are opt-in; removing the entry/plugin is the
complete opt-out. Memtrace itself never auto-discovers this adapter
(``memtrace rail enable`` reports Hermes as skipped: "pre_tool_call adapter
not wired yet").
"""

from __future__ import annotations


def register(ctx) -> None:
    """Hermes plugin entry point: register the pre_tool_call Rail hook."""
    from .plugin_hooks import make_pre_tool_call_handler

    ctx.register_hook("pre_tool_call", make_pre_tool_call_handler())


__all__ = ["register"]
