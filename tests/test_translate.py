"""Translation tests: deny-with-result block, allow/miss/outage, payload shape."""

from __future__ import annotations

from memtrace_rail import translate


def test_deny_maps_to_block_carrying_reason():
    decision = {
        "permissionDecision": "deny",
        "permissionDecisionReason": "Memtrace answered via find_symbol.\n\nnpm_mcp/tools.py:106-112",
    }
    directive = translate.directive_from_decision(decision)
    assert directive is not None
    assert directive["action"] == "block"
    message = directive["message"]
    assert message.startswith("Memtrace Rail:")
    assert "npm_mcp/tools.py:106-112" in message
    assert translate.GUIDANCE in message
    assert "do not retry" in message.lower() or "instead of retrying" in message.lower()


def test_deny_without_usable_reason_fails_open():
    # The documented enforced shape is deny WITH a result (permissionDecisionReason
    # carrying the find_symbol/get_source_window text). A deny missing its reason has
    # no substitution to deliver: blocking would tell the model to "use the symbol
    # context above" when none is present (phantom success), so fail open instead --
    # the raw command runs and produces real output.
    for decision in (
        {"permissionDecision": "deny"},                       # missing reason
        {"permissionDecision": "deny", "permissionDecisionReason": ""},
        {"permissionDecision": "deny", "permissionDecisionReason": "   \n  "},
        {"permissionDecision": "deny", "permissionDecisionReason": 42},
        {"permissionDecision": "deny", "permissionDecisionReason": ["file.py:1-2"]},
    ):
        assert translate.directive_from_decision(decision) is None


def test_deny_with_blank_or_nonstring_reason_does_not_strand_the_agent():
    # Fail-open means NO directive at all: Hermes proceeds with the raw call rather
    # than delivering a block whose promised context is absent.
    directive = translate.directive_from_decision(
        {"permissionDecision": "deny", "permissionDecisionReason": "  "}
    )
    assert directive is None


def test_allow_and_absent_decision_map_to_no_directive():
    assert translate.directive_from_decision({"permissionDecision": "allow"}) is None
    assert translate.directive_from_decision({}) is None  # miss shape
    assert translate.directive_from_decision(
        {"additionalContext": "some context"}
    ) is None  # nudge/observe/daemon-down shape


def test_malformed_decisions_fail_open():
    assert translate.directive_from_decision(None) is None
    assert translate.directive_from_decision("deny") is None
    assert translate.directive_from_decision(42) is None


def test_never_emits_approve_or_modify():
    for decision in (
        {"permissionDecision": "deny", "permissionDecisionReason": "x"},
        {"permissionDecision": "approve"},
        {},
    ):
        directive = translate.directive_from_decision(decision)
        if directive is not None:
            assert directive["action"] == "block"


def test_payload_shape_and_passthrough():
    command = "rg 'npm_get_proxy_host$(whoami)' \"quoted\"\nsecond line"
    payload = translate.build_route_payload(command=command, cwd="/repo/.worktrees/t_x",
                                            session_id="s1")
    assert payload["hook_event_name"] == "PreToolUse"
    assert payload["tool_name"] == "Bash"
    assert payload["cwd"] == "/repo/.worktrees/t_x"
    assert payload["session_id"] == "s1"
    assert payload["tool_input"]["command"] == command  # verbatim, no interpolation


def test_payload_default_session_id():
    payload = translate.build_route_payload(command="rg x", cwd="/repo")
    assert payload["session_id"] == ""
