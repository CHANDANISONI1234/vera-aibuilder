# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""CheckAction: "may this one action run?"

This is the only place with decision logic. The gRPC server, the web page and the
MCP tool are thin adapters over :func:`check_action`.

Flow: validate inputs -> split rules by ``effect`` -> one ``validate-plan`` call per
non-empty set (same plan, facts and strict plan contract), in parallel -> apply the
decision table (first match wins):

1. any transport error / 5xx -> ``error`` (ENGINE_UNAVAILABLE or the engine's code);
   any 4xx -> ``error`` with the engine's code and message
2. block verdict FAIL -> ``block``
3. block verdict UNDECIDED / INFEASIBLE_INPUT, or plan-contract violations in either
   call -> ``undecided``
4. ask verdict FAIL -> ``needs_approval``
5. ask verdict UNDECIDED / INFEASIBLE_INPUT -> ``undecided``
6. otherwise ``allow`` (no rules at all: ``allow`` with reason ``no_rules``)
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from .engine import ENGINE_UNAVAILABLE, MAX_BODY_BYTES, EngineOutcome, encode_request
from .inputs import (
    InputError,
    NormalizedRule,
    check_action_type,
    normalize_facts,
    normalize_params,
    normalize_rules,
    pairs_from_mapping,
    parse_json_field,
)

log = logging.getLogger("vera_verifier.core")

ALLOW, BLOCK, NEEDS_APPROVAL, UNDECIDED, ERROR = (
    "allow",
    "block",
    "needs_approval",
    "undecided",
    "error",
)
DECISIONS = (ALLOW, BLOCK, NEEDS_APPROVAL, UNDECIDED, ERROR)
ACTION_ID = "a1"


class Engine(Protocol):
    async def validate_plan(self, request: dict[str, Any]) -> EngineOutcome: ...


@dataclass
class CheckActionInput:
    """Inputs after transport decoding, before validation.

    ``params`` and ``facts`` are lists of ``(name, friendly value)`` pairs so that a
    key given twice in a JSON string is still visible.
    """

    action_type: Any
    params: list[tuple[str, Any]] = field(default_factory=list)
    facts: list[tuple[str, Any]] = field(default_factory=list)
    rules: Any = field(default_factory=list)
    request_id: str = ""


@dataclass
class CheckActionResult:
    """The CheckAction answer (same fields on gRPC, MCP and the web page)."""

    request_id: str
    decision: str
    reason_code: str
    explanation: str
    blocking_rule_ids: list[str] = field(default_factory=list)
    approval_rule_ids: list[str] = field(default_factory=list)
    engine_verdicts: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    error_message: str = ""
    rule_set_hash: str = ""
    latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ------------------------------------------------------------------- building


def plan_contract(action_type: str, params: dict[str, Any]) -> dict[str, Any]:
    """The strict contract sent with every call: K = action key + one key per param."""
    keys = [f"action.{action_type}"] + [f"{action_type}.{name}" for name in params]
    return {"version": 1, "declared_keys": keys, "known_keys": list(keys)}


def build_engine_request(
    action_type: str,
    params: dict[str, Any],
    facts: list[dict[str, Any]],
    rules: list[NormalizedRule],
    plan_id: str,
) -> dict[str, Any]:
    return {
        "facts": facts,
        "rules": [r.engine_rule for r in rules],
        "plan": {
            "plan_id": plan_id,
            "variables": {},
            "actions": [{"action_id": ACTION_ID, "action_type": action_type, "params": params}],
        },
        "plan_contract": plan_contract(action_type, params),
        "options": {"want_trace": True},
    }


def rule_set_hash(rules: list[NormalizedRule]) -> str:
    """sha256 over the canonical JSON of the rules, effect included, in rule_id order."""
    doc = sorted(
        ({"effect": r.effect, **r.engine_rule} for r in rules), key=lambda r: r["rule_id"]
    )
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


# ------------------------------------------------------------------- deciding


def _violated_ids(outcome: EngineOutcome | None) -> list[str]:
    if outcome is None or not outcome.ok or outcome.verdict != "FAIL":
        return []
    return [str(v.get("rule_id")) for v in outcome.body.get("violated_rules", [])]


def _violated_text(outcome: EngineOutcome) -> str:
    lines = []
    for v in outcome.body.get("violated_rules", []):
        text = v.get("rendered_message") or v.get("message") or ""
        lines.append(f"[{v.get('rule_id')}] {text}".strip())
    return "; ".join(lines)


def _contract_violations(outcome: EngineOutcome | None) -> list[dict[str, Any]]:
    if outcome is None or not outcome.ok:
        return []
    return list(outcome.body.get("plan_contract_violations") or [])


def _timed_out(outcome: EngineOutcome) -> bool:
    trace = outcome.body.get("trace") or {}
    return bool((trace.get("solver") or {}).get("timed_out"))


def summarize(outcome: EngineOutcome | None, rule_ids: list[str]) -> dict[str, Any] | None:
    """The per-call record returned in ``engine_verdicts``."""
    if outcome is None:
        return None
    if not outcome.ok:
        return {
            "rule_ids": rule_ids,
            "error_code": outcome.error_code,
            "error_message": outcome.error_message,
            "http_status": outcome.http_status,
        }
    body = outcome.body
    trace = body.get("trace") or {}
    return {
        "rule_ids": rule_ids,
        "verdict": body.get("verdict"),
        "violated_rule_ids": _violated_ids(outcome),
        "infeasible_facts": body.get("infeasible_facts", []),
        "plan_contract_violations": _contract_violations(outcome),
        "skipped_rules": trace.get("skipped_rules", {}),
        "engine_rule_set_hash": trace.get("rule_set_hash", ""),
        "plan_contract_hash": body.get("plan_contract_hash", ""),
        "explanation": body.get("explanation", ""),
    }


def _undecided_reason(outcome: EngineOutcome) -> str:
    if outcome.verdict == "INFEASIBLE_INPUT":
        return "contradictory_facts"
    if _timed_out(outcome):
        return "solver_timeout"
    return "engine_undecided"


def decide(
    block: EngineOutcome | None, ask: EngineOutcome | None
) -> tuple[str, str, str, str, str]:
    """Apply the decision table.

    Returns ``(decision, reason_code, explanation, error_code, error_message)``.
    ``None`` means that set had no rules and was not sent.
    """
    calls = [("block", block), ("ask", ask)]
    # Row 1: errors. Transport/5xx first, then 4xx; the block call wins a tie.
    failed = [(name, o) for name, o in calls if o is not None and not o.ok]
    if failed:
        name, o = next(((n, x) for n, x in failed if x.server_error), failed[0])
        if o.server_error:
            reason = (
                "engine_unavailable"
                if o.error_code in (ENGINE_UNAVAILABLE, "ENGINE_TIMEOUT")
                else "engine_error"
            )
        else:
            reason = "engine_rejected_request"
        text = f"No decision: the {name}-rule check failed ({o.error_code}): {o.error_message}"
        return ERROR, reason, text, o.error_code or ENGINE_UNAVAILABLE, o.error_message
    # Row 2: a block rule is violated.
    if block is not None and block.verdict == "FAIL":
        return BLOCK, "block_rule_violated", "Blocked: " + _violated_text(block), "", ""
    # Row 3: the block check could not decide, or a rule and the action disagree on a name.
    violations = _contract_violations(block) + _contract_violations(ask)
    if violations:
        keys = sorted({k for v in violations for k in v.get("keys", [])})
        rules = sorted({v["rule"] for v in violations if v.get("rule")})
        text = (
            "Undecided (treat as not allowed): a rule names an action key that this "
            f"action does not supply. Keys: {', '.join(keys) or '-'}"
            + (f"; rules: {', '.join(rules)}" if rules else "")
            + ". Supply the param or fix the rule."
        )
        return UNDECIDED, "plan_key_mismatch", text, "", ""
    if block is not None and block.verdict in ("UNDECIDED", "INFEASIBLE_INPUT"):
        return (
            UNDECIDED,
            _undecided_reason(block),
            "Undecided (treat as not allowed): " + block.body.get("explanation", ""),
            "",
            "",
        )
    # Row 4: an ask rule is violated.
    if ask is not None and ask.verdict == "FAIL":
        return (
            NEEDS_APPROVAL,
            "approval_required",
            "Needs approval: " + _violated_text(ask),
            "",
            "",
        )
    # Row 5: the ask check could not decide.
    if ask is not None and ask.verdict in ("UNDECIDED", "INFEASIBLE_INPUT"):
        return (
            UNDECIDED,
            _undecided_reason(ask),
            "Undecided (treat as not allowed): " + ask.body.get("explanation", ""),
            "",
            "",
        )
    # Row 6.
    if block is None and ask is None:
        return (
            ALLOW,
            "no_rules",
            "Allowed: no rules were supplied, so nothing restricts this action (no_rules).",
            "",
            "",
        )
    checked = sum(1 for o in (block, ask) if o is not None)
    return ALLOW, "rules_satisfied", f"Allowed: every rule holds ({checked} check(s)).", "", ""


# -------------------------------------------------------------------- running


def _request_id(value: Any) -> str:
    value = value if isinstance(value, str) else ""
    return value[:128] or uuid.uuid4().hex


def _invalid(request_id: str, exc: InputError, started: float) -> CheckActionResult:
    result = CheckActionResult(
        request_id=request_id,
        decision=ERROR,
        reason_code="invalid_input",
        explanation=f"No decision: the request is invalid: {exc.message}",
        error_code=exc.code,
        error_message=exc.message,
    )
    return _finish(result, started)


async def check_action_json(
    engine: Engine,
    *,
    action_type: str,
    params_json: str = "",
    facts_json: str = "",
    rules_json: str = "",
    request_id: str = "",
) -> CheckActionResult:
    """Entry point for transports that carry JSON strings (gRPC, the web page)."""
    started = time.perf_counter()
    request_id = _request_id(request_id)
    try:
        inp = CheckActionInput(
            action_type=action_type,
            params=parse_json_field("params_json", params_json, "object"),
            facts=parse_json_field("facts_json", facts_json, "object"),
            rules=parse_json_field("rules_json", rules_json, "array"),
            request_id=request_id,
        )
    except InputError as exc:
        return _invalid(request_id, exc, started)
    return await check_action(inp, engine, started=started)


async def check_action_mapping(
    engine: Engine,
    *,
    action_type: str,
    params: Any = None,
    facts: Any = None,
    rules: Any = None,
    request_id: str = "",
) -> CheckActionResult:
    """Entry point for transports that carry parsed JSON (MCP)."""
    started = time.perf_counter()
    request_id = _request_id(request_id)
    try:
        inp = CheckActionInput(
            action_type=action_type,
            params=pairs_from_mapping("params", params),
            facts=pairs_from_mapping("facts", facts),
            rules=rules if rules is not None else [],
            request_id=request_id,
        )
    except InputError as exc:
        return _invalid(request_id, exc, started)
    return await check_action(inp, engine, started=started)


async def check_action(
    inp: CheckActionInput, engine: Engine, *, started: float | None = None
) -> CheckActionResult:
    """Answer one CheckAction request. Never raises for bad input or engine trouble."""
    started = time.perf_counter() if started is None else started
    request_id = _request_id(inp.request_id)
    try:
        action_type = check_action_type(inp.action_type)
        params = normalize_params(inp.params)
        facts = normalize_facts(inp.facts)
        rules = normalize_rules(inp.rules)
    except InputError as exc:
        return _invalid(request_id, exc, started)

    block_rules = [r for r in rules if r.effect == "block"]
    ask_rules = [r for r in rules if r.effect == "ask"]
    requests: dict[str, dict[str, Any] | None] = {}
    try:
        for suffix, subset in (("block", block_rules), ("ask", ask_rules)):
            requests[suffix] = None
            if subset:
                request = build_engine_request(
                    action_type, params, facts, subset, plan_id=f"{request_id}:{suffix}"
                )
                size = len(encode_request(request))
                if size > MAX_BODY_BYTES:
                    raise InputError(
                        f"the request is {size} bytes once encoded for the engine; "
                        f"the limit is {MAX_BODY_BYTES} bytes (256 KB)"
                    )
                requests[suffix] = request
    except InputError as exc:
        return _invalid(request_id, exc, started)

    async def run(request: dict[str, Any] | None) -> EngineOutcome | None:
        return None if request is None else await engine.validate_plan(request)

    block, ask = await asyncio.gather(run(requests["block"]), run(requests["ask"]))
    decision, reason, text, error_code, error_message = decide(block, ask)
    verdicts = {}
    for name, outcome, subset in (("block", block, block_rules), ("ask", ask, ask_rules)):
        summary = summarize(outcome, [r.rule_id for r in subset])
        if summary is not None:
            verdicts[name] = summary
    result = CheckActionResult(
        request_id=request_id,
        decision=decision,
        reason_code=reason,
        explanation=text,
        # On "error" no rule lists are given: the answer is incomplete.
        blocking_rule_ids=[] if decision == ERROR else _violated_ids(block),
        approval_rule_ids=[] if decision == ERROR else _violated_ids(ask),
        engine_verdicts=verdicts,
        error_code=error_code,
        error_message=error_message,
        rule_set_hash=rule_set_hash(rules) if rules else "",
    )
    return _finish(result, started)


def _finish(result: CheckActionResult, started: float) -> CheckActionResult:
    result.latency_ms = int(round((time.perf_counter() - started) * 1000))
    log.info(
        "check_action request_id=%s decision=%s reason=%s latency_ms=%d",
        result.request_id,
        result.decision,
        result.reason_code,
        result.latency_ms,
    )
    return result
