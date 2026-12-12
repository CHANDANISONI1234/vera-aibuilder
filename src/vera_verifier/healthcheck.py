# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Docker HEALTHCHECK: one CheckAction with no rules (answers without the engine)."""

from __future__ import annotations

import os
import sys

from vera_verifier_client import VeraVerifierClient


def main() -> int:
    port = os.environ.get("VERA_GRPC_PORT", "8061")
    try:
        with VeraVerifierClient(f"127.0.0.1:{port}", timeout_s=3) as client:
            answer = client.check_action("healthcheck", request_id="healthcheck")
    except Exception as exc:  # noqa: BLE001
        print(f"unhealthy: {type(exc).__name__}", file=sys.stderr)
        return 1
    return 0 if answer["decision"] == "allow" else 1


if __name__ == "__main__":
    sys.exit(main())
