#!/usr/bin/env python3
"""CalVer development-channel version tool for the Rail dev release workflow (CommonMark-aware).

The repository publishes two channels (docs/release-channels.md):

* **stable** — ``main`` pushes only (``.github/workflows/ci.yml``). Stable
  metadata uses padded CalVer; this dev release tool never rewrites ``main``.
* **dev** — the long-lived ``dev`` branch, created from the verified stable
  baseline. Each qualifying integration is stamped with a CalVer development
  prerelease tag ``vYYYY.MM.NN-dev.N`` (padded human-facing name) whose
  normalized PEP 440 form (e.g. ``2027.1.0.dev1``) is the ``plugin.yaml``
  version carried by the source artifact and the GitHub prerelease metadata.

``plugin.yaml``'s ``version`` is the single source of truth (enforced by
``tests/test_versioning.py``); ``CHANGELOG.md``'s newest ``## [version]`` entry
must equal it.

Sequencing is deterministic and collision-safe: ``resolve`` walks month slots
from ``NN=00`` upward and, within the first slot not occupied by a stable tag,
walks ``dev.N`` monotonically above the highest published sequence. Month
rollover starts a fresh ``YYYY.MM`` series (``NN`` again begins at ``00``).
Tags are never reused: a tag that exists at a different commit means the stamp
must be advanced before publishing.

Modes
-----
``classify``  (default, env-driven)  read ``DEV_RELEASE_TAG`` + ``COMMIT_SHA``,
    validate the dev tag shape and print ``$GITHUB_OUTPUT`` lines:
    ``version=``, ``normalized=``, ``stable=false``, ``channel=dev``,
    ``candidate_tag=sha-<first 12 hex>``. Exit 2 on any failure.
``resolve``   compute the next unused dev tag for ``--month`` (or the current
    UTC month) given ``--tags`` (one tag per line, e.g. ``git tag -l``).
``validate``  assert a committed manifest ``--version`` normalizes to the same
    PEP 440 version as ``--tag``. Exit 2 on mismatch.
``stamp``     rewrite the ``version:`` line in ``--manifest`` (plugin.yaml) to
    the normalized ``--version`` and ensure ``--changelog`` carries a newest
    entry heading for it (idempotent; inserts a dated stub heading above the
    first existing entry when missing).
``normalize`` print the PEP 440 normalization of a tag or version argument.
``tag-from-version`` print the padded human-facing dev tag for a version.
``plan``      derive the dev release plan from the committed manifest: validate
    manifest/changelog synchronization, derive the tag, and collision/idempotency
    check against ``--tags-file``.

Every mode is pure and offline; the workflow composes them with ``gh``/``git``.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import re
import subprocess
import sys
from pathlib import Path

from markdown_it import MarkdownIt

# Padded tags/stable versions, normalized (unpadded) development metadata.
PADDED_MONTH = r"(?:0[1-9]|1[0-2])"
NORMALIZED_MONTH = r"(?:[1-9]|1[0-2])"
STABLE_PATTERN = rf"\d{{4}}\.{PADDED_MONTH}\.\d{{2}}"
DEV_PATTERN = rf"\d{{4}}\.{NORMALIZED_MONTH}\.(?:0|[1-9]\d?)\.dev(?:0|[1-9]\d*)"
DEV_TAG_RE = re.compile(rf"^v(?P<year>\d{{4}})\.(?P<month>{PADDED_MONTH})\.(?P<nn>\d{{2}})-dev\.(?P<n>\d+)$")
DEV_VERSION_RE = re.compile(rf"^{DEV_PATTERN}$")
CALVER_RE = re.compile(rf"^{STABLE_PATTERN}$")
# Supported release headings are top-level Markdown ATX H2s with a bracketed
# version label. CommonMark determines block type and nesting; raw source
# determines the version spelling. Validation and insertion share offsets.
CHANGELOG_HEADING_RE = re.compile(r"^ {0,3}##[ \t]+\[([^\]\r\n]*)(\]|$)")
VERSION_LIKE_RE = re.compile(
    r"^[ \t]*[vV]?(?:[0-9]{4}(?:[ \t]*$|[ \t]*[.\-_/](?:[^ \t]|[ \t]+[0-9]|$))"
    r"|[0-9]+[.\-_/][0-9])"
)


def _release_headings(text: str) -> list[tuple[int, str]]:
    """Find actual root ATX H2 positions using CommonMark source maps."""
    entries = []
    # CommonMark normalizes CRLF and CR, but not other Unicode line separators.
    # Map its line numbers back to offsets in the original source.
    offsets = [0, *(match.end() for match in re.finditer(r"\r\n?|\n", text))]
    for token in MarkdownIt("commonmark").parse(text):
        if (token.type != "heading_open" or token.tag != "h2"
                or token.level != 0 or token.markup != "##"):
            continue
        line = token.map[0]
        offset = offsets[line]
        end = offsets[line + 1] if line + 1 < len(offsets) else len(text)
        match = CHANGELOG_HEADING_RE.match(text[offset:end].rstrip("\r\n"))
        if match and VERSION_LIKE_RE.match(match[1]):
            label = match[1]
            if not match[2] or not (CALVER_RE.fullmatch(label) or DEV_VERSION_RE.fullmatch(label)):
                raise ValueError(f"invalid changelog release heading: {label!r}")
            entries.append((offset, label))
    return entries


def validate_changelog_order(entries: list[str]) -> None:
    """Require unique versions, descending slots and descending dev ordinals.

    Stable and dev entries from the same slot may straddle one another; a
    stable entry must not hide an inversion or duplicate within that slot.
    """
    seen = set()
    previous_slot = None
    previous_dev = None
    for version in entries:
        if version in seen:
            raise ValueError(f"duplicate changelog release: {version!r}")
        seen.add(version)
        parts = version.split(".")
        slot = tuple(map(int, parts[:3]))
        if previous_slot is not None and slot > previous_slot:
            raise ValueError(f"changelog release slot out of order: {version!r}")
        if slot != previous_slot:
            previous_dev = None
        if len(parts) == 4:
            ordinal = int(parts[3].removeprefix("dev"))
            if previous_dev is not None and ordinal >= previous_dev:
                raise ValueError(f"changelog development sequence out of order: {version!r}")
            previous_dev = ordinal
        previous_slot = slot


def changelog_versions(text: str) -> list[str]:
    """Return newest-first release versions, validating the whole history."""
    entries = [label for _, label in _release_headings(text)]
    validate_changelog_order(entries)
    return entries


def normalize(value: str) -> str:
    """Normalize a dev tag or version to its PEP 440 form (``2026.12.0.dev1``).

    Accepts ``v2026.12.00-dev.1``, ``2026.12.00-dev.1`` and the already
    normalized ``2026.12.0.dev1``. Leading zeros in every numeric segment are
    stripped (PEP 440 normalization); ``-dev.N`` becomes ``.devN``. Raises
    ``ValueError`` for anything that is not a CalVer development prerelease.
    """
    text = (value or "").strip()
    text = text.removeprefix("v")
    match = re.match(r"^(?P<core>\d+(?:\.\d+)*)(?:[-.]dev\.?(?P<n>\d+))?$", text)
    if match is None:
        raise ValueError(f"not a CalVer development prerelease: {value!r}")
    if match.group("n") is None:
        raise ValueError(f"missing dev prerelease component: {value!r}")
    core = ".".join(str(int(seg)) for seg in match.group("core").split("."))
    normalized = f"{core}.dev{int(match.group('n'))}"
    if not DEV_VERSION_RE.match(normalized):
        raise ValueError(f"normalized form is not PEP 440: {value!r} -> {normalized!r}")
    return normalized


def tag_from_version(version: str) -> str:
    """Inverse of :func:`normalize`: ``2026.12.0.dev1`` -> ``v2026.12.00-dev.1``.

    The release core must be exactly ``YYYY.MM.N`` (three numeric segments) so
    the human-facing tag keeps the padded ``NN`` slot. Raises ``ValueError``
    otherwise.
    """
    normalized = normalize(version)
    core = normalized.split(".dev")[0]
    segments = core.split(".")
    if len(segments) != 3:
        raise ValueError(f"dev tag requires a YYYY.MM.NN core: {version!r} -> {normalized!r}")
    year, month, nn = segments
    return f"v{year}.{int(month):02d}.{int(nn):02d}-dev.{normalized.split('.dev')[1]}"


def resolve(month: str | None = None, tags: list[str] | None = None) -> str:
    """Next unused dev tag for ``month`` (default: current UTC month).

    Deterministic collision-safe sequencing: walk ``NN`` slots from ``00``
    upward; skip any slot occupied by a stable ``vYYYY.MM.NN`` tag; within the
    first free slot advance above the highest existing ``dev.N`` and return the next
    unused ``vYYYY.MM.NN-dev.N``. Raises ``ValueError`` if every probed slot is
    taken (defensive).
    """
    month = month or _dt.datetime.now(_dt.UTC).strftime("%Y.%m")
    if not re.fullmatch(rf"\d{{4}}\.{PADDED_MONTH}", month):
        raise ValueError(f"month must be YYYY.MM: {month!r}")
    existing = {t.strip() for t in (tags or []) if t.strip()}
    for nn in range(100):  # NN slots 00..99 within the month
        slot = f"v{month}.{nn:02d}"
        if slot in existing:
            continue  # stable release occupies the slot; advance to the next NN
        prefix = f"{slot}-dev."
        published = [
            int(tag.removeprefix(prefix))
            for tag in existing
            if tag.startswith(prefix) and tag.removeprefix(prefix).isdigit()
        ]
        n = max(published, default=0) + 1
        if n < 1000:
            return f"{prefix}{n}"
        raise ValueError(f"slot {slot} exhausted dev sequence")
    raise ValueError(f"month {month} exhausted all NN slots")


def classify(tag: str, sha: str) -> dict[str, str]:
    """Validate a dev tag + commit SHA and return the promotion plan fields."""
    match = DEV_TAG_RE.match((tag or "").strip())
    if match is None:
        raise ValueError(f"not a CalVer dev release tag: {tag!r}")
    if not re.fullmatch(r"[0-9a-f]{7,40}", (sha or "").strip()):
        raise ValueError(f"COMMIT_SHA is not a hex git sha: {sha!r}")
    normalized = normalize(tag)
    return {
        "version": normalized,
        "normalized": normalized,
        "stable": "false",
        "channel": "dev",
        "candidate_tag": f"sha-{sha.strip()[:12]}",
    }


def validate(version: str, tag: str) -> None:
    """Assert the committed manifest version normalizes to the release tag's version."""
    normalized_version = normalize(version)
    normalized_tag = normalize(tag)
    if normalized_version != normalized_tag:
        raise ValueError(
            f"manifest version {version!r} normalizes to {normalized_version!r}, "
            f"tag {tag!r} normalizes to {normalized_tag!r}"
        )


