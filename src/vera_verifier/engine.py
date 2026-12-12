# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""HTTP client for the engine's REST API (``POST /v1/validate-plan``).

The engine itself is not part of this project; it is reached over HTTP only.
Every failure is turned into an :class:`EngineOutcome` with an error code, never
an exception, so the decision table can treat both engine calls the same way.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger("vera_verifier.engine")

ENGINE_UNAVAILABLE = "ENGINE_UNAVAILABLE"
ENGINE_BAD_RESPONSE = "ENGINE_BAD_RESPONSE"
ENGINE_BUSY = "E4001"  # engine wait queue full: retried once
VERDICTS = ("PASS", "FAIL", "UNDECIDED", "INFEASIBLE_INPUT")
VALIDATE_PATH = "/v1/validate-plan"
MAX_BODY_BYTES = 256 * 1024  # the hosted edge refuses larger bodies (413 BODY_TOO_LARGE)
BUSY_RETRY_DELAY_S = 0.25


def encode_request(request: dict[str, Any]) -> bytes:
    """The exact bytes sent to the engine (compact JSON, UTF-8)."""
    return json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode()


@dataclass
class EngineOutcome:
    """The result of one engine call: a response body, or an error."""

    body: dict[str, Any] | None = None
    error_code: str | None = None
    error_message: str = ""
    http_status: int | None = None
    error_details: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.error_code is None

    @property
    def verdict(self) -> str | None:
        return self.body.get("verdict") if self.body else None

    @property
    def server_error(self) -> bool:
        """True for transport errors and 5xx (decision-table row 1, first half)."""
        return self.error_code is not None and (
            self.http_status is None or self.http_status >= 500
        )


class EngineClient:
    """Async client with one shared connection pool."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"accept": "application/json", "user-agent": "vera-aibuilder-wrapper/0.1"}
        if settings.api_key:
            headers["authorization"] = f"Bearer {settings.api_key}"
        self._client = httpx.AsyncClient(
            base_url=settings.engine_url,
            headers=headers,
            timeout=httpx.Timeout(settings.timeout_ms / 1000),
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def validate_plan(self, request: dict[str, Any]) -> EngineOutcome:
        """Call ``POST /v1/validate-plan`` and classify the result.

        A busy engine (429 ``E4001``) is retried once after a short pause. An edge
        rate limit (429 ``RATE_LIMITED``) is not retried.
        """
        content = encode_request(request)
        outcome = await self._post(content)
        if outcome.error_code == ENGINE_BUSY:
            await asyncio.sleep(BUSY_RETRY_DELAY_S)
            outcome = await self._post(content)
        return outcome

    async def _post(self, content: bytes) -> EngineOutcome:
        try:
            response = await self._client.post(
                VALIDATE_PATH, content=content, headers={"content-type": "application/json"}
            )
        except httpx.TimeoutException:
            return EngineOutcome(
                error_code=ENGINE_UNAVAILABLE, error_message="the engine did not answer in time"
            )
        except httpx.HTTPError as exc:
            log.warning("engine transport error: %s", type(exc).__name__)
            return EngineOutcome(
                error_code=ENGINE_UNAVAILABLE,
                error_message=f"the engine could not be reached ({type(exc).__name__})",
            )
        outcome = classify_response(response.status_code, response.content)
        retry_after = response.headers.get("retry-after")
        if outcome.error_code and retry_after:
            outcome.error_details.setdefault("retry_after", retry_after)
            outcome.error_message += f" (retry after {retry_after} s)"
        return outcome


def classify_response(status: int, content: bytes) -> EngineOutcome:
    """Turn an HTTP status and body into an outcome (pure; unit-tested)."""
    try:
        body = json.loads(content) if content else None
    except ValueError:
        body = None
    if 200 <= status < 300:
        if not isinstance(body, dict) or body.get("verdict") not in VERDICTS:
            return EngineOutcome(
                error_code=ENGINE_BAD_RESPONSE,
                error_message="the engine answered without a known verdict",
                http_status=status,
            )
        return EngineOutcome(body=body, http_status=status)
    code, message, details = _engine_error(body)
    if status >= 500:
        return EngineOutcome(
            error_code=code or ENGINE_UNAVAILABLE,
            error_message=message or f"the engine failed with HTTP {status}",
            http_status=status,
            error_details=details,
        )
    return EngineOutcome(
        error_code=code or f"HTTP_{status}",
        error_message=message or f"the engine refused the request with HTTP {status}",
        http_status=status,
        error_details=details,
    )


def _engine_error(body: Any) -> tuple[str | None, str, dict[str, Any]]:
    """Read the engine's (or its edge's) error, in either shape.

    ``{"error": {"code", "message", "details"}}`` (engine and edge errors, e.g.
    AUTH_MISSING, AUTH_INVALID, BODY_TOO_LARGE, RATE_LIMITED, ENGINE_TIMEOUT), or FastAPI's
    ``{"detail": [...]}`` for schema errors, which is code E1001. A body may carry
    both while the engine unifies them; ``error`` wins.
    """
    if not isinstance(body, dict):
        return None, "", {}
    error = body.get("error")
    if isinstance(error, dict) and isinstance(error.get("code"), str):
        details = error.get("details") if isinstance(error.get("details"), dict) else {}
        return error["code"], str(error.get("message", "")), details
    detail = body.get("detail")
    if isinstance(detail, list):
        parts = []
        for item in detail[:5]:
            if isinstance(item, dict):
                loc = ".".join(str(p) for p in item.get("loc", []) if p != "body")
                parts.append(f"{loc}: {item.get('msg', '')}".strip(": "))
        more = f" (+{len(detail) - 5} more)" if len(detail) > 5 else ""
        return "E1001", "; ".join(parts) + more, {}
    if isinstance(detail, str):
        return None, detail, {}
    return None, "", {}
