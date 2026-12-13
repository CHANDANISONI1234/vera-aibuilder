# Changelog

## 2026-12-13

- The Python client is on PyPI as `vera-verifier-client` 0.1.0, with the MCP tool
  descriptor inside the package. Built and published by
  `.github/workflows/publish-client.yml` (`scripts/build_client_dist.sh`, `clients/python/`).

## 0.1.0 - 2026-12-12

First release.

- gRPC service `VeraVerifier/CheckAction` on port 8061, with a test page on 8062.
  `model.proto` and `license.json` at the image root, as AI-Builder expects.
- MCP server with the tool `check_action` (stdio and streamable HTTP) and its descriptor
  in `mcp/check_action.tool.json`.
- Python client `vera_verifier_client`.
- Rules marked `block` or `ask`; answers `allow`, `block`, `needs_approval`, `undecided`
  or `error`.
- Input checks: no floats, timestamps need an offset, request size limits.
- Reference pipeline `pipeline/shift-guard` and `examples/shift_demo.py`.
- Published image `ghcr.io/chandanisoni1234/vera-aibuilder:0.1.0` with a shared
  evaluation key for https://engine.nex0.tech.
