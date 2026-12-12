# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Turn the friendly CheckAction inputs into the engine's typed values.

Everything here is pure and synchronous. Any problem raises :class:`InputError`
(error code ``E_INPUT``) before the engine is called.

Friendly value rules:

* a bare JSON ``true``/``false`` is a ``bool``, a bare integer is an ``int``,
  a bare string is a ``string``;
* anything else must be a typed object ``{"type": ..., "value": ...}`` with type
  ``bool``, ``int``, ``string``, ``money``, ``timestamp`` or ``duration``;
* floats are refused everywhere (use integers; money in minor units);
* a timestamp must be RFC 3339 *with* an offset (``Z`` or ``+01:00``); the engine
  would read a timestamp without one as UTC, so the wrapper refuses it.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

E_INPUT = "E_INPUT"

# Limits (documented in the README). They follow the public engine limits
# (public-interface-v1 section 7): 200 rules, 1,000 facts, strings up to 4,096
# characters, and a request body of at most 256 KB (checked in core).
MAX_PARAMS = 200
MAX_FACTS = 1000
MAX_RULES = 200
MAX_JSON_CHARS = 1_000_000  # per JSON field, before parsing
MAX_NAME_CHARS = 128
MAX_STRING_CHARS = 4096

VALUE_TYPES = ("bool", "int", "string", "money", "timestamp", "duration")

# action_type becomes the key "action.<action_type>"; a param becomes "<action_type>.<param>".
ACTION_TYPE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")
# Same dotted path the engine accepts for fact keys.
FACT_KEY_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z0-9_-]+)*$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
# RFC 3339 date-time; the offset is mandatory.
RFC3339_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?(Z|[+-]\d{2}:\d{2})$"
)


class InputError(ValueError):
    """A request the wrapper refuses before calling the engine."""

    code = E_INPUT

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class NormalizedRule:
    """One rule as the engine will see it, plus the wrapper-only ``effect``."""

    rule_id: str
    effect: str  # "block" | "ask"
    engine_rule: dict[str, Any]


# ---------------------------------------------------------------- JSON parsing


def _refuse_float(text: str) -> Any:
    raise InputError(
        f"number {text} is not an integer: floats are not accepted "
        "(use integers; money in minor units)"
    )


def _refuse_constant(text: str) -> Any:
    raise InputError(f"{text} is not valid JSON here (use integers)")


def parse_json_field(field: str, text: str, kind: str) -> Any:
    """Parse a ``*_json`` string field from gRPC.

    ``kind`` is ``"object"`` or ``"array"``. An empty string means an empty value.
    Objects come back as a list of ``(key, value)`` pairs so that a key given twice
    is not silently collapsed (facts given twice go to the engine, which reports a
    contradiction; params given twice are refused).
    """
    if text is None or text.strip() == "":
        return []
    if len(text) > MAX_JSON_CHARS:
        raise InputError(f"{field} is longer than {MAX_JSON_CHARS} characters")
    try:
        value = json.loads(
            text,
            parse_float=_refuse_float,
            parse_constant=_refuse_constant,
            object_pairs_hook=_PairsObject,
        )
    except InputError as exc:
        raise InputError(f"{field}: {exc.message}") from None
    except (ValueError, RecursionError) as exc:
        raise InputError(f"{field} is not valid JSON: {exc}") from None
    if kind == "object":
        if not isinstance(value, _PairsObject):
            raise InputError(f"{field} must be a JSON object")
        return [(k, _unwrap(v)) for k, v in value.pairs]
    if not isinstance(value, list):
        raise InputError(f"{field} must be a JSON array")
    return _unwrap(value)


class _PairsObject:
    """JSON object that keeps every (key, value) pair, duplicates included."""

    __slots__ = ("pairs",)

    def __init__(self, pairs: list[tuple[str, Any]]) -> None:
        self.pairs = pairs


def _unwrap(value: Any) -> Any:
    """Turn nested _PairsObject into dicts (duplicates inside nested objects are refused)."""
    if isinstance(value, _PairsObject):
        out: dict[str, Any] = {}
        for k, v in value.pairs:
            if k in out:
                raise InputError(f"key {k!r} appears twice in one JSON object")
            out[k] = _unwrap(v)
        return out
    if isinstance(value, list):
        return [_unwrap(v) for v in value]
    return value


