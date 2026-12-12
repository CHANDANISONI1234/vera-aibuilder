# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""MCP tool node: tool ``check_action`` over stdio or streamable HTTP.

Same core as the gRPC node (:func:`vera_verifier.core.check_action_mapping`); only
the transport differs. JSON-shaped fields are real JSON here (``params``, ``facts``,
``rules``, ``engine_verdicts``) instead of ``*_json`` strings.

    vera-verifier-mcp                       # stdio
    vera-verifier-mcp --transport http --host 0.0.0.0 --port 8000   # streamable HTTP at /mcp
"""

from __future__ import annotations

import argparse
import logging
from typing import Annotated, Any, TypedDict

from fastmcp import FastMCP
from pydantic import Field

from . import __version__
from .config import Settings, load_settings
from .core import check_action_mapping
from .engine import EngineClient

TOOL_NAME = "check_action"
TOOL_DESCRIPTION = (
    "Ask VERA whether ONE action may run, before running it. VERA checks the action's "
    "params and the facts against the rules with a deterministic solver. "
    "decision is one of: allow (run it), block (do not run it; blocking_rule_ids say why), "
    "needs_approval (ask a human first; approval_rule_ids say which rules), "
    "undecided (a fact is missing, facts contradict each other, or a rule names a param the "
    "action does not have: treat as not allowed) or error (no answer; do not run it). "
    "Rules are VERA rules; \"effect\": \"block\" (default) or \"ask\". A rule refers to a "
    "param as {\"plan\": \"<action_type>.<param>\"} and to a fact as {\"fact\": \"<key>\"}. "
    "Values are bare true/false, integers or strings, or {\"type\", \"value\"} objects for "
    "money ({\"amount_minor\": 1999, \"currency\": \"EUR\"}), timestamp (RFC 3339 with an "
    "offset) and duration (seconds). Floats are refused."
)
INSTRUCTIONS = (
    "Call check_action before any action that a rule may govern. Only run the action on "
    "decision 'allow'. On 'needs_approval' ask a human. Never treat 'undecided' or 'error' "
    "as allowed."
)


class CheckActionOutput(TypedDict):
    request_id: str
    decision: str
    reason_code: str
    explanation: str
    blocking_rule_ids: list[str]
    approval_rule_ids: list[str]
    engine_verdicts: dict[str, Any]
    error_code: str
    error_message: str
    rule_set_hash: str
    latency_ms: int


def build_server(settings: Settings | None = None, engine: Any = None) -> FastMCP:
    """Build the FastMCP server. ``engine`` may be injected (tests)."""
    state: dict[str, Any] = {"engine": engine, "settings": settings}

    def get_engine() -> Any:
        if state["engine"] is None:
            state["engine"] = EngineClient(state["settings"] or load_settings())
        return state["engine"]

    mcp = FastMCP("vera-verifier", instructions=INSTRUCTIONS, version=__version__)

    @mcp.tool(
        name=TOOL_NAME,
        title="Check one action against rules",
        description=TOOL_DESCRIPTION,
        annotations={
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    )
    async def check_action(
        action_type: Annotated[
            str, Field(description="The kind of action, e.g. set_shift (letters, digits, _).")
        ],
        params: Annotated[
            dict[str, Any] | None,
            Field(description="The action's params: name -> value, e.g. {\"hours\": 11}."),
        ] = None,
        facts: Annotated[
            dict[str, Any] | None,
            Field(
                description="Facts about the world: key -> value, "
                "e.g. {\"worker.certified\": true}."
            ),
        ] = None,
        rules: Annotated[
            list[dict[str, Any]] | None,
            Field(description="VERA rules, each with rule_id, constraint and optional effect."),
        ] = None,
        request_id: Annotated[
            str, Field(description="Optional id echoed back; generated when empty.")
        ] = "",
    ) -> CheckActionOutput:
        result = await check_action_mapping(
            get_engine(),
            action_type=action_type,
            params=params,
            facts=facts,
            rules=rules,
            request_id=request_id,
        )
        return CheckActionOutput(**result.to_dict())

    return mcp


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="VERA verifier MCP tool node")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per check is enough
    server = build_server(load_settings())
    if args.transport == "stdio":
        server.run(transport="stdio", show_banner=False)
    else:
        server.run(transport="http", host=args.host, port=args.port, show_banner=False)


if __name__ == "__main__":
    main()
