# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""End to end against a real engine.

    VERA_INTEGRATION=1 VERA_ENGINE_URL=http://127.0.0.1:8080 uv run pytest tests/integration
    # also through a running wrapper container:
    VERA_WRAPPER_ADDR=127.0.0.1:8061 ...

The wrapper runs in this process (gRPC on a free port) and is called through the client
SDK, so the path is the real one: SDK -> gRPC -> wrapper -> engine REST.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
from pathlib import Path

import httpx
import pytest
from google.protobuf import json_format

from vera_verifier.config import Settings
from vera_verifier.engine import EngineClient
from vera_verifier.grpc_server import create_server
from vera_verifier_client import VeraVerifierClient, model_pb2

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("VERA_INTEGRATION") != "1", reason="set VERA_INTEGRATION=1 to run"
    ),
]

ENGINE_URL = os.environ.get("VERA_ENGINE_URL") or "http://127.0.0.1:8080"
WRAPPER_ADDR = os.environ.get("VERA_WRAPPER_ADDR", "")
PIPELINE = Path(__file__).resolve().parents[2] / "pipeline" / "shift-guard"
SHIFT_RULES = json.loads((PIPELINE / "shift_rules.json").read_text())
EXPECTED = json.loads((PIPELINE / "expected.json").read_text())
REQUESTS = [
    json_format.Parse(line, model_pb2.CheckActionRequest())
    for line in (PIPELINE / "requests.jsonl").read_text().splitlines()
    if line
]


class NodeThread:
    """The wrapper's gRPC node in a background thread with its own event loop."""

    def __init__(self, engine_url: str, timeout_ms: int = 5000) -> None:
        self._settings = Settings(engine_url=engine_url, timeout_ms=timeout_ms)
        self._ready = threading.Event()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._main()), daemon=True)
        self._thread.start()
        assert self._ready.wait(10), "node did not start"

    async def _main(self) -> None:
        engine = EngineClient(self._settings)
        server, self.port = create_server(engine, "127.0.0.1:0")
        await server.start()
        self._loop = asyncio.get_running_loop()
        self._stop = asyncio.Event()
        self._ready.set()
        await self._stop.wait()
        await server.stop(grace=None)
        await engine.aclose()

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.port}"

    def close(self) -> None:
        self._loop.call_soon_threadsafe(self._stop.set)
        self._thread.join(10)


@pytest.fixture(scope="module")
def client():
    node = NodeThread(ENGINE_URL)
    with VeraVerifierClient(node.address) as c:
        yield c
    node.close()


def check(client, params=None, facts=None, rules=None, action_type="set_shift"):
    return client.check_action(
        action_type, params=params, facts=facts, rules=SHIFT_RULES if rules is None else rules
    )


def test_engine_is_up():
    assert httpx.get(f"{ENGINE_URL}/healthz", timeout=5).json()["status"] == "ok"


# ------------------------------------------------- the four shift cases (pipeline)


@pytest.mark.parametrize("request_msg", REQUESTS, ids=lambda r: r.request_id)
def test_reference_pipeline_requests(client, request_msg):
    answer = client.send(request_msg)
    want = EXPECTED[request_msg.request_id]
    assert {k: answer[k] for k in want} == want, answer
    assert answer["request_id"] == request_msg.request_id
    assert answer["rule_set_hash"].startswith("sha256:")


@pytest.mark.parametrize(
    ("hours", "decision"),
    [(8, "allow"), (10, "allow"), (11, "needs_approval"), (12, "needs_approval"),
     (13, "block"), (None, "undecided")],
)
def test_shift_hours(client, hours, decision):
    answer = check(client, params={} if hours is None else {"hours": hours})
    assert answer["decision"] == decision, answer


def test_missing_hours_names_the_key(client):
    answer = check(client, params={"handyman_id": "hm_03"})
    assert answer["reason_code"] == "plan_key_mismatch"
    assert "set_shift.hours" in answer["explanation"]
    violations = answer["engine_verdicts"]["block"]["plan_contract_violations"]
    assert violations[0]["code"] == "RULE_UNKNOWN_PLAN_KEY"


def test_misspelled_param_fails_closed(client):
    answer = check(client, params={"hourz": 13})
    assert (answer["decision"], answer["reason_code"]) == ("undecided", "plan_key_mismatch")


# ------------------------------------------------------------- facts and types

CERT_RULE = {
    "rule_id": "worker-certified",
    "message": "Only certified workers take shifts",
    "constraint": {"op": "eq", "left": {"fact": "worker.certified"},
                   "right": {"const": {"type": "bool", "value": True}}},
}


def test_missing_fact_is_undecided(client):
    answer = check(client, params={"hours": 8}, rules=[CERT_RULE])
    assert (answer["decision"], answer["reason_code"]) == ("undecided", "engine_undecided")
    assert "worker.certified" in answer["explanation"]


