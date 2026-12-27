# Ruff file-level exemption, N999 ONLY (invalid-module-name), for this file.
#
# Why: this repository is named hermes-memtrace-rail (name kept per Cory's
# 2026-12-26 decision) and ruff derives this package entry point's module
# name from the hyphenated checkout directory it ships in (Path A installs
# plugin.yaml, the root __init__.py and this package together), which is not
# a valid Python module name. The package name memtrace_rail itself is valid.
# Scope: file-local. N999 is the only code-quality rule exempted here; every
# other rule stays enabled on all files. RUF100 (unused-noqa, a meta rule
# about noqa directives themselves) is listed because in a checkout whose
# directory name is a valid module name N999 never fires and a bare N999
# directive would be flagged as unused; listing it keeps this file lint-clean
# in every checkout name. Unrelated __init__.py files are NOT exempt (unlike
# a per-file-ignores pattern on the bare "__init__.py" basename).
# ruff: noqa: N999, RUF100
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
