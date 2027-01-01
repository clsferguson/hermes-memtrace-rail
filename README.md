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
- **Not a policy engine.** The pre-gate decides only *what to forward*: a
  single, non-compound terminal command whose first real token is a known
  discovery binary (`rg`/`grep`/`find` and close relatives, path-qualified
  forms normalized to their basename). Compound (pipes, `&&`, redirects,
  newlines, background `&`, subshell parens), unknown, wrapper-invoked
  (`sudo`, `env`, `bash -c`, ...) and write-capable forms (`find -delete`,
  `-exec`) are skipped before any backend contact. Enforcement classification
  — indexed root, generated/vendor, mode floors, escape hatches — stays inside
  Memtrace's router. The adapter adds no mode, no retries, and no state of its
  own.
- **Not full read coverage.** Direct reads are *not* fully intercepted:
  `cat /etc/os-release`-style reads are allowed through (live evidence).
  Explicit bounded reads stay native: `read_file` with `offset`/`limit`, and
  `get_source_window` via the Memtrace MCP when it is healthy.

## Native `search_files` coverage (opt-in)

`search_files` is a coverage gap in the same class as terminal discovery, but
the documented route contract is command-only: Memtrace documents `Bash`-style
`tool_input.command` for `--host generic` and does not pin enforcement for a
`Grep`/`Read` `tool_name`. Rather than send an undocumented dialect, set
`MEMTRACE_RAIL_NATIVE_SEARCH=*** and the adapter synthesizes a single `rg`
command from the tool args and forwards it under the existing verified contract:

- only a plain content search (`target: "content"`, `output_mode: "content"`)
  with a non-blank string `pattern` is forwarded; the argument roles mirror the
  stock native search — the pattern travels in an explicit `-e` operand,
  `file_glob` in `--glob` and `path` past the `--` boundary, all shell-quoted so
  a metacharacter or option-shaped literal stays one argv token, is always the
  expression the query means, and can never introduce a compound form;
- file-name searches (`target: "files"`) and aggregate result shapes
  (`output_mode: "count"`/`"files_only"`) are skipped before any backend
  contact; `limit`/`offset`/`context`/`order` bound the result, not the query,
  so they are ignored;
- every other Rail guarantee is unchanged and shared with the terminal path:
  opt-in only, local-backend locality gate, cwd anchoring, `MEMTRACE_RAW_SEARCH`
  escape, and fail-open on miss/error/timeout/outage. A Rail `deny` blocks the
  `search_files` call and delivers the symbol context as the tool result.

`read_file` stays unintercepted by design (bounded reads are native; see
above). Path B accepts the same widened hook `matcher`
(`"^(terminal|search_files)$"`), but a native `search_files` call abstains there:
the hook child cannot prove the workspace the search really runs in (see
Limitations), so Path B's native-search coverage requires Path A.

## Install (both paths opt-in)

### Path A — Hermes plugin (recommended)

1. Copy `plugin.yaml`, `__init__.py` and the `memtrace_rail/` package into
   `~/.hermes/plugins/memtrace-rail/`. A Hermes directory plugin must ship a
   root `__init__.py` exporting `register(ctx)` beside its `plugin.yaml`; the
   root entry point re-exports the package's register so both install paths
   share one implementation.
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
| `MEMTRACE_RAIL_HOOK_TIMEOUT_S` | router subprocess timeout (default 5 s, clamped 0.1–30 s, then kept below the host hook budget — see Failure semantics) |
| `MEMTRACE_RAIL_REPO_ID` | explicit `--repo-id` override (unset: Memtrace resolves cwd→repo) |
| `MEMTRACE_RAIL_NATIVE_SEARCH` | opt-in (`1`/`true`/`yes`/`on`): also forward the native `search_files` tool (default off — see Native `search_files` coverage) |

Rail's own variables are inherited unchanged by the router subprocess, so
mode and escape semantics stay yours: `MEMTRACE_RAIL`
(`off|observe|nudge|rail|strict`), `MEMTRACE_RAW_SEARCH=*** and the
`raw-search-ok` token force raw search through, `MEMTRACE_RAIL_TIMEOUT_MS`
(default 500 ms, clamped 1–5000) bounds Memtrace's own query,
`MEMTRACE_RAIL_MIN_SCORE` overrides the mode floor, `MEMTRACE_RAIL_SEARCH_URL`
points at a specific daemon.

