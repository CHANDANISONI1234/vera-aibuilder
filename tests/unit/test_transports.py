# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""gRPC node + client SDK, the web page and the MCP tool, all over one fake engine."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from fastmcp import Client

from conftest import FakeEngine, hours_engine, ok
from vera_verifier.grpc_server import create_server
from vera_verifier.mcp_server import TOOL_NAME, build_server
from vera_verifier.webui import start_webui
from vera_verifier_client import VeraVerifierClient

ROOT = Path(__file__).resolve().parents[2]


# ----------------------------------------------------------------------- gRPC


async def call_grpc(engine, **kwargs):
    server, port = create_server(engine, "127.0.0.1:0")
    await server.start()
    try:
        def call():
            with VeraVerifierClient(f"127.0.0.1:{port}", timeout_s=5) as client:
                return client.check_action(**kwargs)

        return await asyncio.to_thread(call)
    finally:
        await server.stop(grace=None)


@pytest.mark.parametrize(
    ("params", "decision"),
    [({"hours": 8}, "allow"), ({"hours": 11}, "needs_approval"),
     ({"hours": 13}, "block"), ({}, "undecided")],
)
async def test_grpc_shift_cases(shift_rules, params, decision):
    answer = await call_grpc(
        hours_engine(), action_type="set_shift", params=params, rules=shift_rules, request_id="g1"
    )
    assert answer["decision"] == decision
    assert answer["request_id"] == "g1"
    assert isinstance(answer["engine_verdicts"], dict) and "block" in answer["engine_verdicts"]
    assert answer["rule_set_hash"].startswith("sha256:")
    assert answer["latency_ms"] >= 0


async def test_grpc_block_lists_rule_ids(shift_rules):
    answer = await call_grpc(
        hours_engine(), action_type="set_shift", params={"hours": 13}, rules=shift_rules
    )
    assert answer["blocking_rule_ids"] == ["max-12h"]
    assert answer["approval_rule_ids"] == ["approve-10h"]


async def test_grpc_invalid_json_is_an_error_answer_not_a_grpc_failure():
    answer = await call_grpc(
        FakeEngine(), action_type="set_shift", params='{"hours": 12.5}', rules="[]"
    )
    assert (answer["decision"], answer["error_code"]) == ("error", "E_INPUT")


async def test_grpc_no_rules_allows():
    answer = await call_grpc(FakeEngine(), action_type="set_shift", params={"hours": 30})
    assert (answer["decision"], answer["reason_code"]) == ("allow", "no_rules")


# ------------------------------------------------------------------- web page


async def test_web_page():
    engine = FakeEngine(block=ok("PASS"), ask=ok("FAIL", violated=("approve-10h",)))
    httpd = start_webui(engine, asyncio.get_running_loop(), "127.0.0.1", 0, "engine.test", 5)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def fetch(path, data=None):
        req = urllib.request.Request(
            base + path,
            data=None if data is None else json.dumps(data).encode(),
            headers={"content-type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                return res.status, res.read().decode()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode()

    try:
        status, page = await asyncio.to_thread(fetch, "/")
        assert status == 200 and "CheckAction" in page and "engine.test" in page
        status, health = await asyncio.to_thread(fetch, "/healthz")
        assert status == 200 and json.loads(health)["status"] == "ok"
        rules = json.dumps([
            {"rule_id": "max-12h", "constraint": {}},
            {"rule_id": "approve-10h", "effect": "ask", "constraint": {}},
        ])
        status, text = await asyncio.to_thread(
            fetch, "/api/check",
            {"action_type": "set_shift", "params_json": '{"hours": 11}', "rules_json": rules},
        )
        answer = json.loads(text)
        assert status == 200 and answer["decision"] == "needs_approval"
        status, _ = await asyncio.to_thread(fetch, "/nope")
        assert status == 404
    finally:
        httpd.shutdown()
        httpd.server_close()


# ------------------------------------------------------------------------ MCP


async def test_mcp_tool_listed_with_schema_matching_the_descriptor():
    server = build_server(engine=FakeEngine())
    async with Client(server) as client:
        tools = await client.list_tools()
    [tool] = [t for t in tools if t.name == TOOL_NAME]
    descriptor = json.loads((ROOT / "mcp" / "check_action.tool.json").read_text())
    assert descriptor["name"] == tool.name
    assert descriptor["description"] == tool.description
    assert descriptor["inputSchema"] == tool.input_schema
    assert descriptor["outputSchema"] == tool.output_schema
    assert tool.annotations.read_only_hint is True
    assert set(tool.input_schema["required"]) == {"action_type"}


async def test_mcp_tool_call_returns_structured_answer(shift_rules):
    server = build_server(engine=hours_engine())
    async with Client(server) as client:
        result = await client.call_tool(
            TOOL_NAME, {"action_type": "set_shift", "params": {"hours": 11}, "rules": shift_rules}
        )
    answer = result.structured_content
    assert answer["decision"] == "needs_approval"
    assert answer["approval_rule_ids"] == ["approve-10h"]
    assert answer["engine_verdicts"]["ask"]["verdict"] == "FAIL"


async def test_mcp_refuses_floats():
    server = build_server(engine=FakeEngine())
    async with Client(server) as client:
        result = await client.call_tool(
            TOOL_NAME, {"action_type": "set_shift", "params": {"hours": 12.0}}
        )
    assert result.structured_content["error_code"] == "E_INPUT"
