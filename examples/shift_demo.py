# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Local demo of the reference pipeline (pipeline/shift-guard): plays the orchestrator.

Sends the four shift requests to a running verifier node and checks the answers:
8 h -> allow, 11 h -> needs_approval, 13 h -> block, hours missing -> undecided.

    # node already running (docker run ... vera-aibuilder-wrapper:dev):
    python examples/shift_demo.py --target localhost:8061
    # or start a node in this process, pointed at an engine:
    python examples/shift_demo.py --engine-url http://localhost:8080

Exit code 0 when every answer matches pipeline/shift-guard/expected.json.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
from pathlib import Path

from google.protobuf import json_format

from vera_verifier_client import VeraVerifierClient, model_pb2

PIPELINE = Path(__file__).resolve().parents[1] / "pipeline" / "shift-guard"


def load_requests() -> list[model_pb2.CheckActionRequest]:
    lines = (PIPELINE / "requests.jsonl").read_text().splitlines()
    return [json_format.Parse(line, model_pb2.CheckActionRequest()) for line in lines if line]


def start_in_process_node(engine_url: str) -> str:
    """Run the wrapper's gRPC node on a free local port in a background thread."""
    from vera_verifier.config import Settings
    from vera_verifier.engine import EngineClient
    from vera_verifier.grpc_server import create_server

    ready = threading.Event()
    box: dict[str, int] = {}

    async def run() -> None:
        engine = EngineClient(Settings(engine_url=engine_url.rstrip("/")))
        server, box["port"] = create_server(engine, "127.0.0.1:0")
        await server.start()
        ready.set()
        await server.wait_for_termination()

    threading.Thread(target=lambda: asyncio.run(run()), daemon=True).start()
    ready.wait(10)
    return f"127.0.0.1:{box['port']}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", default="localhost:8061", help="host:port of a running node")
    parser.add_argument("--engine-url", help="start a node in this process for this engine")
    args = parser.parse_args()
    target = start_in_process_node(args.engine_url) if args.engine_url else args.target
    expected = json.loads((PIPELINE / "expected.json").read_text())

    failures = 0
    with VeraVerifierClient(target) as client:
        print(f"{'request':22} {'decision':15} {'reason':22} rules")
        for request in load_requests():
            answer = client.send(request)  # the pipeline's exact protobuf message
            want = expected[request.request_id]
            got = {k: answer[k] for k in want}
            ok = got == want
            failures += not ok
            rules = answer["blocking_rule_ids"] or answer["approval_rule_ids"]
            print(
                f"{request.request_id:22} {answer['decision']:15} {answer['reason_code']:22} "
                f"{','.join(rules) or '-'}{'' if ok else '   <-- expected ' + json.dumps(want)}"
            )
            if answer["decision"] == "error":
                print(f"  error {answer['error_code']}: {answer['error_message']}")
    print("all four answers match" if not failures else f"{failures} answer(s) differ")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