def _read_manifest_version(manifest: Path) -> str:
    """Read the single ``version:`` line from the manifest."""
    text = manifest.read_text()
    matches = re.findall(r"(?m)^version:\s*(\S+)\s*$", text)
    if len(matches) != 1:
        raise ValueError(f"{manifest!s}: expected exactly one 'version:' line, got {len(matches)}")
    return matches[0]


def stamp(version: str, manifest: Path, changelog: Path, *, date: str | None = None) -> None:
    """Stamp the normalized dev version into the manifest and changelog heading.

    Rewrites the manifest ``version:`` line to ``normalize(version)`` and ensures
    the changelog carries a newest-entry heading ``## [<normalized>]`` (inserts a
    dated stub heading above the first existing entry when missing; idempotent
    when present). The entry body is edited by hand at integration time.
    """
    normalized = normalize(version)
    text = manifest.read_text()
    version_lines = re.findall(r"(?m)^version:\s*\S+\s*$", text)
    if len(version_lines) != 1:
        raise ValueError(f"manifest has no single version line: {manifest!s}")
    new_text = re.sub(r"(?m)^version:\s*\S+\s*$", f"version: {normalized}", text, count=1)
    changelog_text = changelog.read_text()
    headings = _release_headings(changelog_text)
    entries = [label for _, label in headings]
    validate_changelog_order(entries)
    if normalized in entries and entries[0] != normalized:
        raise ValueError(f"cannot restamp a historical changelog release: {normalized!r}")
    if normalized not in entries:
        day = date or _dt.datetime.now(_dt.UTC).strftime("%Y-%m-%d")
        heading = f"## [{normalized}] - {day}\n\n"
        if headings:
            offset = headings[0][0]
            changelog_text = changelog_text[:offset] + heading + changelog_text[offset:]
        else:
            changelog_text = changelog_text.rstrip("\n") + "\n\n" + heading
        updated = changelog_versions(changelog_text)
        if updated != [normalized, *entries]:
            raise ValueError("cannot insert a visible newest changelog release heading")
        changelog.write_text(changelog_text)
    manifest.write_text(new_text)


