# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Write mcp/check_action.tool.json from the live FastMCP tool definition.

    uv run python scripts/export_tool_descriptor.py

A unit test fails when the checked-in descriptor and the server disagree.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastmcp import Client

from vera_verifier.mcp_server import TOOL_NAME, build_server

OUT = Path(__file__).resolve().parents[1] / "mcp" / "check_action.tool.json"


class _NoEngine:
    async def validate_plan(self, request):  # pragma: no cover - never called
        raise RuntimeError("not used")


async def main() -> None:
    async with Client(build_server(engine=_NoEngine())) as client:
        tools = await client.list_tools()
    [tool] = [t for t in tools if t.name == TOOL_NAME]
    descriptor = {
        "name": tool.name,
        "title": tool.title,
        "description": tool.description,
        "inputSchema": tool.input_schema,
        "outputSchema": tool.output_schema,
        # MCP wire names (camelCase), as in a tools/list response.
        "annotations": {
            "readOnlyHint": tool.annotations.read_only_hint,
            "destructiveHint": tool.annotations.destructive_hint,
            "idempotentHint": tool.annotations.idempotent_hint,
            "openWorldHint": tool.annotations.open_world_hint,
        },
    }
    OUT.write_text(json.dumps(descriptor, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    asyncio.run(main())
