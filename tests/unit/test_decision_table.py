# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Every row of the decision table, with a mocked engine."""

from __future__ import annotations

import pytest

from conftest import FakeEngine, err, hours_engine, ok, shift_rule
from vera_verifier.core import CheckActionInput, check_action, decide, rule_set_hash
from vera_verifier.inputs import normalize_rules

BLOCK_RULE = shift_rule("max-12h", 12, "block")
ASK_RULE = shift_rule("approve-10h", 10, "ask")
CONTRACT_VIOLATION = [
    {"code": "RULE_UNKNOWN_PLAN_KEY", "rule": "approve-10h@1", "keys": ["set_shift.hourz"]}
]


async def run(engine: FakeEngine, rules=None, params=None, facts=None, request_id="r1"):
    return await check_action(
        CheckActionInput(
            action_type="set_shift",
            params=list((params if params is not None else {"hours": 8}).items()),
            facts=list((facts or {}).items()),
            rules=[BLOCK_RULE, ASK_RULE] if rules is None else rules,
            request_id=request_id,
        ),
        engine,
    )


# ------------------------------------------------------------------ row 1: errors


async def test_row1_transport_error_is_engine_unavailable():
    r = await run(FakeEngine(block=err("ENGINE_UNAVAILABLE", "refused"), ask=ok("PASS")))
    assert (r.decision, r.reason_code, r.error_code) == (
        "error", "engine_unavailable", "ENGINE_UNAVAILABLE"
    )
    assert "refused" in r.error_message


async def test_row1_5xx_with_engine_code_wins_over_a_block_fail():
    r = await run(FakeEngine(block=ok("FAIL", violated=("max-12h",)), ask=err("E5001", "x", 503)))
    assert (r.decision, r.reason_code, r.error_code) == ("error", "engine_error", "E5001")
    assert r.blocking_rule_ids == [] and r.approval_rule_ids == []
    assert r.engine_verdicts["block"]["verdict"] == "FAIL"  # detail is kept


async def test_row1_4xx_carries_engine_code_and_message():
    r = await run(FakeEngine(block=err("E2002", "cannot compare int with string", 422), ask=ok("PASS")))
    assert (r.decision, r.reason_code, r.error_code) == (
        "error", "engine_rejected_request", "E2002"
    )
    assert r.error_message == "cannot compare int with string"


async def test_row1_server_error_reported_before_a_4xx():
    r = await run(FakeEngine(block=err("E1001", "bad", 422), ask=err("ENGINE_UNAVAILABLE", "down")))
    assert r.error_code == "ENGINE_UNAVAILABLE"


# ------------------------------------------------------------------ row 2: block


async def test_row2_block_fail_blocks():
    r = await run(FakeEngine(block=ok("FAIL", violated=("max-12h",)), ask=ok("FAIL", violated=("approve-10h",))))
    assert (r.decision, r.reason_code) == ("block", "block_rule_violated")
    assert r.blocking_rule_ids == ["max-12h"]
    assert r.approval_rule_ids == ["approve-10h"]  # informative; decision is block
    assert "max-12h" in r.explanation


async def test_row2_block_fail_wins_over_contract_violation_in_ask():
    r = await run(FakeEngine(block=ok("FAIL", violated=("max-12h",)), ask=ok("UNDECIDED", contract=CONTRACT_VIOLATION)))
    assert r.decision == "block"


# -------------------------------------------------------------- row 3: undecided


@pytest.mark.parametrize(
    ("block", "reason"),
    [
        (ok("UNDECIDED"), "engine_undecided"),
        (ok("INFEASIBLE_INPUT", infeasible=("worker.certified",)), "contradictory_facts"),
        (ok("UNDECIDED", timed_out=True), "solver_timeout"),
        (ok("UNDECIDED", contract=CONTRACT_VIOLATION), "plan_key_mismatch"),
    ],
)
async def test_row3_block_not_decided(block, reason):
    r = await run(FakeEngine(block=block, ask=ok("PASS")))
    assert (r.decision, r.reason_code) == ("undecided", reason)
    assert r.explanation.startswith("Undecided (treat as not allowed)")


async def test_row3_contract_violation_in_ask_call_is_undecided():
    r = await run(FakeEngine(block=ok("PASS"), ask=ok("UNDECIDED", contract=CONTRACT_VIOLATION)))
    assert (r.decision, r.reason_code) == ("undecided", "plan_key_mismatch")
    assert "set_shift.hourz" in r.explanation


async def test_row3_beats_row4():
    r = await run(FakeEngine(block=ok("UNDECIDED"), ask=ok("FAIL", violated=("approve-10h",))))
    assert r.decision == "undecided"


# ----------------------------------------------------------- row 4: ask violated


async def test_row4_ask_fail_needs_approval():
    r = await run(FakeEngine(block=ok("PASS"), ask=ok("FAIL", violated=("approve-10h",))))
    assert (r.decision, r.reason_code) == ("needs_approval", "approval_required")
    assert r.approval_rule_ids == ["approve-10h"] and r.blocking_rule_ids == []


async def test_row4_with_only_ask_rules():
    engine = FakeEngine(ask=ok("FAIL", violated=("approve-10h",)))
    r = await run(engine, rules=[ASK_RULE])
    assert r.decision == "needs_approval"
    assert list(engine.by_set()) == ["ask"]