def test_fact_given(client):
    assert check(client, params={"hours": 8}, facts={"worker.certified": True},
                 rules=[CERT_RULE])["decision"] == "allow"
    assert check(client, params={"hours": 8}, facts={"worker.certified": False},
                 rules=[CERT_RULE])["decision"] == "block"


def test_contradictory_facts_are_undecided(client):
    answer = check(client, params={"hours": 8},
                   facts='{"worker.certified": true, "worker.certified": false}',
                   rules=[CERT_RULE])
    assert (answer["decision"], answer["reason_code"]) == ("undecided", "contradictory_facts")


def test_money_and_timestamp_values(client):
    rules = [
        {"rule_id": "cost-cap", "constraint": {
            "op": "le", "left": {"plan": "book_job.cost"},
            "right": {"const": {"type": "money", "value": {"amount_minor": 50000, "currency": "EUR"}}}}},
        {"rule_id": "before-cutoff", "effect": "ask", "constraint": {
            "op": "lt", "left": {"plan": "book_job.start_at"},
            "right": {"const": {"type": "timestamp", "value": "2026-12-14T18:00:00+01:00"}}}},
    ]
    def params(cost, start):
        return {"cost": {"type": "money", "value": {"amount_minor": cost, "currency": "EUR"}},
                "start_at": {"type": "timestamp", "value": start}}
    # 08:00-05:00 is 13:00Z, before 17:00Z
    assert check(client, action_type="book_job", params=params(49999, "2026-12-14T08:00:00-05:00"),
                 rules=rules)["decision"] == "allow"
    assert check(client, action_type="book_job", params=params(50001, "2026-12-14T08:00:00-05:00"),
                 rules=rules)["decision"] == "block"
    # 13:00-05:00 is 18:00Z, after 17:00Z
    assert check(client, action_type="book_job", params=params(100, "2026-12-14T13:00:00-05:00"),
                 rules=rules)["decision"] == "needs_approval"


# ------------------------------------------------------------------- bad input


def test_float_is_refused_before_the_engine(client):
    answer = check(client, params='{"hours": 11.5}')
    assert (answer["decision"], answer["error_code"]) == ("error", "E_INPUT")
    assert answer["engine_verdicts"] == {}


def test_timestamp_without_offset_is_refused(client):
    answer = check(client, params={"hours": 8, "start_at": {"type": "timestamp",
                                                            "value": "2026-12-14T08:00:00"}})
    assert (answer["decision"], answer["error_code"]) == ("error", "E_INPUT")


def test_engine_type_error_comes_back_with_its_code(client):
    rule = {"rule_id": "bad", "constraint": {"op": "le", "left": {"plan": "set_shift.hours"},
                                             "right": {"const": {"type": "string", "value": "x"}}}}
    answer = check(client, params={"hours": 8}, rules=[rule])
    assert (answer["decision"], answer["error_code"]) == ("error", "E2002")
    assert answer["reason_code"] == "engine_rejected_request"
    assert "compare" in answer["error_message"]


def test_engine_schema_error_is_e1001(client):
    rule = {"rule_id": "bad", "constraint": {"op": "frob", "left": {"plan": "set_shift.hours"},
                                             "right": {"const": {"type": "int", "value": 1}}}}
    answer = check(client, params={"hours": 8}, rules=[rule])
    assert (answer["decision"], answer["error_code"]) == ("error", "E1001")
    assert "frob" in answer["error_message"]


# ----------------------------------------------------------------- engine down


def test_engine_down_is_engine_unavailable():
    node = NodeThread("http://127.0.0.1:9", timeout_ms=2000)  # nothing listens on port 9
    try:
        with VeraVerifierClient(node.address) as c:
            answer = check(c, params={"hours": 8})
            no_rules = check(c, params={"hours": 8}, rules=[])
    finally:
        node.close()
    assert (answer["decision"], answer["reason_code"], answer["error_code"]) == (
        "error", "engine_unavailable", "ENGINE_UNAVAILABLE"
    )
    assert no_rules["decision"] == "allow"  # no rules: the engine is not needed


# ----------------------------------------------------- the built image, if running


@pytest.mark.skipif(not WRAPPER_ADDR, reason="set VERA_WRAPPER_ADDR to test a running container")
@pytest.mark.parametrize("request_msg", REQUESTS, ids=lambda r: r.request_id)
def test_container_reference_pipeline(request_msg):
    with VeraVerifierClient(WRAPPER_ADDR) as c:
        answer = c.send(request_msg)
    want = EXPECTED[request_msg.request_id]
    assert {k: answer[k] for k in want} == want, answer
