# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""Configuration, from environment variables only."""

from __future__ import annotations

import os
from dataclasses import dataclass

# Hosted VERA engine.
DEFAULT_ENGINE_URL = "https://engine.nex0.tech"
DEFAULT_TIMEOUT_MS = 10_000


@dataclass(frozen=True)
class Settings:
    """Runtime settings. ``api_key`` is never logged or returned."""

    engine_url: str = DEFAULT_ENGINE_URL
    api_key: str | None = None
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    grpc_port: int = 8061
    webui_port: int = 8062
    webui_enabled: bool = True
    bind_host: str = "0.0.0.0"

    def __repr__(self) -> str:  # keep the key out of logs and tracebacks
        return (
            f"Settings(engine_url={self.engine_url!r}, api_key={'set' if self.api_key else None}, "
            f"timeout_ms={self.timeout_ms}, grpc_port={self.grpc_port}, "
            f"webui_port={self.webui_port}, webui_enabled={self.webui_enabled})"
        )


def _int_env(name: str, default: int, low: int, high: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise SystemExit(f"{name} must be an integer") from None
    if not low <= value <= high:
        raise SystemExit(f"{name} must be between {low} and {high}")
    return value


def load_settings() -> Settings:
    """Read the settings from the environment."""
    url = os.environ.get("VERA_ENGINE_URL", "").strip() or DEFAULT_ENGINE_URL
    if not url.startswith(("http://", "https://")):
        raise SystemExit("VERA_ENGINE_URL must start with http:// or https://")
    key = os.environ.get("VERA_API_KEY", "").strip() or None
    return Settings(
        engine_url=url.rstrip("/"),
        api_key=key,
        timeout_ms=_int_env("VERA_TIMEOUT_MS", DEFAULT_TIMEOUT_MS, 100, 120_000),
        grpc_port=_int_env("VERA_GRPC_PORT", 8061, 1, 65535),
        webui_port=_int_env("VERA_WEBUI_PORT", 8062, 1, 65535),
        webui_enabled=os.environ.get("VERA_WEBUI", "1").strip() not in ("0", "false", "off"),
        bind_host=os.environ.get("VERA_BIND_HOST", "0.0.0.0").strip() or "0.0.0.0",
    )
