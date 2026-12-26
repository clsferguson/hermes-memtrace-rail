# hermes-memtrace-rail

Opt-in [Memtrace Rail](https://www.memtrace.io/docs/cli/rail) adapter for
[Hermes Agent](https://hermes-agent.nousresearch.com/docs). When your Memtrace
owner runs in `rail`/`strict` mode, this adapter forwards terminal discovery
commands (`rg`, `grep`, `find`, ...) to the documented
`memtrace route --hook --host generic` router. When Rail suppresses the raw
search (`SuppressRawWithResult`), the adapter blocks the tool call and delivers
Memtrace's `find_symbol`/`get_source_window` result to the model as the tool
result, so the raw search never runs.

Every other outcome — allow, miss, observe, nudge, daemon outage, timeout,
malformed output — **fails open**: the tool call proceeds raw, exactly as
Memtrace's documented fail-open semantics intend.

## What this is NOT

- **Not a Memtrace fork or bundle.** Memtrace is proprietary; this repo is
  original adapter code (MIT) that calls the public Memtrace CLI only. No
  Memtrace source is vendored, reverse-engineered, or patched. No official
  affiliation with the Memtrace project.
- **Not auto-discovered.** `memtrace rail enable` reports Hermes as skipped
  ("pre_tool_call adapter not wired yet"); this adapter registers the hook
  itself, and only when you install it.
- **Not a policy engine.** The pre-gate decides only *what to forward*
  (single, non-compound, non-side-effect terminal commands). Enforcement
  classification — indexed root, generated/vendor, mode floors, escape hatches
  — stays inside Memtrace's router. The adapter adds no mode, no retries, and
  no state of its own.
- **Not full read coverage.** Direct reads are *not* fully intercepted:
  `cat /etc/os-release`-style reads are allowed through (live evidence).
  Explicit bounded reads stay native: `read_file` with `offset`/`limit`, and
  `get_source_window` via the Memtrace MCP when it is healthy.

## Install (both paths opt-in)

### Path A — Hermes plugin (recommended)

1. Copy `plugin.yaml` and the `memtrace_rail/` package into
   `~/.hermes/plugins/memtrace-rail/`.
2. Enable plugins in your Hermes config (`plugins.enabled`).
3. Restart/reload Hermes per your usual plugin workflow.

The plugin registers a single `pre_tool_call` hook. It never emits `approve`
(no human-gate escalation) and never `modify`.

### Path B — shell hook (config-only)

Point a `hooks:` config entry at `hooks/memtrace-rail.py` (runs in place from a
clone; no installation step):

```yaml
hooks:
  pre_tool_call:
    - command: python3 /path/to/hermes-memtrace-rail/hooks/memtrace-rail.py
      matcher: "^(terminal)$"
      timeout: 10
      fail_closed: false
```

Hermes prompts first-use consent per `(event, command)`; unapproved hooks are
skipped, not silently approved.

### Disable / opt out

Remove the plugin directory (path A) or the `hooks:` entry (path B). Nothing
else changes; `memtrace rail` state is untouched.

## Environment variables

| Variable | Effect |
|---|---|
| `MEMTRACE_RAIL_BIN` | memtrace CLI path (default: `memtrace` on PATH) |
| `MEMTRACE_RAIL_HOOK_TIMEOUT_S` | router subprocess timeout (default 5 s, clamped 0.1–30 s) |
| `MEMTRACE_RAIL_REPO_ID` | explicit `--repo-id` override (unset: Memtrace resolves cwd→repo) |

Rail's own variables are inherited unchanged by the router subprocess, so
mode and escape semantics stay yours: `MEMTRACE_RAIL`
(`off|observe|nudge|rail|strict`), `MEMTRACE_RAW_SEARCH=*** and the
`raw-search-ok` token force raw search through, `MEMTRACE_RAIL_TIMEOUT_MS`
(default 500 ms, clamped 1–5000) bounds Memtrace's own query,
`MEMTRACE_RAIL_MIN_SCORE` overrides the mode floor, `MEMTRACE_RAIL_SEARCH_URL`
points at a specific daemon.

## Compatibility (verified)

- Hermes Agent v1.1.0 (local `064c0c9df2`) — `pre_tool_call` plugin hook and
  shell-hook wire contract as documented in the installed docs mirror.
- Memtrace 1.2.24 — `route --hook --host generic --json -` live-tested against
  the shared-workspace owner: exact-symbol deny with `find_symbol` result,
  miss/escape/`cat` allow shapes, daemon-down `additionalContext` shape.
- The hosted docs describe ≥1.2.26 features (`MEMTRACE_HARNESS`,
  `MEMTRACE_BRIEF`); those env knobs are unverified on 1.2.24.

## Failure semantics

- Missing binary, spawn error, timeout, non-zero exit, unparseable stdout →
  no directive, tool runs raw (fail open), warning logged at debug level.
- Block messages are prefixed `Memtrace Rail:` and carry the instruction to
  use the provided symbol context instead of retrying the raw command; Hermes
  elides block messages at 100,000 chars (ample for source windows) and counts
  identical-denied retries natively (steer at 2, hard-stop at 5 with
  `hard_stop_enabled`), so workaround loops stay bounded without adapter state.
- The plugin path stays well below Hermes' 30 s `hook_callback_timeout` cap
  (subprocess bound 5 s), so the fail-closed-at-cap path is not reached in
  practice.

## Limitations

- Nudge-mode `InjectContext` alongside the raw run is not surfaced by this
  adapter (it maps rail suppression only); post-execution enrichment via
  `transform_tool_result` is a possible later addition.
- Worktree overlays: a worktree cwd inside the indexed shared workspace passes
  Memtrace's owned-surface gate, but overlay context is unavailable until the
  graph refreshes — a worktree-cwd verdict is authoritative only when Memtrace
  classifies it; the adapter never forces a reindex.
- The Memtrace MCP `get_source_window` tool was parked (unregistered) during
  design verification; MCP-side live verification is a limitation, not a
  blocker for this adapter.
- No telemetry is written by default; if enabled later, adapter logs carry no
  source bodies and no credentials.

## Tests

```bash
pip install pytest ruff pyyaml
ruff check .
pytest -q
```

The suite runs entirely against a fake router (`tests/fake_memtrace.py`,
selected via `MEMTRACE_RAIL_BIN`) — no daemon required. Coverage maps to the
design's 13-row matrix: exact deny-with-result block, allow/no-hit, outage,
non-repo read, worktree-cwd scoping, compound/side-effect skip, escape-hatch
and retry bounds, malformed replies, timeout, injection safety, opt-out, and
privacy (no source bodies in captured payloads beyond the command itself).

## License

MIT (original adapter code). See `LICENSE` — Memtrace is an independent
proprietary dependency called via its public CLI; no official affiliation.
