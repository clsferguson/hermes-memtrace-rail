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