def _synchronized_version(manifest: Path, changelog: Path) -> str:
    """Validate the exact manifest and newest heading on either channel."""
    version = _read_manifest_version(manifest)
    if not (CALVER_RE.fullmatch(version) or DEV_VERSION_RE.fullmatch(version)):
        raise ValueError(f"invalid release metadata: {version!r}")
    entries = changelog_versions(changelog.read_text())
    if not entries or entries[0] != version:
        raise ValueError(f"version drift: manifest {version!r}, newest changelog entry {entries[0] if entries else None!r}")
    return version


def require_stable(manifest: Path, changelog: Path) -> str:
    """Validate stable-only metadata for the default-branch CI gate."""
    version = _synchronized_version(manifest, changelog)
    if not CALVER_RE.fullmatch(version):
        raise ValueError(f"stable channel requires padded CalVer metadata, got {version!r}")
    return version


def plan(manifest: Path, changelog: Path, tags: list[str], sha: str) -> dict[str, str]:
    """Derive the dev release plan from the committed version metadata.

    Validates that ``plugin.yaml`` and the newest ``CHANGELOG.md`` entry carry
    the same normalized PEP 440 dev prerelease, derives the human-facing tag,
    and checks it against ``tags`` for collision/idempotency. Returns the
    ``$GITHUB_OUTPUT`` fields: ``tag``, ``version``, ``normalized``,
    ``stable=false``, ``channel=dev``, ``candidate_tag=sha-<12>``,
    ``tag_exists=true|false``. Raises ``ValueError`` on any validation failure.
    """
    normalized = _synchronized_version(manifest, changelog)
    if not DEV_VERSION_RE.fullmatch(normalized):
        raise ValueError(f"not a development version: {normalized!r}")
    tag = tag_from_version(normalized)
    if not re.fullmatch(r"[0-9a-f]{7,40}", (sha or "").strip()):
        raise ValueError(f"COMMIT_SHA is not a hex git sha: {sha!r}")
    return {
        "tag": tag,
        "version": normalized,
        "normalized": normalized,
        "stable": "false",
        "channel": "dev",
        "candidate_tag": f"sha-{sha.strip()[:12]}",
        "tag_exists": "true" if tag in {t.strip() for t in tags} else "false",
    }


