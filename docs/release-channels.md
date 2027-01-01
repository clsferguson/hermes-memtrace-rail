# Release channels: stable and dev

This repository publishes through two independent channels. The **stable** channel is the
stable/default-branch path; the **dev** channel is an optional development prerelease lane
added for selective candidate integration. Nothing in the dev channel touches stable
publication semantics or production.

## Stable channel

- **Source of truth:** `main` pushes only (`.github/workflows/ci.yml`: `ruff check .` +
  `pytest -q` plus `python scripts/release_version.py check-stable`). No tag trigger, no pull_request trigger.
- **Package metadata:** stable releases use padded CalVer `YYYY.MM.NN` in
  `plugin.yaml`, the newest changelog heading and the Git tag. The dev workflow
  never changes `main` or rewrites an existing tag.
- **Production:** the installed plugin tracks the default branch (`main`) HEAD; a dev
  prerelease never reaches an unpinned install (see below).
- **Gates:** review the exact stable candidate and obtain release approval before
  moving `main`. CI validates pushes; stable publication is an explicit release action.

## Dev channel (optional development prerelease)

- **Source of truth:** the long-lived `dev` branch, created from the verified stable
  baseline (`main`). Only *selected* candidate integrations merge into `dev`; ordinary
  completed task work stays pushed to its verified owned feature branch and is **not**
  automatically merged to `dev` per task.
- **Versioning:** CalVer `YYYY.MM.NN` with a padded human-facing tag. The first available
  target version begins at `2026.12.00` if unused. A dev prerelease is tagged
  `vYYYY.MM.NN-dev.N` and its normalized PEP 440 Python version is `YYYY.M.N.devN` (normalized numeric components)
  (for example `v2026.12.00-dev.1` → `2026.12.0.dev1`), which is the `plugin.yaml`
  version stamped on the dev branch and carried in the prerelease metadata.
  `plugin.yaml` remains the single version surface (no `pyproject.toml`/`setup.py` is
  added); `CHANGELOG.md`'s newest entry must equal the stamped version
  (`tests/test_versioning.py` enforces both channels).
- **Workflow:** `.github/workflows/dev-release.yml` — push to `dev` (plus an optional
  manual dispatch on the exact `dev` ref, with an empty or `dev` input). Owned-fork + exact-ref guarded
  (`clsferguson/hermes-memtrace-rail`), `permissions: {}` top-level with least-privilege
  per job, all actions SHA-pinned, `GITHUB_TOKEN` the only credential.
- **Gate order:** `classify` (validate committed metadata, choose the next unused CalVer dev tag from remote tags, prepare an exact metadata-only candidate commit) →
  `test` (ruff + full pytest suite) → `build-smoke` (deterministic source tarball under
  a sha256 digest; extracted-layout smoke through the real Hermes plugin loader pattern)
  → `promote` (rebuild and re-verify the exact tested digest; fast-forward dev to the tested stamp, verify the git tag, then GitHub
  **prerelease** with the tarball asset, digest and version metadata).
- **Never:** the dev channel never publishes a stable tag, never touches `main`, and a dev
  tag is never reclassified or promoted as stable by the main-only CI workflow.

### Native Hermes update semantics (verified against the installed runtime)

`hermes plugins install <git-url>` clones the repository's **default-branch HEAD** and
records `{pinned: false, revision: <40-char sha>, source: <url>}` in
`plugins/.install-metadata.json`. `hermes plugins check-updates` compares the recorded
revision against the remote HEAD (`git ls-remote`): **tags do not drive the update
check** — versions are never compared, only SHAs. `hermes plugins update <name>`
fast-forwards the tracked clone. `--ref` accepts only a full 40-character commit SHA (a
tag name is rejected), sets `pinned: true`, and makes `update` refuse until reinstall
with `--force --ref <sha>`.

Consequence for the dev channel: an unpinned installed plugin tracks `main` and can
never accidentally select a dev prerelease; a dev checkout requires an explicit
`--ref <40-char dev sha>` pin. Changes published only to `dev` do not alter the default-branch update surface.

### Changelog heading contract

