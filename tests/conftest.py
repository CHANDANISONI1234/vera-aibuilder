# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Shared helpers: a fake engine and rule/response builders."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from vera_verifier.engine import EngineOutcome


def shift_rule(rule_id: str, limit: int, effect: str | None = None, key: str = "set_shift.hours"):
    rule: dict[str, Any] = {
        "rule_id": rule_id,
        "message": f"{rule_id} message",
        "constraint": {
            "op": "le",
            "left": {"plan": key},
            "right": {"const": {"type": "int", "value": limit}},
        },
    }
    if effect is not None:
        rule["effect"] = effect
    return rule


def body(
    verdict: str,
    violated: tuple[str, ...] = (),
    contract: list[dict[str, Any]] | None = None,
    infeasible: tuple[str, ...] = (),
    timed_out: bool = False,
    explanation: str = "engine explanation",
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "verdict": verdict,
        "violated_rules": [
            {
                "rule_id": r,
                "version": 1,
                "category": "general",
                "message": f"{r} message",
                "rendered_message": f"{r} message (observed)",
                "bindings": {},
            }
            for r in violated
        ],
        "infeasible_facts": list(infeasible),
        "explanation": explanation,
        "trace": {
            "rule_set_hash": "enginehash",
            "skipped_rules": {},
            "solver": {"timed_out": timed_out},
        },
        "plan_contract_violations": contract or [],
        "plan_contract_hash": "sha256:contract",
    }


def ok(verdict: str, **kw: Any) -> EngineOutcome:
    return EngineOutcome(body=body(verdict, **kw), http_status=200)


def err(code: str, message: str = "boom", status: int | None = None) -> EngineOutcome:
    return EngineOutcome(error_code=code, error_message=message, http_status=status)


class FakeEngine:
    """Answers per rule set: ``responses["block"]`` / ``responses["ask"]``.

    A value may be an EngineOutcome or a callable taking the request.
    """

    def __init__(self, block: Any = None, ask: Any = None, barrier: bool = False) -> None:
        self.responses = {"block": block, "ask": ask}
        self.requests: list[dict[str, Any]] = []
        self._barrier = asyncio.Barrier(2) if barrier else None

    async def validate_plan(self, request: dict[str, Any]) -> EngineOutcome:
        self.requests.append(request)
        if self._barrier is not None:  # both calls must be in flight at once
            await asyncio.wait_for(self._barrier.wait(), timeout=2)
        which = request["plan"]["plan_id"].rsplit(":", 1)[1]
        answer = self.responses[which]
        if answer is None:
            raise AssertionError(f"unexpected call for the {which} set")
        return answer(request) if callable(answer) else answer

    def by_set(self) -> dict[str, dict[str, Any]]:
        return {r["plan"]["plan_id"].rsplit(":", 1)[1]: r for r in self.requests}


def hours_engine(block_limit: int = 12, ask_limit: int = 10) -> FakeEngine:
    """A fake that evaluates the two shift rules like the real engine would."""

    def judge(limit: int, rule_id: str) -> Callable[[dict[str, Any]], EngineOutcome]:
        def answer(request: dict[str, Any]) -> EngineOutcome:
            params = request["plan"]["actions"][0]["params"]
            if "hours" not in params:
                return ok(
                    "UNDECIDED",
                    contract=[
                        {"code": "RULE_UNKNOWN_PLAN_KEY", "rule": f"{rule_id}@1",
                         "keys": ["set_shift.hours"]}
                    ],
                )
            if params["hours"]["value"] > limit:
                return ok("FAIL", violated=(rule_id,))
            return ok("PASS")

        return answer

    return FakeEngine(block=judge(block_limit, "max-12h"), ask=judge(ask_limit, "approve-10h"))


@pytest.fixture
def shift_rules() -> list[dict[str, Any]]:
    return [shift_rule("max-12h", 12, "block"), shift_rule("approve-10h", 10, "ask")]
