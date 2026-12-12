# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Latency through the wrapper (gRPC -> wrapper -> engine REST) for the shift check.

    python scripts/bench_latency.py --target localhost:8061 [--calls 200] [--concurrency 20]

Uses the 11-hour shift request (both the block and the ask call reach the engine).
Prints client-side p50/p95 for sequential calls and for N-way concurrent calls, plus
the wrapper's own latency_ms, as JSON.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import grpc
from google.protobuf import json_format

from vera_verifier_client import model_pb2, model_pb2_grpc

REQUESTS = Path(__file__).resolve().parents[1] / "pipeline" / "shift-guard" / "requests.jsonl"


def shift_11h() -> model_pb2.CheckActionRequest:
    for line in REQUESTS.read_text().splitlines():
        request = json_format.Parse(line, model_pb2.CheckActionRequest())
        if request.request_id == "shift-11h":
            return request
    raise SystemExit("shift-11h request not found")


def pct(values: list[float], p: float) -> float:
    ordered = sorted(values)
    k = max(0, min(len(ordered) - 1, round(p / 100 * len(ordered) + 0.5) - 1))
    return round(ordered[k], 2)


def summary(client_ms: list[float], wrapper_ms: list[int], wall_s: float, errors: int) -> dict:
    return {
        "calls": len(client_ms),
        "errors": errors,
        "client_p50_ms": pct(client_ms, 50),
        "client_p95_ms": pct(client_ms, 95),
        "client_mean_ms": round(statistics.fmean(client_ms), 2),
        "client_max_ms": round(max(client_ms), 2),
        "wrapper_p50_ms": pct(wrapper_ms, 50),
        "wrapper_p95_ms": pct(wrapper_ms, 95),
        "throughput_rps": round(len(client_ms) / wall_s, 1),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", default="localhost:8061")
    parser.add_argument("--calls", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=20)
    args = parser.parse_args()

    channel = grpc.insecure_channel(args.target)
    stub = model_pb2_grpc.VeraVerifierStub(channel)
    request = shift_11h()

    def one(_: int) -> tuple[float, int, bool]:
        t0 = time.perf_counter()
        response = stub.CheckAction(request, timeout=30)
        return (
            (time.perf_counter() - t0) * 1000,
            response.latency_ms,
            response.decision == "needs_approval",
        )

    for i in range(10):  # warm up connections
        one(i)

    results = {}
    t0 = time.perf_counter()
    seq = [one(i) for i in range(args.calls)]
    results["sequential"] = summary(
        [r[0] for r in seq], [r[1] for r in seq], time.perf_counter() - t0,
        sum(not r[2] for r in seq),
    )

    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        t0 = time.perf_counter()
        conc = list(pool.map(one, range(args.calls)))
        wall = time.perf_counter() - t0
    results[f"concurrent_{args.concurrency}"] = summary(
        [r[0] for r in conc], [r[1] for r in conc], wall, sum(not r[2] for r in conc)
    )
    channel.close()
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
