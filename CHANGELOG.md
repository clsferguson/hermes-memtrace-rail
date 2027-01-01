# Changelog

All notable changes to this project are documented here.

This project uses calendar versioning `YYYY.MM.NN`: the release year, the
zero-padded release month, and a per-month release serial starting at `00`
and incrementing (`01`, `02`, …) for each further release in that month.

`plugin.yaml`'s `version` is the single source of truth. The newest entry
below must always equal it; `tests/test_versioning.py` enforces that, the
CalVer shape, and monotonic ordering under the same PEP 440 comparator the
installed Hermes runtime uses for plugin update checks.

## [2027.1.0.dev1] - 2027-01-01

## [2026.12.0.dev3] - 2026-12-30

## [2026.12.0.dev2] - 2026-12-30

- Consolidates local backend and command gating, opt-in native search, workspace routing, read-only eligibility proof, and regression tests.
- Development baseline for comprehensive independent review; not a stable promotion.

## [2026.12.0.dev1] - 2026-12-29

Development prerelease for the opt-in dev channel (tag `v2026.12.00-dev.1`,
normalized PEP 440 version `2026.12.0.dev1`).

- Adds the guarded dev-release workflow (`.github/workflows/dev-release.yml`),
  the CalVer release tool (`scripts/release_version.py`) and the channel
  documentation (`docs/release-channels.md`).
- Stable `main` publication semantics are unchanged; `plugin.yaml` stays
  truthfully at `0.1.0` on `main` until a separately approved CalVer stable
  promotion. The dev stamp lives only on the `dev` branch.

## [2026.12.00] - 2026-12-28

First CalVer release. Opt-in Memtrace Rail adapter for Hermes Agent.

- Forwards discovery commands (`rg`/`grep`/`find` and similar) to the
  documented `memtrace route --hook --host generic` router and blocks the raw
  command with Memtrace's `find_symbol`/`get_source_window` result when Rail
  suppresses it (`mode=rail`/`strict`); fails open on miss, outage, timeout and
  malformed output.
- Install path A: Hermes directory plugin (`plugin.yaml`, root `__init__.py`,
  `memtrace_rail/`). Install path B: config-only shell hook at
  `hooks/memtrace-rail.py`. Both opt-in; removing the entry is the opt-out.
- Forwarding scoped to the local backend with argv-semantic read-only command
  flags; router subprocess anchored to the trusted attempt cwd.
- Opt-in native `search_files` coverage (`MEMTRACE_RAIL_NATIVE_SEARCH`):
  forwards the call by synthesizing one shell-quoted `rg` command under the
  existing Bash/tool_input contract; `read_file` deliberately unchanged.
- Cancellation-resistant adapter cleanup during shutdown.
- CI: `ruff check .` and `pytest -q` on push to `main`.

[2026.12.0.dev1]: https://github.com/clsferguson/hermes-memtrace-rail/releases/tag/v2026.12.00-dev.1
[2026.12.00]: https://github.com/clsferguson/hermes-memtrace-rail/releases/tag/v2026.12.00