# Release channels: stable and dev

This repository publishes through two independent channels. The **stable** channel is the
original, unchanged path; the **dev** channel is an optional development prerelease lane
added for selective candidate integration. Nothing in the dev channel touches stable
publication semantics or production.

## Stable channel (unchanged)

- **Source of truth:** `main` pushes only (`.github/workflows/ci.yml`: `ruff check .` +
  `pytest -q`). No tag trigger, no pull_request trigger.
- **Package metadata:** `plugin.yaml`'s `version` stays truthfully at the existing `0.x`
  version (`0.1.0`) until a separately approved CalVer stable promotion. The dev channel
  never relabels it on `main`, and no existing tag is rewritten.
- **Production:** the installed plugin tracks the default branch (`main`) HEAD; a dev
  prerelease never reaches an unpinned install (see below).
- **Gates:** stable publication keeps its full review/approval gates (Quinn primary →
  Quinn adversarial → Vera, then separately authorized release). A Done card alone never
  bypasses them.

## Dev channel (optional development prerelease)

- **Source of truth:** the long-lived `dev` branch, created from the verified stable
  baseline (`main`). Only *selected* candidate integrations merge into `dev`; ordinary
  completed task work stays pushed to its verified owned feature branch and is **not**
  automatically merged to `dev` per task.
- **Versioning:** CalVer `YYYY.MM.NN` with a padded human-facing tag. The first available
  target version begins at `2026.12.00` if unused. A dev prerelease is tagged
  `vYYYY.MM.NN-dev.N` and its normalized PEP 440 Python version is `YYYY.MM.N.devN`
  (for example `v2026.12.00-dev.1` → `2026.12.0.dev1`), which is the `plugin.yaml`
  version stamped on the dev branch and carried in the prerelease metadata.
  `plugin.yaml` remains the single version surface (no `pyproject.toml`/`setup.py` is
  added); `CHANGELOG.md`'s newest entry must equal the stamped version
  (`tests/test_versioning.py` enforces both channels).
- **Workflow:** `.github/workflows/dev-release.yml` — push to `dev` (plus an optional
  manual dispatch that must name `dev` exactly). Owned-fork + exact-ref guarded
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
`--ref <40-char dev sha>` pin. The production read-only confirmation recorded for the
stable baseline (`current == latest`, `update_available: false`, manifest `0.1.0`) is
unaffected by anything on `dev`.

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

- **Tag/release:** delete the offending git tag and GitHub prerelease
  (`gh api -X DELETE repos/<owner>/<repo>/git/refs/tags/<tag>`,
  `gh release delete <tag> --yes`), then re-run the procedure with an advanced `dev.N`.
  Never force-push `dev` over published tags.
- **Branch:** `dev` can be rebuilt from the stable baseline plus a corrected candidate
  selection; stable `main` is never affected by a dev rollback.
- **Installed plugin:** unaffected unless pinned with `--ref`; an unpinned install
  only ever follows `main`.

### Verification coverage

The dev gate verifies: manifest/changelog version synchronization (`plan` rejects drift),
the CalVer tag derivation and padded human-facing form (`tag_from_version`), collision-safe
sequencing and idempotent tag handling (`resolve` + automatic candidate selection),
the full suite including both channel guards (`test_versioning.py`,
`test_release_version.py`), and the extracted source artifact loading through the real
Hermes plugin loader pattern with a callable `register()` (`build-smoke`). The native
update-channel behavior (default-branch tracking vs `--ref` pinning, tags never driving
update checks) was verified against the installed runtime with an isolated `HERMES_HOME`
and an offline `file://` fixture; no live production mutation. Hosted-CI execution itself
is verified only after the first push of `dev` (the candidate is unpushed until the
publication handoff).