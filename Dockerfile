# VERA verifier: AI-Builder (Eclipse Graphene) node and MCP tool node.
# Copyright 2026 Nex0. SPDX-License-Identifier: Apache-2.0
#
# Default target: the gRPC node (port 8061, web page 8062), linux/amd64.
#   docker build -t vera-aibuilder-wrapper:dev .
# MCP tool node (streamable HTTP on 8000, or stdio with `-i ... --transport stdio`):
#   docker build --target mcp -t vera-aibuilder-wrapper:dev-mcp .
#
# The image holds only this wrapper; the VERA engine is called over HTTPS (VERA_ENGINE_URL).

ARG PYTHON_IMAGE=python:3.12-slim@sha256:dd29372629eeba2dd003fd9e9d35a5b8236c44727875a0364254b5127af88e65
ARG UV_IMAGE=ghcr.io/astral-sh/uv:python3.12-bookworm-slim@sha256:e5b65587bce7de595f299855d7385fe7fca39b8a74baa261ba1b7147afa78e58

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------- build stages
FROM --platform=linux/amd64 ${PYTHON_IMAGE} AS build
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
COPY --from=uv /usr/local/bin/uv /usr/local/bin/uv
WORKDIR /build
COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable --no-cache --extra server

FROM build AS build-mcp
RUN uv sync --frozen --no-dev --no-editable --no-cache --extra server --extra mcp

# ---------------------------------------------------------------- runtime base
FROM --platform=linux/amd64 ${PYTHON_IMAGE} AS base
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
LABEL org.opencontainers.image.title="vera-aibuilder-wrapper" \
      org.opencontainers.image.description="Asks a VERA engine whether one action may run (AI-Builder gRPC node / MCP tool)" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.source="https://github.com/CHANDANISONI1234/vera-aibuilder" \
      org.opencontainers.image.version="0.1.0"
RUN groupadd --system --gid 10001 vera \
 && useradd --system --uid 10001 --gid vera --no-create-home vera
# Graphene container spec: model.proto and license.json in the top-level folder.
COPY license.json model.proto /
# Published images carry Nex0's shared public evaluation key for https://engine.nex0.tech
# (30 checks per minute, 2,000 per day for all evaluation users together). It is meant to
# be public, not a secret; Nex0 can rotate it. Set VERA_API_KEY at run time to use your
# own key. Local builds without --build-arg VERA_EVAL_KEY=... have no key.
ARG VERA_EVAL_KEY=""
ENV VERA_API_KEY=${VERA_EVAL_KEY}
WORKDIR /app

# ------------------------------------------------------------------ MCP target
FROM base AS mcp
COPY --from=build-mcp /opt/venv /opt/venv
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["vera-verifier-mcp"]
CMD ["--transport", "http", "--host", "0.0.0.0", "--port", "8000"]

# ------------------------------------------------- gRPC target (default, last)
FROM base AS grpc
COPY --from=build /opt/venv /opt/venv
USER 10001:10001
EXPOSE 8061 8062
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["python", "-m", "vera_verifier.healthcheck"]
ENTRYPOINT ["python", "-m", "vera_verifier"]