## Compatibility (verified)

- Hermes Agent core (installed canary `1cf21b4e6371`, v1.1.1+80) — the
  `pre_tool_call` plugin-hook contract (directory-plugin `__init__.py` +
  `register(ctx)`, hook kwargs, block/approve precedence, fail-closed-at-cap
  timeout) and the shell-hook stdin/stdout wire contract, re-verified against
  the installed core; the real-loader smoke test exercises discovery, load,
  registration and dispatch end to end.
- Memtrace 1.2.24 — `route --hook --host generic --json -` live-tested against
  the shared-workspace owner: exact-symbol deny with `find_symbol` result,
  miss/escape/`cat` allow shapes, daemon-down `additionalContext` shape.
- The hosted docs describe ≥1.2.26 features (`MEMTRACE_HARNESS`,
  `MEMTRACE_BRIEF`); those env knobs are unverified on 1.2.24.

## Failure semantics

- Missing binary, spawn error, timeout, non-zero exit, unparseable stdout →
  no directive, tool runs raw (fail open), warning logged at debug level.
- A Rail `deny` blocks only when it carries a usable result
  (`permissionDecisionReason` with the find_symbol/get_source_window text —
  the documented enforced shape). A deny with a missing, blank or non-string
  reason has no substitution to deliver, so it also fails open rather than
  blocking with a phantom "use the symbol context" message.
- Block messages are prefixed `Memtrace Rail:` and carry the instruction to
  use the provided symbol context instead of retrying the raw command; Hermes
  elides block messages at 100,000 chars (ample for source windows) and counts
  identical-denied retries natively (steer at 2, hard-stop at 5 with
  `hard_stop_enabled`), so workaround loops stay bounded without adapter state.
- **Timeout headroom (plugin path).** Hermes' `pre_tool_call` callbacks fail
  CLOSED at `plugins.hook_callback_timeout` (default 30 s; configurable). The
  adapter reads that budget when the Hermes core is importable (else assumes
  the 30 s default) and keeps the router subprocess strictly below it with a
  2 s headroom for spawn/JSON/cleanup overhead, so a slow router fails open
  inside the callback window. This is not an unconditional guarantee: a host
  budget smaller than headroom plus the 0.1 s floor can still reach the
  fail-closed-at-cap path — a documented boundary, not something the adapter
  can absorb.
- **Timeout boundary (shell-hook path).** Hermes' per-hook `timeout` config
  bounds the script; keep it above `MEMTRACE_RAIL_HOOK_TIMEOUT_S` (the example
  above uses 10 s against a 5 s default). With `fail_closed: false`, a hook
  timeout fails open; a fail-closed hook entry would block instead.

## Limitations

- Nudge-mode `InjectContext` alongside the raw run is not surfaced by this
  adapter (it maps rail suppression only); post-execution enrichment via
  `transform_tool_result` is a possible later addition.
- Worktree overlays: a worktree cwd inside the indexed shared workspace passes
  Memtrace's owned-surface gate, but overlay context is unavailable until the
  graph refreshes — a worktree-cwd verdict is authoritative only when Memtrace
  classifies it; the adapter never forces a reindex.
- cwd anchoring: an explicit absolute `workdir` is trusted as given; a
  relative `workdir` is anchored against the terminal session's recorded cwd
  (the persistent shell it resolves in natively) — with no session record the
  base is ambiguous and the command is not forwarded at all. With no `workdir`,
  the session's recorded cwd is used, else the adapter process cwd: on
  remote/container backends that is a host-side approximation, and Memtrace's
  owned-surface gate decides whether it matches anything. Pin
  `MEMTRACE_RAIL_REPO_ID` when cwd→repo resolution is ambiguous. The
  shell-hook payload's `cwd` is likewise the firing process's cwd.