# ------------------------------------------------------- row 5: ask not decided


@pytest.mark.parametrize(
    ("ask", "reason"),
    [(ok("UNDECIDED"), "engine_undecided"), (ok("INFEASIBLE_INPUT"), "contradictory_facts")],
)
async def test_row5_ask_not_decided(ask, reason):
    r = await run(FakeEngine(block=ok("PASS"), ask=ask))
    assert (r.decision, r.reason_code) == ("undecided", reason)


# ------------------------------------------------------------------ row 6: allow


async def test_row6_all_pass_allows():
    r = await run(FakeEngine(block=ok("PASS"), ask=ok("PASS")))
    assert (r.decision, r.reason_code, r.error_code) == ("allow", "rules_satisfied", "")
    assert set(r.engine_verdicts) == {"block", "ask"}


async def test_row6_no_rules_allows_without_calling_the_engine():
    engine = FakeEngine()
    r = await run(engine, rules=[])
    assert (r.decision, r.reason_code) == ("allow", "no_rules")
    assert "no_rules" in r.explanation and "no rules" in r.explanation
    assert engine.requests == [] and r.rule_set_hash == ""


async def test_only_block_rules_make_one_call():
    engine = FakeEngine(block=ok("PASS"))
    r = await run(engine, rules=[BLOCK_RULE])
    assert r.decision == "allow" and list(engine.by_set()) == ["block"]


# --------------------------------------------------------- what is sent, and how


async def test_two_calls_share_plan_facts_and_strict_contract():
    engine = FakeEngine(block=ok("PASS"), ask=ok("PASS"))
    await run(engine, params={"hours": 8, "worker": "anna"}, facts={"worker.certified": True})
    sent = engine.by_set()
    block, ask = sent["block"], sent["ask"]
    assert [r["rule_id"] for r in block["rules"]] == ["max-12h"]
    assert [r["rule_id"] for r in ask["rules"]] == ["approve-10h"]
    keys = ["action.set_shift", "set_shift.hours", "set_shift.worker"]
    for req in (block, ask):
        assert req["plan_contract"] == {"version": 1, "declared_keys": keys, "known_keys": keys}
        assert all("effect" not in rule for rule in req["rules"])
        assert req["facts"] == [{"key": "worker.certified", "type": "bool", "value": True}]
        action = req["plan"]["actions"][0]
        assert action["action_type"] == "set_shift"
        assert action["params"] == {
            "hours": {"type": "int", "value": 8},
            "worker": {"type": "string", "value": "anna"},
        }
    assert block["plan"]["actions"] == ask["plan"]["actions"]


async def test_contract_has_only_the_action_key_without_params():
    engine = FakeEngine(block=ok("PASS"), ask=ok("PASS"))
    await run(engine, params={})
    keys = engine.by_set()["block"]["plan_contract"]["declared_keys"]
    assert keys == ["action.set_shift"]


async def test_the_two_calls_run_in_parallel():
    engine = FakeEngine(block=ok("PASS"), ask=ok("PASS"), barrier=True)
    r = await run(engine)  # the barrier times out unless both calls are in flight together
    assert r.decision == "allow"


async def test_hours_scenario_with_fake_engine(shift_rules):
    expected = {8: "allow", 11: "needs_approval", 13: "block", None: "undecided"}
    for hours, decision in expected.items():
        params = {} if hours is None else {"hours": hours}
        r = await run(hours_engine(), rules=shift_rules, params=params)
        assert r.decision == decision, (hours, r)


async def test_request_id_is_echoed_or_generated():
    r = await run(FakeEngine(), rules=[], request_id="abc")
    assert r.request_id == "abc"
    r = await run(FakeEngine(), rules=[], request_id="")
    assert len(r.request_id) == 32


def test_rule_set_hash_ignores_order_and_includes_effect():
    a = normalize_rules([BLOCK_RULE, ASK_RULE])
    b = normalize_rules([ASK_RULE, BLOCK_RULE])
    assert rule_set_hash(a) == rule_set_hash(b)
    flipped = normalize_rules([BLOCK_RULE, {**ASK_RULE, "effect": "block"}])
    assert rule_set_hash(flipped) != rule_set_hash(a)
    assert rule_set_hash(a).startswith("sha256:")


def test_decide_is_pure_for_missing_sets():
    assert decide(None, None)[0:2] == ("allow", "no_rules")
    assert decide(ok("PASS"), None)[0:2] == ("allow", "rules_satisfied")


async def test_edge_timeout_is_engine_unavailable_reason_with_its_code():
    r = await run(FakeEngine(block=err("ENGINE_TIMEOUT", "slow", 504), ask=ok("PASS")))
    assert (r.decision, r.reason_code, r.error_code) == (
        "error", "engine_unavailable", "ENGINE_TIMEOUT"
    )


async def test_edge_auth_error_is_reported_with_its_code():
    r = await run(FakeEngine(block=err("AUTH_INVALID", "unknown key", 401), ask=ok("PASS")))
    assert (r.decision, r.reason_code, r.error_code) == (
        "error", "engine_rejected_request", "AUTH_INVALID"
    )