def automatic_tag(
    manifest: Path, changelog: Path, refs: dict[str, str], sha: str, date: str
) -> str:
    """Keep an exact existing release on retry; otherwise pick the next free version."""
    if not re.fullmatch(r"[0-9a-f]{7,40}", (sha or "").strip()):
        raise ValueError(f"COMMIT_SHA is not a hex git sha: {sha!r}")
    current = _synchronized_version(manifest, changelog)
    if DEV_VERSION_RE.fullmatch(current):
        tag = tag_from_version(current)
        if refs.get(tag) == sha:
            return tag
    return resolve(date[:7].replace("-", "."), list(refs))


def read_tag_refs(path: Path) -> dict[str, str]:
    """Parse a successful git ls-remote --refs tag query."""
    refs: dict[str, str] = {}
    for line in path.read_text().splitlines():
        sha, ref = line.split()
        if not re.fullmatch(r"[0-9a-f]{40}", sha) or not ref.startswith("refs/tags/"):
            raise ValueError("unexpected remote tag reference")
        name = ref.removeprefix("refs/tags/")
        if name in refs and refs[name] != sha:
            raise ValueError(f"ambiguous remote tag {name}")
        refs[name] = sha
    return refs


def prepare_candidate(version: str, date: str, root: Path) -> str:
    """Create the same metadata-only commit for each checkout of the same source."""
    def git(*args: str, env: dict[str, str] | None = None) -> str:
        return subprocess.run(
            ["git", *args], cwd=root, env=env, check=True,
            capture_output=True, text=True,
        ).stdout.strip()

    base = git("rev-parse", "HEAD")
    if git("status", "--porcelain"):
        raise ValueError("release candidate checkout is not clean")
    manifest, changelog = root / "plugin.yaml", root / "CHANGELOG.md"
    normalized = normalize(version)
    current = _synchronized_version(manifest, changelog)
    if current == normalized:
        return base
    stamp(normalized, manifest, changelog, date=date)
    if plan(manifest, changelog, [], base)["normalized"] != normalized:
        raise ValueError("candidate version does not match its metadata")
    git("add", "--", "plugin.yaml", "CHANGELOG.md")
    timestamp = git("show", "-s", "--format=%ct", base)
    env = dict(
        os.environ,
        GIT_AUTHOR_NAME="github-actions[bot]",
        GIT_AUTHOR_EMAIL="41898282+github-actions[bot]@users.noreply.github.com",
        GIT_COMMITTER_NAME="github-actions[bot]",
        GIT_COMMITTER_EMAIL="41898282+github-actions[bot]@users.noreply.github.com",
        GIT_AUTHOR_DATE=f"@{timestamp} +0000",
        GIT_COMMITTER_DATE=f"@{timestamp} +0000",
    )
    git("-c", "commit.gpgsign=false", "commit", "-m",
        f"chore(dev): stamp {normalized}", env=env)
    return git("rev-parse", "HEAD")


