# VERA Verifier

Checks a planned action against your rules before it runs.

You send the action (type and parameters), the facts you know and your rules. VERA checks
them with the Z3 solver and answers `allow`, `block`, `needs_approval`, `undecided` or
`error`, and names the rule that decided it. Same request, same answer.

We use it in dispatch and scheduling, where an agent or a workflow creates shifts, assigns
jobs or sends messages. It runs as a node in the [AIoD AI-Builder](https://ai-builder.aiodp.ai)
(Eclipse Graphene) and as an MCP tool.

```
AI-Builder pipeline --gRPC :8061--> VERA Verifier --HTTPS--> VERA engine (engine.nex0.tech)
MCP client ---------MCP tool------> VERA Verifier --'
```

This repository has the verifier service, a Python client, the MCP tool descriptor and a
reference pipeline. The VERA engine is a hosted Nex0 service.

## Quickstart

```bash
docker run --rm -p 8061:8061 -p 8062:8062 ghcr.io/chandanisoni1234/vera-aibuilder:0.1.0
```

Open http://localhost:8062 to try a check in the browser, or call it from Python
(`pip install vera-verifier-client`):

```python
from vera_verifier_client import VeraVerifierClient

rules = [
    {"rule_id": "shift-at-most-12-hours", "effect": "block",
     "message": "No handyman shift longer than 12 hours",
     "constraint": {"op": "le", "left": {"plan": "set_shift.hours"},
                    "right": {"const": {"type": "int", "value": 12}}}},
    {"rule_id": "shift-over-10-hours-needs-manager", "effect": "ask",
     "message": "Shifts over 10 hours need a manager's approval",
     "constraint": {"op": "le", "left": {"plan": "set_shift.hours"},
                    "right": {"const": {"type": "int", "value": 10}}}},
]
with VeraVerifierClient("localhost:8061") as client:
    answer = client.check_action("set_shift", params={"hours": 11}, rules=rules)
print(answer["decision"], answer["approval_rule_ids"])
# needs_approval ['shift-over-10-hours-needs-manager']
```

### Evaluation key

The image includes a shared evaluation key: 30 checks per minute and 2,000 per day across
all evaluation users. For your own key with higher limits, write to Ujjwal at ujjwal.soni@nex0.tech or
open an issue here, then run the image with `-e VERA_API_KEY=<your key>`.

### MCP

```bash
docker run --rm -p 8000:8000 ghcr.io/chandanisoni1234/vera-aibuilder:0.1.0-mcp
# streamable HTTP at http://localhost:8000/mcp, tool: check_action
docker run --rm -i ghcr.io/chandanisoni1234/vera-aibuilder:0.1.0-mcp --transport stdio
```

Tool descriptor: `mcp/check_action.tool.json`.

## gRPC interface

```proto
service VeraVerifier {
  rpc CheckAction (CheckActionRequest) returns (CheckActionResponse);
}
```

The full definition is in [`model.proto`](model.proto): proto3, one service, no package,
no imports, no enums, as AI-Builder requires.

### CheckActionRequest

| Field | Example |
|---|---|
| `request_id` | `shift-0142` (generated when empty) |
| `action_type` | `set_shift` |
| `params_json` | `{"hours": 11, "worker_id": "hm_03"}` |
| `facts_json` | `{"worker.week_hours": 40}` |
| `rules_json` | list of rules, each with `effect`: `block` (default) or `ask` |

Over gRPC these fields are JSON strings, because Graphene protos can't import
`google.protobuf.Struct`. The MCP tool takes plain JSON.

A value is a bool, an integer, a string, or a typed object:

- money: `{"type": "money", "value": {"amount_minor": 1999, "currency": "EUR"}}`
- time: `{"type": "timestamp", "value": "2026-12-14T08:00:00-05:00"}` (offset required)
- duration: `{"type": "duration", "value": 3600}` (seconds)

No floats; use integers and minor units.

A rule refers to a parameter as `{"plan": "set_shift.hours"}` and to a fact as
`{"fact": "worker.week_hours"}`. Operators: `eq ne gt ge lt le and or not implies add sub
mul in forall exists`. Only send the rules that apply to this action. A rule that names a
parameter the action doesn't have makes the answer `undecided`.

### CheckActionResponse

| Field | |
|---|---|
| `decision` | `allow`, `block`, `needs_approval`, `undecided`, `error` |
| `reason_code` | see the table below |
| `explanation` | short text with the rule messages |
| `blocking_rule_ids` | block rules the action breaks |
| `approval_rule_ids` | ask rules the action breaks |
| `engine_verdicts_json` | the engine's answer for each check |
| `error_code`, `error_message` | when `decision` is `error` |
| `rule_set_hash` | hash of the rules you sent |
| `latency_ms` | time spent, including the engine |

The block rules and the ask rules are checked in two parallel calls. First match wins:

| Situation | decision | reason_code |
|---|---|---|
| Engine not reachable, or the request was refused | `error` | `engine_unavailable`, `engine_rejected_request` |
| A block rule fails | `block` | `block_rule_violated` |
| A rule names a parameter the action doesn't have | `undecided` | `plan_key_mismatch` |
| A fact is missing, or facts contradict | `undecided` | `engine_undecided`, `contradictory_facts` |
| An ask rule fails | `needs_approval` | `approval_required` |
| Everything holds | `allow` | `rules_satisfied` (`no_rules` if you sent none) |

Only run the action on `allow`.

| error_code | |
|---|---|
| `E_INPUT` | bad request: invalid JSON, a float, a timestamp without offset, a duplicate id, over a limit |
| `AUTH_MISSING`, `AUTH_INVALID` | no key, or an unknown key |
| `RATE_LIMITED` | over the key's limit; `error_message` has the retry time |
| `ENGINE_UNAVAILABLE`, `ENGINE_TIMEOUT` | the engine didn't answer in time |
| `E1001`, `E1102`, `E1201`, `E2001`, `E2002` | refused by the engine: malformed, duplicate rule, over a limit, rule can't be compiled, type mismatch |

Limits per request: 200 parameters, 1,000 facts, 200 rules, 4,096 characters per string,
256 KB in total.

## Configuration

| Variable | Default |
|---|---|
| `VERA_ENGINE_URL` | `https://engine.nex0.tech` |
| `VERA_API_KEY` | evaluation key in the published image, none in local builds |
| `VERA_TIMEOUT_MS` | `10000` |
| `VERA_GRPC_PORT`, `VERA_WEBUI_PORT` | `8061`, `8062` |
| `VERA_WEBUI` | `1` (`0` turns the test page off) |

It uses about 30 MB of memory and a fraction of a CPU. Ports 8061 and 8062 have no
authentication, so keep them on a private network (AI-Builder does). Logs contain the
request id, decision and timing, never parameters, facts, rules or the key.

## AI-Builder

The image follows the [Graphene container specification](https://gitlab.eclipse.org/eclipse/graphene/tutorials/-/tree/main/Container_Specification):
gRPC on 8061, a web page on 8062, and `model.proto` and `license.json` at the image root.

To on-board it, choose *On-boarding Model*, then *On-board dockerized model URI*, enter
`ghcr.io/chandanisoni1234/vera-aibuilder:0.1.0` and upload `model.proto` and
`license.json` from this repository.

`pipeline/shift-guard/` has a small pipeline with two rules: "no handyman shift longer
than 12 hours" (block) and "shifts over 10 hours need a manager's approval" (ask).

| Shift | decision |
|---|---|
| 8 h | `allow` |
| 11 h | `needs_approval` |
| 13 h | `block` |
| no hours given | `undecided` |

```bash
uv run python examples/shift_demo.py --target localhost:8061
```

A check takes about 10 to 15 ms plus network time.

## Development

```bash
uv sync --all-extras
uv run pytest tests/unit
VERA_INTEGRATION=1 VERA_ENGINE_URL=http://localhost:8080 uv run pytest tests/integration
uv run ruff check .
uv run sh scripts/gen_proto.sh                    # after changing model.proto
uv run python scripts/export_tool_descriptor.py   # after changing the MCP tool
docker build -t vera-aibuilder:dev .
docker build --target mcp -t vera-aibuilder:dev-mcp .
```

## License

Apache-2.0, see `LICENSE` and `NOTICE`.
