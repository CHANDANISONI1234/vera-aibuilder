# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Tiny client SDK for the VERA verifier gRPC node (``VeraVerifier/CheckAction``).

Example::

    from vera_verifier_client import VeraVerifierClient

    with VeraVerifierClient("localhost:8061") as client:
        answer = client.check_action(
            "set_shift",
            params={"hours": 11},
            rules=[{"rule_id": "max-12h", "effect": "block",
                    "constraint": {"op": "le", "left": {"plan": "set_shift.hours"},
                                   "right": {"const": {"type": "int", "value": 12}}}}],
        )
        print(answer["decision"])   # allow | block | needs_approval | undecided | error

Only ``grpcio`` and ``protobuf`` are needed. Floats in params or facts are refused by
the server (use integers; money in minor units).
"""

from __future__ import annotations

import json
from typing import Any

import grpc

from ._proto import model_pb2, model_pb2_grpc

__all__ = ["VeraVerifierClient", "build_request", "response_to_dict", "model_pb2"]
__version__ = "0.1.0"


def _dump(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def build_request(
    action_type: str,
    params: dict[str, Any] | str | None = None,
    facts: dict[str, Any] | str | None = None,
    rules: list[dict[str, Any]] | str | None = None,
    request_id: str = "",
) -> model_pb2.CheckActionRequest:
    """Build the protobuf request; dicts/lists are JSON-encoded, strings pass as is."""
    return model_pb2.CheckActionRequest(
        request_id=request_id,
        action_type=action_type,
        params_json=_dump(params if params is not None else {}),
        facts_json=_dump(facts if facts is not None else {}),
        rules_json=_dump(rules if rules is not None else []),
    )


def response_to_dict(response: model_pb2.CheckActionResponse) -> dict[str, Any]:
    """Turn the protobuf response into a plain dict (``engine_verdicts`` decoded)."""
    try:
        verdicts = json.loads(response.engine_verdicts_json or "{}")
    except ValueError:
        verdicts = {}
    return {
        "request_id": response.request_id,
        "decision": response.decision,
        "reason_code": response.reason_code,
        "explanation": response.explanation,
        "blocking_rule_ids": list(response.blocking_rule_ids),
        "approval_rule_ids": list(response.approval_rule_ids),
        "engine_verdicts": verdicts,
        "error_code": response.error_code,
        "error_message": response.error_message,
        "rule_set_hash": response.rule_set_hash,
        "latency_ms": response.latency_ms,
    }


class VeraVerifierClient:
    """Blocking client. Thread-safe; reuse one instance."""

    def __init__(
        self,
        target: str = "localhost:8061",
        *,
        timeout_s: float = 15.0,
        channel: grpc.Channel | None = None,
    ) -> None:
        self._own_channel = channel is None
        self._channel = channel or grpc.insecure_channel(target)
        self._stub = model_pb2_grpc.VeraVerifierStub(self._channel)
        self._timeout_s = timeout_s

    def check_action(
        self,
        action_type: str,
        params: dict[str, Any] | str | None = None,
        facts: dict[str, Any] | str | None = None,
        rules: list[dict[str, Any]] | str | None = None,
        request_id: str = "",
    ) -> dict[str, Any]:
        """Ask "may this action run?" and return the answer as a dict."""
        request = build_request(action_type, params, facts, rules, request_id)
        return response_to_dict(self._stub.CheckAction(request, timeout=self._timeout_s))

    def send(self, request: model_pb2.CheckActionRequest) -> dict[str, Any]:
        """Send a ready-made protobuf request (e.g. one line of a pipeline's test data)."""
        return response_to_dict(self._stub.CheckAction(request, timeout=self._timeout_s))

    def close(self) -> None:
        if self._own_channel:
            self._channel.close()

    def __enter__(self) -> VeraVerifierClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