def pairs_from_mapping(field: str, value: Any) -> list[tuple[str, Any]]:
    """Accept an already-parsed mapping (MCP path) as a list of pairs."""
    if value is None:
        return []
    if not isinstance(value, dict):
        raise InputError(f"{field} must be an object mapping name to value")
    return list(value.items())


def refuse_floats(field: str, value: Any, path: str = "") -> None:
    """Raise when ``value`` contains a float anywhere (MCP path; gRPC refuses at parse)."""
    if isinstance(value, float):
        shown = "nan" if math.isnan(value) else repr(value)
        raise InputError(
            f"{field}{path}: {shown} is not an integer: floats are not accepted "
            "(use integers; money in minor units)"
        )
    if isinstance(value, dict):
        for k, v in value.items():
            refuse_floats(field, v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            refuse_floats(field, v, f"{path}[{i}]")


# ----------------------------------------------------------------- typed values


def _check_timestamp(where: str, value: Any) -> str:
    if not isinstance(value, str) or not RFC3339_RE.match(value):
        raise InputError(
            f"{where}: timestamp must be an RFC 3339 string with an offset, "
            "for example 2026-12-12T08:00:00Z or 2026-12-12T09:00:00+01:00"
        )
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise InputError(f"{where}: {value!r} is not a valid date-time") from None
    return value


def to_typed_value(where: str, raw: Any) -> dict[str, Any]:
    """Convert one friendly value into the engine's ``{"type", "value"}`` object."""
    refuse_floats(where, raw)
    if isinstance(raw, bool):
        return {"type": "bool", "value": raw}
    if isinstance(raw, int):
        return {"type": "int", "value": raw}
    if isinstance(raw, str):
        _check_string(where, raw)
        return {"type": "string", "value": raw}
    if raw is None:
        raise InputError(f"{where}: null is not a value (leave the name out instead)")
    if isinstance(raw, list):
        raise InputError(f"{where}: lists are not supported as values")
    if not isinstance(raw, dict):
        raise InputError(f"{where}: unsupported value")
    extra = set(raw) - {"type", "value"}
    if "type" not in raw or "value" not in raw or extra:
        raise InputError(
            f"{where}: an object value must be exactly {{\"type\": ..., \"value\": ...}}"
        )
    vtype, value = raw["type"], raw["value"]
    if vtype not in VALUE_TYPES:
        raise InputError(f"{where}: type must be one of {', '.join(VALUE_TYPES)}")
    match vtype:
        case "bool":
            if not isinstance(value, bool):
                raise InputError(f"{where}: bool needs true or false")
        case "int" | "duration":
            if isinstance(value, bool) or not isinstance(value, int):
                unit = " (seconds)" if vtype == "duration" else ""
                raise InputError(f"{where}: {vtype} needs an integer{unit}")
        case "string":
            if not isinstance(value, str):
                raise InputError(f"{where}: string needs a string")
            _check_string(where, value)
        case "money":
            if not isinstance(value, dict) or set(value) != {"amount_minor", "currency"}:
                raise InputError(
                    f"{where}: money needs {{\"amount_minor\": <integer>, \"currency\": \"EUR\"}}"
                )
            amount, currency = value["amount_minor"], value["currency"]
            if isinstance(amount, bool) or not isinstance(amount, int):
                raise InputError(f"{where}: money amount_minor must be an integer (minor units)")
            if not isinstance(currency, str) or not CURRENCY_RE.match(currency):
                raise InputError(f"{where}: money currency must be a 3-letter ISO 4217 code")
        case "timestamp":
            _check_timestamp(where, value)
    return {"type": vtype, "value": value}


def _check_string(where: str, value: str) -> None:
    if len(value) > MAX_STRING_CHARS:
        raise InputError(f"{where}: string longer than {MAX_STRING_CHARS} characters")


# ----------------------------------------------------------------------- action


def check_action_type(action_type: Any) -> str:
    """Return the action type, or refuse it."""
    if not isinstance(action_type, str) or not action_type:
        raise InputError("action_type is required")
    if len(action_type) > MAX_NAME_CHARS or not ACTION_TYPE_RE.match(action_type):
        raise InputError(
            "action_type must start with a letter and hold only letters, digits and _"
        )
    return action_type


def normalize_params(pairs: list[tuple[str, Any]]) -> dict[str, dict[str, Any]]:
    """Validate the action's params and return ``name -> typed value``."""
    if len(pairs) > MAX_PARAMS:
        raise InputError(f"too many params (limit {MAX_PARAMS})")
    out: dict[str, dict[str, Any]] = {}
    for name, raw in pairs:
        if len(name) > MAX_NAME_CHARS or not PARAM_NAME_RE.match(name):
            raise InputError(
                f"param name {name!r} must start with a letter or _ and hold only "
                "letters, digits, _ and -"
            )
        if name in out:
            raise InputError(f"param {name!r} is given twice")
        out[name] = to_typed_value(f"params.{name}", raw)
    return out


def normalize_facts(pairs: list[tuple[str, Any]]) -> list[dict[str, Any]]:
    """Validate facts and return engine facts.

    A key given twice is passed through as two facts: if the values differ the
    engine answers INFEASIBLE_INPUT (contradictory facts).
    """
    if len(pairs) > MAX_FACTS:
        raise InputError(f"too many facts (limit {MAX_FACTS})")
    facts: list[dict[str, Any]] = []
    for key, raw in pairs:
        if len(key) > MAX_NAME_CHARS * 2 or not FACT_KEY_RE.match(key):
            raise InputError(
                f"fact key {key!r} must be a dotted name such as worker.certified"
            )
        typed = to_typed_value(f"facts.{key}", raw)
        facts.append({"key": key, **typed})
    return facts


# ------------------------------------------------------------------------ rules

RULE_DEFAULTS = {"version": 1, "kind": "hard", "category": "general"}
EFFECTS = ("block", "ask")


def normalize_rules(rules: Any) -> list[NormalizedRule]:
    """Validate rules, strip ``effect`` and fill the friendly defaults.

    Defaults: ``version`` 1, ``kind`` "hard", ``category`` "general", ``message``
    the rule id. Soft rules are refused: they never gate an action.
    """
    if rules is None:
        return []
    if not isinstance(rules, list):
        raise InputError("rules must be a JSON array of rule objects")
    if len(rules) > MAX_RULES:
        raise InputError(f"too many rules (limit {MAX_RULES})")
    seen: set[str] = set()
    out: list[NormalizedRule] = []
    for index, rule in enumerate(rules):
        where = f"rules[{index}]"
        if not isinstance(rule, dict):
            raise InputError(f"{where} must be an object")
        refuse_floats(where, rule)
        rule_id = rule.get("rule_id")
        if not isinstance(rule_id, str) or not rule_id.strip():
            raise InputError(f"{where}: rule_id is required")
        if len(rule_id) > MAX_NAME_CHARS:
            raise InputError(f"{where}: rule_id longer than {MAX_NAME_CHARS} characters")
        if rule_id in seen:
            raise InputError(f"rule_id {rule_id!r} is given twice")
        seen.add(rule_id)
        effect = rule.get("effect", "block")
        if effect not in EFFECTS:
            raise InputError(f"rule {rule_id!r}: effect must be \"block\" or \"ask\"")
        if "constraint" not in rule:
            raise InputError(f"rule {rule_id!r}: constraint is required")
        engine_rule = {k: v for k, v in rule.items() if k != "effect"}
        for key, default in RULE_DEFAULTS.items():
            engine_rule.setdefault(key, default)
        engine_rule.setdefault("message", rule_id)
        if engine_rule["kind"] != "hard":
            raise InputError(
                f"rule {rule_id!r}: only hard rules can gate an action "
                "(use effect \"ask\" for rules that need approval)"
            )
        _check_rule_timestamps(f"rule {rule_id!r}", engine_rule)
        out.append(NormalizedRule(rule_id=rule_id, effect=effect, engine_rule=engine_rule))
    return out


def _check_rule_timestamps(where: str, node: Any) -> None:
    """Refuse a timestamp constant without an offset anywhere inside a rule."""
    if isinstance(node, dict):
        if node.get("type") == "timestamp" and "value" in node:
            _check_timestamp(where, node["value"])
        for value in node.values():
            _check_rule_timestamps(where, value)
    elif isinstance(node, list):
        for value in node:
            _check_rule_timestamps(where, value)
