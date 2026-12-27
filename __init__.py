# Ruff file-level exemption, N999 ONLY (invalid-module-name), for this file.
#
# Why: this repository is named hermes-memtrace-rail (name kept per Cory's
# 2026-12-26 decision) and ruff derives a plugin entry point's module name
# from the checkout directory, whose hyphens are not a valid Python name.
# The Hermes directory-plugin layout requires this __init__.py at the repo
# root next to plugin.yaml (hermes_cli.plugins_loader.load_package() raises
# FileNotFoundError without it), so no package layout removes the finding.
# Scope: file-local. N999 is the only code-quality rule exempted here; every
# other rule stays enabled on all files. RUF100 (unused-noqa, a meta rule
# about noqa directives themselves) is listed because in a checkout whose
# directory name is a valid module name N999 never fires and a bare N999
# directive would be flagged as unused; listing it keeps this file lint-clean
# in every checkout name. Unrelated __init__.py files are NOT exempt (unlike
# a per-file-ignores pattern on the bare "__init__.py" basename).
# ruff: noqa: N999, RUF100
"""Hermes plugin entry point for the Memtrace Rail adapter (install path A).

Path A copies ``plugin.yaml``, this ``__init__.py`` and the ``memtrace_rail/``
package into ``~/.hermes/plugins/memtrace-rail/``. Hermes loads a directory
plugin's root ``__init__.py`` as ``hermes_plugins.<slug>`` and calls its
``register(ctx)``; this module re-exports the package entry point so the
installed layout and the shell-hook path (path B) share one implementation.
"""

from __future__ import annotations

try:  # installed layout: memtrace_rail/ is a subdirectory of the plugin dir
    from .memtrace_rail import register
except ImportError:  # repo checkout with the root on sys.path: top-level package
    from memtrace_rail import register

__all__ = ["register"]