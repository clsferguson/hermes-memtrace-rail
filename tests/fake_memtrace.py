#!/usr/bin/env python3
"""Fake memtrace router for tests: same argv/stdin contract, canned replies.

Env knobs:
  MEMTRACE_RAIL_FAKE_REPLY    JSON string printed on stdout (default: allow shape)
  MEMTRACE_RAIL_FAKE_EXIT     exit code (default 0)
  MEMTRACE_RAIL_FAKE_SLEEP    seconds to sleep before replying (default 0)
  MEMTRACE_RAIL_FAKE_CAPTURE  file to append one JSON line per call:
                              {argv, stdin, env} -- env carries only the Rail
                              passthrough keys, so tests can prove inheritance.
"""

import json
import os
import sys
import time

_PASSTHROUGH_ENV_KEYS = (
    "MEMTRACE_RAIL",
    "MEMTRACE_RAW_SEARCH",
    "MEMTRACE_RAIL_TIMEOUT_MS",
    "MEMTRACE_RAIL_MIN_SCORE",
    "MEMTRACE_RAIL_SEARCH_URL",
)


def main() -> int:
    argv = sys.argv[1:]
    stdin_data = sys.stdin.read()
    capture = os.environ.get("MEMTRACE_RAIL_FAKE_CAPTURE")
    if capture:
        record = {
            "argv": argv,
            "stdin": stdin_data,
            "cwd": os.getcwd(),
            "env": {k: os.environ[k] for k in _PASSTHROUGH_ENV_KEYS if k in os.environ},
        }
        with open(capture, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    time.sleep(float(os.environ.get("MEMTRACE_RAIL_FAKE_SLEEP", "0")))
    reply = os.environ.get("MEMTRACE_RAIL_FAKE_REPLY")
    if reply is None:
        reply = json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse"}})
    sys.stdout.write(reply + "\n")
    return int(os.environ.get("MEMTRACE_RAIL_FAKE_EXIT", "0"))


if __name__ == "__main__":
    raise SystemExit(main())
