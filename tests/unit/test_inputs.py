# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Input validation: every refusal is decision "error" / E_INPUT without an engine call."""

from __future__ import annotations

import json

import pytest

from conftest import FakeEngine, ok, shift_rule
from vera_verifier.core import check_action_json, check_action_mapping
from vera_verifier.inputs import (
    MAX_PARAMS,
    InputError,
    normalize_rules,
    parse_json_field,
    to_typed_value,
)

RULE = shift_rule("max-12h", 12)


async def via_json(params="{}", facts="{}", rules=None, action_type="set_shift", engine=None):
    engine = engine or FakeEngine(block=ok("PASS"), ask=ok("PASS"))
    rules_json = json.dumps([RULE]) if rules is None else rules
    result = await check_action_json(
        engine,
        action_type=action_type,
        params_json=params,
        facts_json=facts,
        rules_json=rules_json,
    )
    return result, engine


async def assert_refused(text_fragment: str, **kw):
    result, engine = await via_json(**kw)
    assert (result.decision, result.reason_code, result.error_code) == (
        "error", "invalid_input", "E_INPUT"
    ), result
    assert text_fragment in result.error_message, result.error_message
    assert engine.requests == []


# ------------------------------------------------------------------ value forms


@pytest.mark.parametrize(
    ("raw", "typed"),
    [
        (True, {"type": "bool", "value": True}),
        (False, {"type": "bool", "value": False}),
        (13, {"type": "int", "value": 13}),
        (-2, {"type": "int", "value": -2}),
        ("anna", {"type": "string", "value": "anna"}),
        ({"type": "int", "value": 5}, {"type": "int", "value": 5}),
        ({"type": "duration", "value": 3600}, {"type": "duration", "value": 3600}),
        (
            {"type": "money", "value": {"amount_minor": 1999, "currency": "EUR"}},
            {"type": "money", "value": {"amount_minor": 1999, "currency": "EUR"}},
        ),
        (
            {"type": "timestamp", "value": "2026-12-12T08:00:00Z"},
            {"type": "timestamp", "value": "2026-12-12T08:00:00Z"},
        ),
        (
            {"type": "timestamp", "value": "2026-12-12T09:00:00.250+01:00"},
            {"type": "timestamp", "value": "2026-12-12T09:00:00.250+01:00"},
        ),
        ({"type": "string", "value": "12"}, {"type": "string", "value": "12"}),
    ],
)
def test_friendly_values(raw, typed):
    assert to_typed_value("x", raw) == typed


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        (12.5, "floats are not accepted"),
        (12.0, "floats are not accepted"),
        (None, "null"),
        ([1, 2], "lists"),
        ({"value": 1}, "exactly"),
        ({"type": "int", "value": 1, "unit": "h"}, "exactly"),
        ({"type": "float", "value": 1}, "type must be one of"),
        ({"type": "int", "value": True}, "int needs an integer"),
        ({"type": "int", "value": "12"}, "int needs an integer"),
        ({"type": "duration", "value": 1.5}, "floats"),
        ({"type": "bool", "value": 1}, "bool needs"),
        ({"type": "string", "value": 3}, "string needs"),
        ({"type": "money", "value": 1999}, "money needs"),
        ({"type": "money", "value": {"amount_minor": 19.99, "currency": "EUR"}}, "floats"),
        ({"type": "money", "value": {"amount_minor": 1999, "currency": "eur"}}, "ISO 4217"),
        ({"type": "money", "value": {"amount_minor": 1999}}, "money needs"),
        ({"type": "timestamp", "value": "2026-12-12T08:00:00"}, "with an offset"),
        ({"type": "timestamp", "value": "2026-12-12"}, "with an offset"),
        ({"type": "timestamp", "value": "2026-13-12T08:00:00Z"}, "not a valid date-time"),
        ({"type": "timestamp", "value": 1765526400}, "with an offset"),
    ],
)
def test_refused_values(raw, fragment):
    with pytest.raises(InputError) as info:
        to_typed_value("params.x", raw)
    assert fragment in info.value.message


# ------------------------------------------------------------- JSON (gRPC path)


@pytest.mark.parametrize("number", ["12.0", "12.5", "1e3", "-0.0"])
async def test_float_in_params_json_is_refused(number):
    await assert_refused("use integers; money in minor units", params=f'{{"hours": {number}}}')


async def test_float_in_facts_json_is_refused():
    await assert_refused("floats are not accepted", facts='{"budget.left": 3.5}')


async def test_nan_is_refused():
    await assert_refused("not valid JSON here", params='{"hours": NaN}')


async def test_float_inside_a_rule_is_refused():
    rule = json.dumps([RULE]).replace('"value": 12', '"value": 12.0')
    await assert_refused("floats are not accepted", rules=rule)


async def test_timestamp_without_offset_in_params_is_refused():
    await assert_refused(
        "with an offset",
        params='{"start": {"type": "timestamp", "value": "2026-12-12T08:00:00"}}',
    )


