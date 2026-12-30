"""Backend locality gate: only demonstrably local backends reach the router.

The Memtrace router resolves its index store from the attempt cwd on THIS
machine, so a docker/ssh/modal/device backend -- or an unresolvable Hermes
core -- must pass through with zero backend contact (conservative
fail-open), never a local graph lookup.
"""

from __future__ import annotations

from memtrace_rail import backend
from memtrace_rail.plugin_hooks import make_pre_tool_call_handler
from tests.conftest import block_core_import, deny_reply, install_fake_core


def test_backend_env_type_reports_local(monkeypatch):
    install_fake_core(monkeypatch, env_type="local")
    assert backend.backend_env_type("") == "local"
    assert backend.is_local_backend("") is True


def test_backend_env_type_reports_non_local(monkeypatch):
    install_fake_core(monkeypatch, env_type="docker")
    assert backend.backend_env_type("t1") == "docker"
    assert backend.is_local_backend("t1") is False


def test_backend_env_type_bound_override_wins(monkeypatch):
    # A device-bound task never falls back to the configured (local) backend.
    install_fake_core(monkeypatch, env_type="local", overrides={"env_type": "device"})
    assert backend.backend_env_type("t1") == "device"
    assert backend.is_local_backend("t1") is False


def test_backend_env_type_unknown_when_core_unimportable(monkeypatch):
    block_core_import(monkeypatch)
    assert backend.backend_env_type("") == ""
    assert backend.is_local_backend("") is False


def test_docker_backend_dispatch_passes_through_without_router_contact(
    fake_router, monkeypatch
):
    install_fake_core(monkeypatch, env_type="docker")
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(tool_name="terminal", args={"command": "rg foo"}, task_id="t1") is None
    assert router.calls() == []


def test_device_backend_dispatch_passes_through(fake_router, monkeypatch):
    install_fake_core(monkeypatch, env_type="local", overrides={"env_type": "device"})
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(tool_name="terminal", args={"command": "rg foo"}, task_id="t1") is None
    assert router.calls() == []


def test_unknown_core_dispatch_passes_through(fake_router, monkeypatch):
    block_core_import(monkeypatch)
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("x")) as router:
        assert handler(tool_name="terminal", args={"command": "rg foo"}, task_id="") is None
    assert router.calls() == []


def test_local_backend_dispatch_still_blocks(fake_router, monkeypatch):
    # The locality gate must not regress the proven hit path: a local backend
    # forwards exactly as before and the deny directive survives.
    install_fake_core(monkeypatch, env_type="local")
    handler = make_pre_tool_call_handler()
    with fake_router(reply=deny_reply("Memtrace (find_symbol) result:\npregate.py:49-71")) as router:
        directive = handler(tool_name="terminal", args={"command": "rg foo"}, task_id="t1")
    assert directive is not None
    assert directive["action"] == "block"
    assert len(router.calls()) == 1