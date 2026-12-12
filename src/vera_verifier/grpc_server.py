# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""gRPC adapter (Graphene container spec: port 8061) over :mod:`vera_verifier.core`."""

from __future__ import annotations

import json
import logging

import grpc

from vera_verifier_client._proto import model_pb2, model_pb2_grpc

from .core import CheckActionResult, Engine, check_action_json

log = logging.getLogger("vera_verifier.grpc")

MAX_MESSAGE_BYTES = 8 * 1024 * 1024
INT32_MAX = 2**31 - 1


def result_to_proto(result: CheckActionResult) -> model_pb2.CheckActionResponse:
    return model_pb2.CheckActionResponse(
        request_id=result.request_id,
        decision=result.decision,
        reason_code=result.reason_code,
        explanation=result.explanation,
        blocking_rule_ids=result.blocking_rule_ids,
        approval_rule_ids=result.approval_rule_ids,
        engine_verdicts_json=json.dumps(result.engine_verdicts, ensure_ascii=False),
        error_code=result.error_code,
        error_message=result.error_message,
        rule_set_hash=result.rule_set_hash,
        latency_ms=min(result.latency_ms, INT32_MAX),
    )


class VeraVerifierServicer(model_pb2_grpc.VeraVerifierServicer):
    """``CheckAction`` always answers with status OK; problems are ``decision: "error"``."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    async def CheckAction(self, request, context):  # noqa: N802 (gRPC method name)
        result = await check_action_json(
            self._engine,
            action_type=request.action_type,
            params_json=request.params_json,
            facts_json=request.facts_json,
            rules_json=request.rules_json,
            request_id=request.request_id,
        )
        return result_to_proto(result)


def create_server(engine: Engine, address: str) -> tuple[grpc.aio.Server, int]:
    """Build (not start) the aio server; returns it and the bound port."""
    server = grpc.aio.server(
        options=[
            ("grpc.max_receive_message_length", MAX_MESSAGE_BYTES),
            ("grpc.max_send_message_length", MAX_MESSAGE_BYTES),
            # Fail loudly if the port is taken instead of silently sharing it.
            ("grpc.so_reuseport", 0),
        ]
    )
    model_pb2_grpc.add_VeraVerifierServicer_to_server(VeraVerifierServicer(engine), server)
    port = server.add_insecure_port(address)
    return server, port