- Native `search_files` cwd anchoring differs from the terminal path on
  purpose: Hermes file tools search in the task's LIVE terminal env cwd when a
  cached env is reused for the call (a terminal `cd` moves it; a registered
  override does not), else cold-create the base from the task's cwd override,
  else the session's recorded cwd, else the terminal config cwd
  (`TERMINAL_CWD`) — never the adapter process cwd, which on a multi-directory
  host is an unrelated workspace. The opt-in anchors a forwarded search to that
  same effective base under one "proven effective LOCAL workspace, or abstain"
  contract, and every step must be proven against the installed core's own
  resolver — never approximated:
  - the reuse lookup uses the native FILE TOOL's keys and shape (backend plan
    eligibility `_lookup_active_env(key, None, backends)` on cores with the
    eligibility API; the legacy env-cache read on older cores, which reuse a
    cached env ungated — no core upgrade required). An env cached under the
    originating raw task id while the call collapses to another key is not
    reused by the search, so it is not honored here either;
  - the reused object's OWN backend tag must be demonstrably local. Configured
    locality is not effective locality: an inherited `docker`/`ssh`-tagged env
    really is searched on an older core, and a router lookup there resolves an
    index store on another machine;
  - the cold chain resolves under the core's own task-id normalization (an empty
    callback task value collapses to `default`, the record the native search
    really reads); a present cwd override wins over both lower-priority bases
    exactly as the core's truthiness chain honors it -- any truthy value,
    whitespace and `Path`-like objects included -- and is routed only when
    proven: Rail proves strings, so a truthy non-str override abstains rather
    than falling through to a base the search never reaches;
  - at the config fallback the core's file-ops wrapper rescue (a fill-only
    session record from the surviving wrapper's cwd snapshot) is authoritative
    only when that fill lands on the key the cold creation reads
    (`session_cwd_key`); with a bound conversation key the search never sees it;
  - every resolved base must be an absolute, enterable directory (`isdir` +
    executable) whose literal and natively resolved spellings identify the SAME
    physical directory: the native search enters through a bash `cd` (logical
    `..` -- `A/link/..` is the parent of the literal path `A`) while the router
    spawn enters through `Popen(cwd=)` (physical -- the same spelling is the
    link target's parent `B`). An ambiguous spelling (`~/chosen`, a relative
    path, a symlink-escaping `..`) identifies different directories, so it
    abstains before any router contact.
  A resolved base keeps its path identity (trimming decides emptiness only),
  because `workspace` and `workspace ` are sibling directories. Anything
  unproven -- a failed lookup, an absent base, a present-but-unproven reuse (an
  untagged object, or one whose cwd names no workspace), a non-local reuse, a
  non-canonical or identity-ambiguous base -- passes through with zero router
  contact, so a Rail `deny` can never substitute a wrong-workspace result for
  the native hit nor mask the native error of a removed workspace. The hook's
  eligibility proof is read-only: it calls the lookup's own primitives
  (`_cached_env_on_backend` + `admit_env`, mirroring `_lookup_active_env`'s key
  loop) under its own `_env_lock` entry, minus the lookup's `_last_activity`
  activity write -- on hit, genuine miss and admission refusal alike. The hook
  records no lifecycle write on any outcome, so an abstaining call never defers
  idle reaping, never rolls a fresh native timestamp back, and cannot race the
  reaper's lock-free phase-0 refresh (a core property, not an adapter one). The
  mirror was probed decision-identical to the wrapper on every shape tested at
  the current pin (the older core never reaches it); a modern shape with an
  individually unreadable proof primitive abstains unproven rather than falling
  through. The legacy read is taken only on positive identification of the
  legacy contract — the total absence of every eligibility marker — so a
  recognized/partial modern or unknown host whose planner is missing,
  noncallable or raising abstains with zero contacts and no writes instead of
  replacing the native operation's own unavailability error. The router spawn
  is bound to that proven base
  (`strict_cwd`): if the base dies between the check and the spawn, the call
  abstains with zero spawns instead of answering from the firing directory.
