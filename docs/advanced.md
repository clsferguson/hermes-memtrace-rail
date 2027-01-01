# Advanced configuration and compatibility

The [README](../README.md) covers the recommended Hermes plugin installation. This page contains the details needed for nonstandard hosts, configuration, and debugging.

## Routing and coverage

The in-process plugin registers a `pre_tool_call` hook. It forwards eligible discovery commands through Memtrace's documented `memtrace route --hook --host generic` interface. Memtrace decides the mode, indexed repository ownership, exclusions, relevance, and whether a useful result can replace the raw search.

Only single discovery commands are considered. Pipes, compound commands, redirects, shell wrappers, write-capable forms such as `find -delete`, and unrelated commands are skipped. A denial without a usable result is not substituted.

Optional `MEMTRACE_RAIL_NATIVE_SEARCH=1` covers plain native `search_files` content searches. It is mapped to a safely quoted `rg` command using the native pattern, glob and path. Filename, count and files-only output are intentionally not mapped. The hook requires evidence of the effective local workspace and abstains when the host API, backend, working directory or path identity is ambiguous. It does not mutate Hermes terminal lifecycle state while checking eligibility.

Neither direct file reads nor Nudge-mode result enrichment is handled. The adapter does not force indexing, change the global Rail mode, or add retries.

## Modes and fallback

Memtrace's own configuration is respected. `MEMTRACE_RAIL=off` bypasses routing decisions; `observe` and `nudge` leave the raw command available. Only a usable suppression result in Rail or Strict mode is delivered in place of the original search.

Misses, missing executable, timeout, subprocess errors, invalid responses and unavailable Memtrace owners fall back to the original command. This is not a sandbox or a substitute for Hermes permissions.

The adapter's default subprocess budget is 5 seconds, configurable with `MEMTRACE_RAIL_HOOK_TIMEOUT_S` (0.1–30 seconds). The in-process hook reserves 2 seconds below Hermes's callback timeout when possible. Leave sufficient headroom: an unusually small host timeout can still fail closed before the adapter can return.

Memtrace's own query timeout, relevance threshold, daemon URL, and escape settings are inherited unchanged. Its documented raw-search escape hatch is `MEMTRACE_RAW_SEARCH=allow` or the literal token `raw-search-ok`. See the [official Rail reference](https://www.memtrace.io/docs/cli/rail) for exact mode and escape semantics.

Worktree indexing and repository resolution are managed by Memtrace. A missing overlay does not establish an empty graph, and the plugin never automatically reindexes a worktree or a parent directory. Set `MEMTRACE_RAIL_REPO_ID` deliberately if automatic repository resolution is ambiguous.

## Manual directory plugin installation

If you need a manual install rather than Hermes's Git-based plugin manager, place `plugin.yaml`, the root `__init__.py` and the `memtrace_rail/` package in `~/.hermes/plugins/memtrace-rail/` (or the desired profile's plugin directory). Enable `memtrace-rail` in Hermes and reload if necessary. The root entry point must be beside the manifest for Hermes's directory loader.

## Alternative: standalone shell hook

The in-process plugin is preferred. If you need a config-only integration, clone the repository and add the following to Hermes's configuration:

```yaml
hooks:
  pre_tool_call:
    - command: python3 /path/to/hermes-memtrace-rail/hooks/memtrace-rail.py
      matcher: "^(terminal)$"
      timeout: 10
      fail_closed: false
```

Approve the hook through Hermes's normal first-use consent process. The timeout shown leaves space for the default 5-second router budget. Do not enable both integration paths for the same tool.

The shell hook runs in a separate process and lacks access to the parent agent's in-memory session/workspace records. It therefore abstains on native `search_files` and unproven task-bound terminal calls rather than guessing the workspace. The in-process plugin has broader coverage.

Remove the hook entry to disable this installation.

## Compatibility and contributor checks

The implementation has been tested on Memtrace 1.2.24 and Hermes Agent's directory-plugin and shell-hook contracts, including compatibility with older native-search host lookup shapes. Later Memtrace features such as `MEMTRACE_HARNESS` and `MEMTRACE_BRIEF` were not verified on 1.2.24. Native search is opt-in and unsupported host shapes pass through.

The adapter does not write its own telemetry by default; Memtrace's separate telemetry settings still apply.

For local development, install the release-only dependencies and test tools, and make sure ripgrep is available:

```bash
pip install pytest ruff pyyaml packaging -r requirements-release.txt
ruff check .
pytest -q
```

The test suite uses an isolated fake router; the real Hermes loader tests additionally exercise plugin discovery, registration and hook dispatch when a compatible Hermes core is installed. Release tooling and its Markdown parser are not plugin runtime dependencies.

See [release channels and versioning](release-channels.md) for the stable and dev workflow, version metadata, artifact verification and rollback procedure.