async def test_timestamp_without_offset_in_facts_is_refused():
    await assert_refused(
        "with an offset",
        facts='{"lane.cutoff_at": {"type": "timestamp", "value": "2026-12-12T18:00:00"}}',
    )


async def test_timestamp_without_offset_in_a_rule_constant_is_refused():
    rule = {
        "rule_id": "before-cutoff",
        "constraint": {
            "op": "lt",
            "left": {"plan": "set_shift.start"},
            "right": {"const": {"type": "timestamp", "value": "2026-12-12T18:00:00"}},
        },
    }
    await assert_refused("with an offset", rules=json.dumps([rule]))


@pytest.mark.parametrize(
    ("kw", "fragment"),
    [
        ({"params": "[1]"}, "params_json must be a JSON object"),
        ({"params": "{"}, "params_json is not valid JSON"),
        ({"facts": '"x"'}, "facts_json must be a JSON object"),
        ({"rules": '{"rule_id": "x"}'}, "rules_json must be a JSON array"),
        ({"params": '{"hours": 8, "hours": 9}'}, "given twice"),
        ({"params": '{"a.b": 1}'}, "param name"),
        ({"params": '{"": 1}'}, "param name"),
        ({"facts": '{"9lives": true}'}, "fact key"),
        ({"action_type": ""}, "action_type is required"),
        ({"action_type": "set.shift"}, "action_type must start with a letter"),
        ({"action_type": "1shift"}, "action_type must start with a letter"),
        ({"rules": '[{"constraint": {}}]'}, "rule_id is required"),
        ({"rules": '[{"rule_id": "x"}]'}, "constraint is required"),
        ({"rules": '[{"rule_id": "x", "constraint": {}, "effect": "warn"}]'}, "effect must be"),
        ({"rules": '["x"]'}, "must be an object"),
        (
            {"rules": json.dumps([RULE, RULE])},
            "given twice",
        ),
        (
            {"rules": json.dumps([{**RULE, "kind": "soft", "weight": 1}])},
            "only hard rules",
        ),
    ],
)
async def test_refused_requests(kw, fragment):
    await assert_refused(fragment, **kw)


async def test_too_many_params():
    params = json.dumps({f"p{i}": i for i in range(MAX_PARAMS + 1)})
    await assert_refused("too many params", params=params)


async def test_empty_strings_mean_empty_values():
    result, engine = await via_json(params="", facts="", rules="")
    assert (result.decision, result.reason_code) == ("allow", "no_rules")


async def test_duplicate_fact_key_reaches_the_engine_as_two_facts():
    result, engine = await via_json(
        facts='{"worker.certified": true, "worker.certified": false}',
        engine=FakeEngine(block=ok("INFEASIBLE_INPUT", infeasible=("worker.certified",))),
    )
    assert (result.decision, result.reason_code) == ("undecided", "contradictory_facts")
    assert len(engine.requests[0]["facts"]) == 2


def test_duplicate_key_inside_a_nested_object_is_refused():
    with pytest.raises(InputError, match="twice"):
        parse_json_field("rules_json", '[{"rule_id": "a", "rule_id": "b"}]', "array")


# ------------------------------------------------------------- mapping (MCP path)


async def test_mapping_path_refuses_floats():
    result = await check_action_mapping(
        FakeEngine(), action_type="set_shift", params={"hours": 12.0}, rules=[RULE]
    )
    assert (result.decision, result.error_code) == ("error", "E_INPUT")
    assert "use integers" in result.error_message


async def test_mapping_path_refuses_non_object_params():
    result = await check_action_mapping(FakeEngine(), action_type="set_shift", params=[1])
    assert result.error_code == "E_INPUT"


# ------------------------------------------------------------------- rule defaults


def test_rule_defaults_and_effect_stripping():
    [rule] = normalize_rules([{"rule_id": "r", "effect": "ask", "constraint": {"op": "eq"}}])
    assert rule.effect == "ask"
    assert rule.engine_rule == {
        "rule_id": "r",
        "constraint": {"op": "eq"},
        "version": 1,
        "kind": "hard",
        "category": "general",
        "message": "r",
    }


def test_rule_fields_given_by_the_caller_are_kept():
    [rule] = normalize_rules(
        [{"rule_id": "r", "constraint": {}, "version": 3, "category": "labour", "message": "m"}]
    )
    assert rule.effect == "block"
    assert (rule.engine_rule["version"], rule.engine_rule["category"]) == (3, "labour")


async def test_request_over_256_kb_is_refused_before_sending():
    # 100 facts of 4,000 characters each: every value is within limits, the body is not.
    facts = json.dumps({f"note.n{i}": "x" * 4000 for i in range(100)})
    await assert_refused("the limit is 262144 bytes (256 KB)", facts=facts)


async def test_string_over_4096_characters_is_refused():
    await assert_refused("longer than 4096", params=json.dumps({"note": "x" * 4097}))
