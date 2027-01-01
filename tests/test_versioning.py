"""CalVer guards: one version surface, CHANGELOG sync, runtime-comparable ordering.

The installed Hermes runtime reads the plugin ``version`` two ways: verbatim as
written (``plugins_manifest.declared_version``) and through PEP 440 for update
checks (``plugins_updates._version_is_newer`` -> ``packaging.version.Version``).
These tests keep ``plugin.yaml`` the single source of truth and prove a
``YYYY.MM.NN`` serial is ordered correctly by that same comparator.

The live manifest is never pinned to the first-release spelling: the documented
next-release bump (manifest + newest changelog entry to ``2026.12.01``) must keep
every guard green (Vera t_5822103d finding 3). The first release lives in the
static ``FIRST_RELEASE`` fixture instead.

The guards are channel-aware: the live manifest is either a stable ``YYYY.MM.NN``
release or a normalized PEP 440 dev prerelease (``YYYY.MM.N.devN``, stamped by
``scripts/release_version.py`` on the dev branch); a dev prerelease directly above
the stable release of the same slot sorts below it under PEP 440, the one
documented boundary exception to strict version descent.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import pytest
import yaml

from scripts.release_version import CALVER_RE, changelog_versions
from scripts.release_version import DEV_VERSION_RE as DEV_RELEASE_RE

REPO_ROOT = Path(__file__).resolve().parent.parent

#: The first released serial, kept as a static fixture so the live manifest can
#: move to the next valid bump without breaking a spelling pin.
FIRST_RELEASE = "2026.12.00"


def _manifest_version() -> str:
    data = yaml.safe_load((REPO_ROOT / "plugin.yaml").read_text())
    version = data["version"]
    # YAML must hand us a string: a two-digit trailing serial is not a number,
    # but a bare "2026.12" would parse as a float and lose the segment.
    assert isinstance(version, str), (
        f"plugin.yaml version must be written as a string, got {version!r}"
    )
    return version.strip()


def _changelog_versions() -> list[str]:
    return changelog_versions((REPO_ROOT / "CHANGELOG.md").read_text())


def _version_cls():
    """PEP 440 comparator, skipped only where ``packaging`` is unavailable."""
    pytest.importorskip("packaging")
    from packaging.version import Version

    return Version


def _guards_hold(manifest: str, changelog: list[str]) -> None:
    """Every release guard, parameterized so a simulated bump can be checked.

    Channel-aware: the manifest is either a stable ``YYYY.MM.NN`` release or a
    normalized PEP 440 dev prerelease (``YYYY.MM.N.devN``). The changelog is
    chronological (newest first); a dev prerelease directly above the stable
    release of the SAME slot sorts below it under PEP 440 (``2026.12.0.dev1`` <
    ``2026.12.00``) — the one documented boundary exception to strict version
    descent. Any other inversion is a failure.
    """
    assert (
        CALVER_RE.match(manifest) or DEV_RELEASE_RE.match(manifest)
    ), f"{manifest!r} is not a release version"
    assert changelog, "CHANGELOG.md must declare at least one released version"
    assert changelog[0] == manifest, (
        f"CHANGELOG.md newest entry {changelog[0]!r} != manifest {manifest!r}"
    )
    Version = _version_cls()
    for newer, older in pairwise(changelog):
        nv, ov = Version(newer), Version(older)
        if nv > ov:
            continue
        assert (nv < ov and nv.release == ov.release
                and nv.is_devrelease and not ov.is_prerelease), (
            f"{newer} does not sort above {older}"
        )


def test_manifest_version_is_calver():
    # Stable channel: YYYY.MM.NN. Dev channel: normalized PEP 440 dev
    # prerelease (scripts/release_version.py stamp). Both are CalVer-derived.
    version = _manifest_version()
    assert CALVER_RE.match(version) or DEV_RELEASE_RE.match(version), version


def test_first_release_spelling_is_calver():
    # Static fixture: the first release keeps the requested 2026.12.00 spelling.
    assert CALVER_RE.match(FIRST_RELEASE), FIRST_RELEASE


def test_live_release_passes_guards():
    _guards_hold(_manifest_version(), _changelog_versions())


def test_next_serial_bump_is_accepted():
    """The documented next release must keep every guard green.

    Vera t_5822103d finding 3: bumping only the manifest and newest changelog
    entry to ``2026.12.01`` (serial increments) used to fail because a test
    pinned the live manifest to the first-release spelling forever.
    """
    _guards_hold("2026.12.01", ["2026.12.01", FIRST_RELEASE])


def test_calver_serial_is_ordered_by_the_runtime_comparator():
    """Next-release comparison, using the same PEP 440 rule Hermes applies."""
    Version = _version_cls()
    assert Version("2026.12.01") > Version("2026.12.00")  # serial increments
    assert Version("2026.12.00") > Version("2026.11.99")  # month rollover
    assert Version("2027.01.00") > Version("2026.12.99")  # year rollover
    # Documented normalization: a zero serial equals the omitted segment, so
    # 2026.12.00 is never "less than" 2026.12 in a comparison.
    assert Version("2026.12.00") == Version("2026.12.0") == Version("2026.12")


def test_dev_prerelease_channel_boundary_ordering():
    """Dev prerelease ordering against the stable serials of the same series."""
    Version = _version_cls()
    # PEP 440: a dev prerelease sorts BELOW the stable release of its slot.
    assert Version("2026.12.0.dev1") < Version("2026.12.00")
    assert Version("2026.12.0.dev1").release == Version("2026.12.00").release
    # The next stable serial outranks every dev prerelease of earlier slots.
    assert Version("2026.12.01") > Version("2026.12.0.dev1")
    assert Version("2027.01.00") > Version("2026.12.0.dev99")
    # The padded human-facing tag form normalizes identically to the manifest form.
    assert Version("2026.12.00-dev.1") == Version("2026.12.0.dev1")


def test_dev_bump_is_accepted_by_guards():
    """A simulated dev bump keeps every guard green (channel boundary documented)."""
    _guards_hold("2026.12.0.dev2", ["2026.12.0.dev2", FIRST_RELEASE])
    _guards_hold("2027.1.0.dev1", ["2027.1.0.dev1", "2026.12.0.dev2", FIRST_RELEASE])
    # And the following stable promotion outranks it:
    Version = _version_cls()
    assert Version(FIRST_RELEASE) > Version("2026.12.0.dev2")


def test_plugin_yaml_is_the_only_version_surface():
    for name in ("plugin.yml", "plugin.json", "pyproject.toml", "setup.py", "setup.cfg"):
        assert not (REPO_ROOT / name).exists(), f"{name} would be a second version surface"
    assert "__version__" not in (REPO_ROOT / "memtrace_rail" / "__init__.py").read_text()

@pytest.mark.parametrize("newest,older", [
    ("2026.12.0.dev3", "2026.12.0.dev4"),
    ("2026.12.0.dev4", "2026.12.0.dev4"),
])
def test_reversed_or_duplicate_dev_order_is_rejected(newest, older):
    with pytest.raises(AssertionError):
        _guards_hold(newest, [newest, older])