def _main_classify() -> int:
    tag = os.environ.get("DEV_RELEASE_TAG", "")
    sha = os.environ.get("COMMIT_SHA", "")
    try:
        fields = classify(tag, sha)
    except ValueError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 2
    for key, value in fields.items():
        print(f"{key}={value}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="mode")

    p_resolve = sub.add_parser("resolve", help="next unused dev tag for a month")
    p_resolve.add_argument("--month", default=None, help="YYYY.MM (default: current UTC month)")
    p_resolve.add_argument("--tags", default=None,
                           help="file with existing tags, one per line (default: stdin)")

    p_validate = sub.add_parser("validate", help="check a committed version against a tag")
    p_validate.add_argument("--version", required=True)
    p_validate.add_argument("--tag", required=True)

    p_stamp = sub.add_parser("stamp", help="rewrite plugin.yaml version + changelog heading")
    p_stamp.add_argument("--version", required=True)
    p_stamp.add_argument("--manifest", default="plugin.yaml")
    p_stamp.add_argument("--changelog", default="CHANGELOG.md")

    p_normalize = sub.add_parser("normalize", help="print the PEP 440 normalization")
    p_normalize.add_argument("value")

    p_tag = sub.add_parser("tag-from-version", help="print the padded dev tag for a version")
    p_tag.add_argument("--version", required=True)

    p_plan = sub.add_parser("plan", help="derive the dev release plan from committed metadata")
    p_plan.add_argument("--manifest", default="plugin.yaml")
    p_plan.add_argument("--changelog", default="CHANGELOG.md")
    p_plan.add_argument("--tags-file", default=None,
                        help="file with existing tags, one per line (default: stdin)")

    p_stable = sub.add_parser("check-stable", help="validate stable-channel metadata")
    p_stable.add_argument("--manifest", default="plugin.yaml")
    p_stable.add_argument("--changelog", default="CHANGELOG.md")

    p_auto = sub.add_parser("auto-plan", help="choose a dev tag using remote tag targets")
    p_auto.add_argument("--refs-file", required=True)
    p_auto.add_argument("--date", required=True)
    p_prepare = sub.add_parser("prepare", help="stamp a deterministic candidate commit")
    p_prepare.add_argument("--version", required=True)
    p_prepare.add_argument("--date", required=True)

    args = parser.parse_args(argv)
    try:
        if args.mode is None or args.mode == "classify":
            return _main_classify()
        if args.mode == "check-stable":
            print(require_stable(Path(args.manifest), Path(args.changelog)))
            return 0
        if args.mode == "auto-plan":
            print(automatic_tag(
                Path("plugin.yaml"), Path("CHANGELOG.md"),
                read_tag_refs(Path(args.refs_file)), os.environ.get("COMMIT_SHA", ""), args.date,
            ))
            return 0
        if args.mode == "prepare":
            print(prepare_candidate(args.version, args.date, Path.cwd()))
            return 0
        if args.mode == "resolve":
            tags = (Path(args.tags).read_text().splitlines() if args.tags
                    else sys.stdin.read().splitlines())
            print(resolve(args.month, tags))
            return 0
        if args.mode == "validate":
            validate(args.version, args.tag)
            return 0
        if args.mode == "stamp":
            stamp(args.version, Path(args.manifest), Path(args.changelog))
            return 0
        if args.mode == "normalize":
            print(normalize(args.value))
            return 0
        if args.mode == "tag-from-version":
            print(tag_from_version(args.version))
            return 0
        if args.mode == "plan":
            tags = (Path(args.tags_file).read_text().splitlines() if args.tags_file
                    else sys.stdin.read().splitlines())
            fields = plan(Path(args.manifest), Path(args.changelog), tags,
                          os.environ.get("COMMIT_SHA", ""))
            for key, value in fields.items():
                print(f"{key}={value}")
            return 0
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 2
    parser.error(f"unknown mode: {args.mode}")
    return 2


if __name__ == "__main__":
    sys.exit(main())