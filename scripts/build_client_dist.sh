#!/usr/bin/env bash
# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
#
# Builds the vera-verifier-client sdist and wheel into dist-client/.
# The package is src/vera_verifier_client plus mcp/check_action.tool.json; the project files
# are in clients/python/. Needs: python -m pip install build
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cp "$root/clients/python/pyproject.toml" "$root/clients/python/README.md" \
   "$root/clients/python/NOTICE" "$root/LICENSE" "$work/"
cp -r "$root/src/vera_verifier_client" "$work/"
mkdir -p "$work/vera_verifier_client/mcp"
cp "$root/mcp/check_action.tool.json" "$work/vera_verifier_client/mcp/"
find "$work" -name '__pycache__' -prune -exec rm -rf {} +

rm -rf "$root/dist-client"
python -m build --outdir "$root/dist-client" "$work"