- Path B (shell-hook) does not intercept a native `search_files` call at all: the
  hook child is a fresh process, so the parent's live env and session/override
  records are invisible to it and the wire carries no per-call workspace field —
  the configured cwd cannot be proved to be the workspace the native search
  really uses (a parent `cd` moves it). It abstains (no directive, no router
  contact) rather than emit a deny anchored to a stale workspace, the same
  coverage-for-correctness trade as the task-bound abstention below. Path A,
  running in-process, sees those records and gates exactly.
- Path B (shell-hook) locality is conservative for task-bound calls: the hook
  runs in a fresh child process that cannot see the parent's in-memory
  task-override registry, and the wire carries no authoritative backend field,
  so a task's `device`/`ssh` binding is unproven in the child. Path B forwards
  only an unbound call whose configured backend is demonstrably local; a
  task-bound call passes through (Path A, running in-process, sees the binding
  and gates exactly). This trades Path B coverage for never routing a
  device-bound call as local.
- The Memtrace MCP `get_source_window` tool was parked (unregistered) during
  design verification; MCP-side live verification is a limitation, not a
  blocker for this adapter.
- No telemetry is written by default; if enabled later, adapter logs carry no
  source bodies and no credentials (exception text is truncated to 160 chars;
  the router result travels only in the block directive delivered to the
  model, never in logs).

## Adapter architecture

- `plugin_hooks.py` orchestrates the in-process hook.
- `workspace.py` resolves the effective Hermes workspace without changing
  host lifecycle state; `backend.py` establishes local backend eligibility.
- `pregate.py` selects representable discovery commands, `route_client.py`
  invokes the Memtrace CLI, and `translate.py` converts the response.
- `shell_hook.py` exposes the more conservative config-only hook.

The plugin never assumes a native search workspace solely from the worker's
process directory. When host compatibility or the effective workspace is
unproven, native search proceeds without a synthetic result.

## Tests

```bash
pip install pytest ruff pyyaml packaging -r requirements-release.txt
# Install ripgrep (rg) using your OS package manager for native search tests.
ruff check .
pytest -q
```

The suite runs entirely against a fake router (`tests/fake_memtrace.py`,
selected via `MEMTRACE_RAIL_BIN`) — no daemon required. Coverage maps to the
design's 13-row matrix: exact deny-with-result block, deny-without-result fail
open, allow/no-hit, outage, non-repo read, worktree-cwd scoping,
compound/side-effect/unknown/wrapper/write-capable skip, escape-hatch and
retry bounds, malformed replies, timeout headroom below the host callback cap,
injection safety, opt-out, and privacy (no source bodies in logged payloads
beyond the command itself). `tests/test_real_loader.py` additionally loads the
exact README path-A layout through the real Hermes plugin machinery
(discovery → `register(ctx)` → dispatched `pre_tool_call`) in an isolated
`HERMES_HOME`; it skips when no Hermes core is importable, while the
structural layout checks in `tests/test_packaging.py` run everywhere.

## Release and versioning (CalVer)

- Scheme: `YYYY.MM.NN` — release year, zero-padded month, and a per-month
  serial starting at `00` that increments (`01`, …). Stable versions retain this padded spelling; development versions use normalized PEP 440.
- Single source of truth: `plugin.yaml`'s `version`. The newest
  `## [version]` entry in `CHANGELOG.md` must equal it.
  `tests/test_versioning.py` (run by CI on push to `main`) enforces the CalVer
  shape, that synchronization, and monotonic ordering under PEP 440 — the same
  comparator the installed Hermes runtime applies to plugin update checks.
- Normalization note: PEP 440 renders `2026.12.00` as `2026.12.0` and treats it
  as equal to `2026.12`; ordering is unaffected (`2026.12.01` > `2026.12.00`).
  Hermes reads the manifest version verbatim for display, so the release tag and
  changelog keep the requested `2026.12.00` spelling — normalization is only required for the development metadata.
