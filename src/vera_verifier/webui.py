# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Optional web page (Graphene container spec: port 8062).

``GET /`` a small page to try CheckAction, ``GET /healthz``, ``POST /api/check`` with
``{"action_type", "params_json", "facts_json", "rules_json", "request_id"}`` (the same
fields as the gRPC request). Standard library only; runs in a thread and hands each
check to the server's event loop.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from . import __version__
from .core import Engine, check_action_json

log = logging.getLogger("vera_verifier.webui")

MAX_BODY_BYTES = 4 * 1024 * 1024

EXAMPLE_RULES = [
    {
        "rule_id": "max-shift-12h",
        "effect": "block",
        "message": "No handyman shift longer than 12 hours",
        "constraint": {
            "op": "le",
            "left": {"plan": "set_shift.hours"},
            "right": {"const": {"type": "int", "value": 12}},
        },
    },
    {
        "rule_id": "manager-approval-over-10h",
        "effect": "ask",
        "message": "Shifts over 10 hours need a manager's approval",
        "constraint": {
            "op": "le",
            "left": {"plan": "set_shift.hours"},
            "right": {"const": {"type": "int", "value": 10}},
        },
    },
]

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VERA verifier</title>
<style>
:root{{--bg:#fff;--fg:#1d1d1f;--muted:#6b6b70;--line:#d9d9de;--accent:#2b59c3}}
@media (prefers-color-scheme: dark){{:root{{--bg:#17171a;--fg:#ececf0;--muted:#a0a0a8;--line:#36363d;--accent:#8aa8ff}}}}
body{{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;margin:0;padding:16px;max-width:900px}}
h1{{font-size:20px;margin:0 0 4px}} p.m{{color:var(--muted);margin:0 0 16px}}
label{{display:block;font-weight:600;margin:12px 0 4px}}
input,textarea{{width:100%;box-sizing:border-box;font:13px/1.4 ui-monospace,monospace;background:transparent;color:var(--fg);border:1px solid var(--line);border-radius:6px;padding:8px}}
textarea{{min-height:90px}} button{{margin-top:12px;padding:8px 16px;border:0;border-radius:6px;background:var(--accent);color:#fff;font-weight:600;cursor:pointer}}
pre{{white-space:pre-wrap;border:1px solid var(--line);border-radius:6px;padding:8px;font-size:13px}}
</style></head><body>
<h1>VERA verifier &middot; CheckAction</h1>
<p class="m">May this one action run? Version {version}. Engine: {engine}.
gRPC on port 8061 (service VeraVerifier). Decisions: allow, block, needs_approval, undecided, error.</p>
<label for="at">action_type</label><input id="at" value="set_shift">
<label for="p">params (JSON object)</label><textarea id="p">{{"hours": 11}}</textarea>
<label for="f">facts (JSON object)</label><textarea id="f">{{}}</textarea>
<label for="r">rules (JSON array; "effect": "block" or "ask")</label><textarea id="r" style="min-height:220px">{rules}</textarea>
<button id="go">Check</button>
<pre id="out" aria-live="polite"></pre>
<script>
document.getElementById('go').onclick = async () => {{
  const body = {{action_type: at.value, params_json: p.value, facts_json: f.value, rules_json: r.value}};
  out.textContent = '...';
  try {{
    const res = await fetch('api/check', {{method: 'POST', headers: {{'content-type': 'application/json'}}, body: JSON.stringify(body)}});
    out.textContent = JSON.stringify(await res.json(), null, 2);
  }} catch (e) {{ out.textContent = String(e); }}
}};
</script></body></html>
"""


def make_handler(engine: Engine, loop: asyncio.AbstractEventLoop, engine_label: str, timeout_s: float):
    page = PAGE.format(
        version=__version__,
        engine=html.escape(engine_label),
        rules=html.escape(json.dumps(EXAMPLE_RULES, indent=2)),
    ).encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "vera-verifier"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:  # route to logging, quietly
            log.debug(fmt, *args)

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("content-type", ctype)
            self.send_header("content-length", str(len(body)))
            self.send_header("x-content-type-options", "nosniff")
            self.send_header("cache-control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: Any) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json")

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, page, "text/html; charset=utf-8")
            elif path == "/healthz":
                self._json(200, {"status": "ok", "version": __version__})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?", 1)[0] != "/api/check":
                self._json(404, {"error": "not found"})
                return
            try:
                length = int(self.headers.get("content-length", "0"))
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY_BYTES:
                self._json(413, {"error": "body too large or missing length"})
                return
            try:
                data = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                self._json(400, {"error": "body is not JSON"})
                return
            if not isinstance(data, dict):
                self._json(400, {"error": "body must be a JSON object"})
                return

            def text(name: str) -> str:
                value = data.get(name, "")
                return value if isinstance(value, str) else json.dumps(value)

            coro = check_action_json(
                engine,
                action_type=data.get("action_type", ""),
                params_json=text("params_json"),
                facts_json=text("facts_json"),
                rules_json=text("rules_json"),
                request_id=data.get("request_id", "") if isinstance(data.get("request_id"), str) else "",
            )
            try:
                result = asyncio.run_coroutine_threadsafe(coro, loop).result(timeout_s)
            except Exception:  # noqa: BLE001 - never leak internals to the page
                log.exception("web check failed")
                self._json(500, {"error": "internal error"})
                return
            self._json(200, result.to_dict())

    return Handler


def start_webui(
    engine: Engine,
    loop: asyncio.AbstractEventLoop,
    host: str,
    port: int,
    engine_label: str,
    timeout_s: float,
) -> ThreadingHTTPServer:
    """Start the page in a daemon thread and return the server (call ``shutdown()``)."""
    httpd = ThreadingHTTPServer(
        (host, port), make_handler(engine, loop, engine_label, timeout_s)
    )
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, name="webui", daemon=True).start()
    return httpd
