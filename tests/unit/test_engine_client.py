# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""The HTTP client: how engine answers and failures are classified."""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import body
from vera_verifier.config import Settings
from vera_verifier.engine import EngineClient, classify_response


def make_client(handler, api_key=None) -> EngineClient:
    settings = Settings(engine_url="http://engine.test", api_key=api_key, timeout_ms=500)
    return EngineClient(settings, transport=httpx.MockTransport(handler))


def test_200_with_verdict_is_ok():
    o = classify_response(200, json.dumps(body("PASS")).encode())
    assert o.ok and o.verdict == "PASS"


@pytest.mark.parametrize("content", [b"", b"<html>", b'{"verdict": "MAYBE"}', b"[]"])
def test_200_without_a_known_verdict_is_a_bad_response(content):
    o = classify_response(200, content)
    assert o.error_code == "ENGINE_BAD_RESPONSE" and o.server_error is False


def test_422_engine_error_shape():
    content = json.dumps(
        {"error": {"code": "E2002", "message": "cannot compare int with string",
                   "details": {"rule_id": "r"}}}
    ).encode()
    o = classify_response(422, content)
    assert (o.error_code, o.error_message, o.http_status) == (
        "E2002", "cannot compare int with string", 422
    )
    assert o.error_details == {"rule_id": "r"} and not o.server_error


def test_422_fastapi_detail_shape_is_e1001():
    detail = [
        {"type": "missing", "loc": ["body", "rules", 0, "kind"], "msg": "Field required"},
        {"type": "missing", "loc": ["body", "rules", 0, "category"], "msg": "Field required"},
    ]
    o = classify_response(422, json.dumps({"detail": detail}).encode())
    assert o.error_code == "E1001"
    assert "rules.0.kind: Field required" in o.error_message


def test_422_unified_shape_prefers_error():
    content = json.dumps(
        {"error": {"code": "E1001", "message": "unified"}, "detail": [{"loc": [], "msg": "x"}]}
    ).encode()
    o = classify_response(422, content)
    assert (o.error_code, o.error_message) == ("E1001", "unified")


def test_429_overload_keeps_engine_code():
    o = classify_response(429, b'{"error": {"code": "E4001", "message": "busy"}}')
    assert o.error_code == "E4001" and not o.server_error


def test_4xx_without_engine_body():
    o = classify_response(401, b"unauthorized")
    assert o.error_code == "HTTP_401" and not o.server_error


def test_503_with_engine_code():
    o = classify_response(503, b'{"error": {"code": "E5001", "message": "no key"}}')
    assert o.error_code == "E5001" and o.server_error


def test_502_from_a_proxy_is_engine_unavailable():
    o = classify_response(502, b"<html>bad gateway</html>")
    assert o.error_code == "ENGINE_UNAVAILABLE" and o.server_error


async def test_connection_refused_is_engine_unavailable():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    client = make_client(handler)
    o = await client.validate_plan({})
    await client.aclose()
    assert o.error_code == "ENGINE_UNAVAILABLE" and o.http_status is None and o.server_error


async def test_timeout_is_engine_unavailable():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    client = make_client(handler)
    o = await client.validate_plan({})
    await client.aclose()
    assert o.error_code == "ENGINE_UNAVAILABLE" and "in time" in o.error_message


async def test_posts_to_validate_plan_with_bearer_key():
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=body("PASS"))

    client = make_client(handler, api_key="k-123")
    o = await client.validate_plan({"plan": {"plan_id": "x"}})
    await client.aclose()
    assert o.ok
    assert seen == {
        "url": "http://engine.test/v1/validate-plan",
        "auth": "Bearer k-123",
        "body": {"plan": {"plan_id": "x"}},
    }


async def test_no_authorization_header_without_key():
    seen = {}

    def handler(request: httpx.Request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json=body("PASS"))

    client = make_client(handler)
    await client.validate_plan({})
    await client.aclose()
    assert seen["auth"] is None


def test_settings_repr_hides_the_key():
    s = Settings(api_key="secret-value")
    assert "secret-value" not in repr(s) and "api_key=set" in repr(s)


# ------------------------------------------------- edge codes (public interface v1)


@pytest.mark.parametrize(
    ("status", "code", "server_error"),
    [
        (401, "AUTH_MISSING", False),
        (401, "AUTH_INVALID", False),
        (413, "BODY_TOO_LARGE", False),
        (429, "RATE_LIMITED", False),
        (502, "ENGINE_UNAVAILABLE", True),
        (504, "ENGINE_TIMEOUT", True),
        (422, "E1102", False),
        (422, "E1201", False),
    ],
)
def test_edge_and_engine_envelope_codes_are_kept(status, code, server_error):
    content = json.dumps({"error": {"code": code, "message": "m", "details": {}}}).encode()
    o = classify_response(status, content)
    assert (o.error_code, o.server_error) == (code, server_error)


def _counting(responses):
    calls = []

    def handler(request):
        calls.append(request)
        return responses[min(len(calls), len(responses)) - 1]

    return handler, calls


async def test_busy_engine_is_retried_once_then_answers(monkeypatch):
    monkeypatch.setattr("vera_verifier.engine.BUSY_RETRY_DELAY_S", 0.01)
    busy = httpx.Response(429, json={"error": {"code": "E4001", "message": "queue full"}})
    handler, calls = _counting([busy, httpx.Response(200, json=body("PASS"))])
    client = make_client(handler)
    o = await client.validate_plan({})
    await client.aclose()
    assert o.ok and len(calls) == 2


async def test_busy_engine_twice_is_an_error(monkeypatch):
    monkeypatch.setattr("vera_verifier.engine.BUSY_RETRY_DELAY_S", 0.01)
    busy = httpx.Response(429, json={"error": {"code": "E4001", "message": "queue full"}})
    handler, calls = _counting([busy, busy, httpx.Response(200, json=body("PASS"))])
    client = make_client(handler)
    o = await client.validate_plan({})
    await client.aclose()
    assert o.error_code == "E4001" and len(calls) == 2


async def test_edge_rate_limit_is_not_retried_and_reports_retry_after():
    limited = httpx.Response(
        429,
        json={"error": {"code": "RATE_LIMITED", "message": "slow down", "details": {}}},
        headers={"retry-after": "30"},
    )
    handler, calls = _counting([limited])
    client = make_client(handler)
    o = await client.validate_plan({})
    await client.aclose()
    assert (o.error_code, len(calls)) == ("RATE_LIMITED", 1)
    assert o.error_details["retry_after"] == "30" and "retry after 30 s" in o.error_message


async def test_body_is_compact_json():
    seen = {}

    def handler(request: httpx.Request):
        seen["body"] = request.content
        seen["ctype"] = request.headers["content-type"]
        return httpx.Response(200, json=body("PASS"))

    client = make_client(handler)
    await client.validate_plan({"a": [1, 2], "b": "ü"})
    await client.aclose()
    assert seen == {"body": '{"a":[1,2],"b":"ü"}'.encode(), "ctype": "application/json"}