- Tags: immutable `v<version>` (for example `v2026.12.00`), created only after
  review passes, never moved or reused.

### Native Hermes update semantics (verified against the installed runtime)

`hermes plugins install <git-url>` clones the repository's default branch HEAD
and records `{pinned: false, revision: <40-char sha>, source: <url>}` in
`plugins/.install-metadata.json`. `hermes plugins check-updates` compares that
recorded revision against the remote HEAD (`git ls-remote`): **tags do not drive
the update check** — a tag on an older commit reads as up to date while the
branch has moved. `hermes plugins update <name>` fast-forwards the tracked
clone. `--ref` accepts only a full 40-character commit SHA (a tag name is
rejected), sets `pinned: true`, and makes `update` refuse until the plugin is
reinstalled with `--force --ref <sha>`.

Consequence: a release is published by merging reviewed code to `main`, and the
tag marks that point. An HTTPS `update_url` feed would add hosted-feed
infrastructure plus a `trust-update-url` confirmation without changing that
cadence, so none is declared here; native tracked `main` stays the update path.

### Release checklist

1. Review the exact candidate and obtain release approval before moving
   tracked `main` (the default installation/update surface).
2. Bump `plugin.yaml` `version` to the next `YYYY.MM.NN` and add the matching
   `CHANGELOG.md` entry.
3. Run `python scripts/release_version.py check-stable`, `ruff check .` and
   `pytest -q`; all must pass.
4. `git tag -a v<version>` at the released commit; push the branch and the tag.
5. Confirm hosted CI passes and publish the GitHub release at that tag.
   Installed copies update separately; publication does not verify deployment.
6. Rollback: prepare a new candidate from current `main` that restores the
   intended product files from an explicitly verified known-good revision.
   Retain the changelog history, choose the next unused stable CalVer serial,
   and add a matching entry and manifest version. Inspect the restored product
   diff and pass the stable-channel check and tests before approval to move
   `main`. Reverting a metadata-only release commit is not a product rollback.
   For an individual install, pin the known-good full SHA with
   `hermes plugins install <url> --force --ref <40-char sha>`; this is a
   separate installation action.

### Development prerelease channel (dev)

An optional dev channel publishes *selected* candidate integrations as GitHub
prereleases without touching stable `main` semantics — full contract in
`docs/release-channels.md`:

- The long-lived `dev` branch is cut from the verified stable baseline; only
  selected candidates merge into it (ordinary task work stays on its owned
  feature branch and is never auto-merged to `dev`).
- Dev releases are tagged `vYYYY.MM.NN-dev.N` (padded human-facing form) and
  stamp `plugin.yaml` with the normalized PEP 440 version (`v2026.12.00-dev.1`
  → `2026.12.0.dev1`). `tests/test_versioning.py` guards both channels; stable
  `main` metadata uses padded `YYYY.MM.NN`. January–September development
  metadata has an unpadded month (e.g. `2027.1.0.dev1`).
- `.github/workflows/dev-release.yml` (push to `dev`, or a manual dispatch that
  must run on the exact `dev` ref; the optional input accepts empty or `dev`) gates classify → test → build-smoke → promote: the
  workflow automatically selects the next CalVer dev version and stamps the manifest
  and changelog, the full suite tests that exact commit, and promotion fast-forwards
  dev and publishes the matching deterministic source artifact. Re-runs at the same
  release commit do not bump the version again. A dev tag is never
  reclassified as stable; the dev workflow never changes `main`, whose CI
  separately enforces stable-only metadata.
- Native updates: an unpinned install tracks `main` HEAD only — tags never drive
  update checks — so a dev prerelease can never be selected accidentally; a dev
  checkout requires an explicit `--ref <40-char sha>` pin.
- Tooling: `python3 scripts/release_version.py resolve|stamp|plan|auto-plan|prepare|validate|normalize`
  (offline after installing `requirements-release.txt`; tested by `tests/test_release_version.py`).

## License

MIT (original adapter code). See `LICENSE` — Memtrace is an independent
proprietary dependency called via its public CLI; no official affiliation.
