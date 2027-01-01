#!/usr/bin/env python3
"""Hermes shell-hook entry for the Memtrace Rail adapter (install path B).

Runs in place from a clone of this repository: resolves ``memtrace_rail``
relative to itself, reads the Hermes hook payload on stdin, writes at most one
``{"action": "block", "message": ...}`` directive on stdout, exits 0 otherwise
(fail open). Wire a ``hooks: pre_tool_call:`` config entry at this script with
``matcher: "^(terminal)$"``, ``timeout: 10``, ``fail_closed: false``.
"""

import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from memtrace_rail.shell_hook import main  # noqa: E402 -- standalone hook bootstraps its import path

if __name__ == "__main__":
    raise SystemExit(main())
