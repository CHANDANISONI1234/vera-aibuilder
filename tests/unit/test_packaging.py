# Copyright 2026 Nex0
# SPDX-License-Identifier: Apache-2.0
"""AI-Builder / Graphene onboarding rules that can be checked without a registry."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def proto_text() -> str:
    return (ROOT / "model.proto").read_text()


def code_lines() -> list[str]:
    return [ln.split("//", 1)[0].strip() for ln in proto_text().splitlines()]


def test_proto_is_proto3_without_package_imports_or_enums():
    lines = [ln for ln in code_lines() if ln]
    assert lines[0] == 'syntax = "proto3";'
    for ln in lines:
        assert not ln.startswith("package"), ln
        assert not ln.startswith("import"), ln
        assert not ln.startswith("enum"), ln
        assert not ln.startswith("option"), ln


def test_proto_matches_the_agreed_interface():
    code = "\n".join(code_lines())
    assert re.search(
        r"service VeraVerifier \{\s*rpc CheckAction \(CheckActionRequest\) "
        r"returns \(CheckActionResponse\);\s*\}",
        code,
    )
    request = {
        "request_id": 1, "action_type": 2, "params_json": 3, "facts_json": 4, "rules_json": 5,
    }
    response = {
        "request_id": 1, "decision": 2, "reason_code": 3, "explanation": 4,
        "blocking_rule_ids": 5, "approval_rule_ids": 6, "engine_verdicts_json": 7,
        "error_code": 8, "error_message": 9, "rule_set_hash": 10, "latency_ms": 11,
    }
    for name, number in {**request, **response}.items():
        assert re.search(rf"\b{name} = {number};", code), name
    assert "repeated string blocking_rule_ids = 5;" in code
    assert "int32 latency_ms = 11;" in code


def test_generated_stubs_are_current(tmp_path):
    subprocess.run(
        [sys.executable, "-m", "grpc_tools.protoc", f"-I{ROOT}", f"--python_out={tmp_path}",
         str(ROOT / "model.proto")],
        check=True,
    )
    fresh = (tmp_path / "model_pb2.py").read_text()
    checked_in = (ROOT / "src/vera_verifier_client/_proto/model_pb2.py").read_text()
    assert fresh == checked_in, "run scripts/gen_proto.sh"


def test_license_json_is_an_apache_license_profile():
    profile = json.loads((ROOT / "license.json").read_text())
    for key in ("$schema", "keyword", "licenseName", "copyright", "rtuRequired"):
        assert key in profile, key
    assert profile["keyword"] == "Apache-2.0"
    assert profile["rtuRequired"] is False
    assert set(profile["copyright"]) >= {"year", "company", "suffix"}


def test_dockerfile_puts_license_and_proto_at_the_image_root_and_exposes_8061():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert re.search(r"^COPY license\.json model\.proto /$", dockerfile, re.M)
    assert "EXPOSE 8061 8062" in dockerfile
    assert "--platform=linux/amd64" in dockerfile
    assert re.search(r"python:3\.12-slim@sha256:[0-9a-f]{64}", dockerfile)


def test_license_and_notice_present():
    assert "Apache License" in (ROOT / "LICENSE").read_text()
    assert "Apache License, Version 2.0" in (ROOT / "NOTICE").read_text()
