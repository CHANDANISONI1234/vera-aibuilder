# vera-verifier-client

Python client for the VERA Verifier: check a planned action against your rules before it runs.

You send the action (its type and parameters), the facts you know and your rules. The
Verifier answers `allow`, `block`, `needs_approval`, `undecided` or `error`, and names the
rule that decided it. The same request always gets the same answer.

## Install

```bash
pip install vera-verifier-client
```

It needs only `grpcio` and `protobuf`.

## Start a Verifier

The client talks to a running Verifier over gRPC. The quickest way to get one is the public
image:

```bash
docker run --rm -p 8061:8061 -p 8062:8062 ghcr.io/chandanisoni1234/vera-aibuilder:0.1.0
```

The image includes a shared evaluation key: 30 checks per minute and 2,000 per day across all
evaluation users. For your own key, write to ujjwal.soni@nex0.tech or open an issue in the
repository.

## Example

A shift of 11 hours, with one rule that blocks anything over 12 hours and one that asks a
manager above 10:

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

With 8 hours the answer is `allow`, and with 13 hours it is `block` with
`blocking_rule_ids` set to `['shift-at-most-12-hours']`.

Values are booleans, integers, strings, or typed objects for money, timestamps and
durations. Floats are refused, so send money in minor units. The full request and rule
format is in the repository README.

## MCP tool descriptor

The package also carries the descriptor of the `check_action` MCP tool:

```python
from importlib.resources import files

descriptor = files("vera_verifier_client").joinpath("mcp/check_action.tool.json").read_text()
```

An MCP server image is published as `ghcr.io/chandanisoni1234/vera-aibuilder:0.1.0-mcp`.

## What this package does not include

The Verifier calls the VERA engine, a hosted Nex0 service at engine.nex0.tech. No engine code
is in this package.

## Source and licence

Source code: https://github.com/CHANDANISONI1234/vera-aibuilder

Apache License 2.0.
