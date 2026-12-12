# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Container entrypoint: gRPC on 8061 and the optional web page on 8062."""

from __future__ import annotations

import asyncio
import logging
import signal
from urllib.parse import urlsplit

from .config import load_settings
from .engine import EngineClient
from .grpc_server import create_server
from .webui import start_webui

log = logging.getLogger("vera_verifier")


async def serve() -> None:
    settings = load_settings()
    engine = EngineClient(settings)
    server, port = create_server(engine, f"{settings.bind_host}:{settings.grpc_port}")
    await server.start()
    log.info("gRPC VeraVerifier listening on %s:%d; %r", settings.bind_host, port, settings)

    loop = asyncio.get_running_loop()
    httpd = None
    if settings.webui_enabled:
        engine_label = urlsplit(settings.engine_url).netloc or settings.engine_url
        httpd = start_webui(
            engine,
            loop,
            settings.bind_host,
            settings.webui_port,
            engine_label,
            timeout_s=settings.timeout_ms / 1000 * 2 + 5,
        )
        log.info("web page listening on %s:%d", settings.bind_host, settings.webui_port)

    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    log.info("shutting down")
    if httpd is not None:
        httpd.shutdown()
    await server.stop(grace=5)
    await engine.aclose()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per check is enough
    asyncio.run(serve())


if __name__ == "__main__":
    main()