Release entries use a top-level Markdown ATX H2 (`## [version]`, with up to
three leading spaces permitted). Labels must use the exact channel version
spelling above. A release-shaped label (a four-digit year with a version
separator, a bare year, or a numeric version with at least two components)
is rejected if malformed; numbered prose such as `## [3. Troubleshooting]`
and fenced code examples are not releases. The pinned CommonMark parser in
`requirements-release.txt` determines actual root ATX H2 blocks and source
positions, including HTML comments and list/quote containers; raw labels
are then validated without Markdown rewriting. Use bracketed headings for
releases, not Setext headings, nested blocks, or indented code. Stamping
re-parses the proposed document before writing either metadata file and
requires the new visible release followed by the unchanged prior history. Both channels
require the newest release to match the manifest, unique release labels,
descending calendar slots, and descending dev sequence numbers within each
slot even when a stable heading separates them.

### Collision-safe sequencing and month rollover

`scripts/release_version.py resolve --month YYYY.MM` computes the next unused dev tag
deterministically: it walks `NN` slots from `00` upward, skips any slot occupied by a
stable `vYYYY.MM.NN` tag, and within the first free slot advances beyond its highest
published dev sequence. Tags are **never reused**:

- The GitHub Actions workflow automatically stamps the next version in `plugin.yaml`
  and the newest changelog heading. Every gate independently recreates the exact
  metadata-only commit from the original checkout and checks its SHA.
- Promotion makes only a normal fast-forward update to `dev` and checks the tag's
  exact target before publication. Incomplete releases at the same candidate can
  be repaired without rewriting an existing tag or replacing an existing asset.
- An existing tag at the same exact commit is reused on manual dispatch; stale
  runs cannot promote over a newer dev head. The GitHub Actions token's stamp push
  doesn't trigger recursive push workflows.
- **Month rollover:** when the calendar month changes, the next release starts a fresh
  `YYYY.MM` series and `NN` begins again at `00` (the existing month's tags are untouched).
  For example `v2027.01.00-dev.1` carries manifest and changelog version
  `2027.1.0.dev1`; the human-facing tag stays padded.
- The **immutable SHA** is carried twice: the git tag `vYYYY.MM.NN-dev.N` pinned to the
  exact dev commit, and the prerelease notes recording the commit SHA plus the artifact
  sha256 digest.

### Dev integration procedure (selector)

1. Verify the stable baseline (`main` SHA) and select the exact committed candidate SHA
   from the originating task card (clean, reviewed, no uncommitted drift).
2. Create or reuse `dev` from the verified stable baseline; merge the candidate and the
   release-infrastructure candidate into `dev` with plain merges — no force-push, no
   unrelated branches. Resolve version-surface conflicts in favor of the dev stamp.
3. Push `dev` to the owned origin. No manual version stamp is needed: the workflow
   creates the next CalVer stamp and publishes the tested prerelease automatically.
4. Verify the workflow run and the published release. Verify the remote SHA, the tag and the prerelease artifact
   digest.

### Rollback notes

- **Tag/release:** never delete or move a published release tag. Correct the
  defect and publish a new sequenced version; a missing asset at the same exact
  tag can be repaired by retrying the workflow.
- **Stable branch:** prepare a new commit on current `main` that restores
  the intended product files from an explicitly verified known-good revision.
  Preserve the changelog history and advance both stable metadata surfaces
  to the next unused stable serial before running `check-stable`, lint and
  tests. Review the actual product diff and obtain release approval before
  moving `main`. Never revert only the metadata release commit: it may
  restore development metadata without rolling back product behavior.
- **Dev branch:** revert the offending product change with a new commit; avoid
  rewriting published history. A dev rollback never changes stable `main`.
- **Installed plugin:** publication alone does not change an existing install.
  An unpinned install receives the stable rollback on its next update from
  `main`; a pinned install stays at its selected SHA until explicitly reinstalled.

### Verification coverage

The dev gate verifies: manifest/changelog version synchronization (`plan` rejects drift),
the CalVer tag derivation and padded human-facing form (`tag_from_version`), collision-safe
sequencing and idempotent tag handling (`resolve` + automatic candidate selection),
the full suite including both channel guards (`test_versioning.py`,
`test_release_version.py`), and the extracted source artifact loading through the real
Hermes plugin loader pattern with a callable `register()` (`build-smoke`). The native
update-channel behavior (default-branch tracking vs `--ref` pinning, tags never driving
update checks) was verified against the installed runtime with an isolated `HERMES_HOME`
and an offline `file://` fixture; no live production mutation. Hosted CI results and release assets must be checked after publication.