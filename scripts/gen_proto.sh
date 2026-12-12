#!/bin/sh
# Regenerate the Python gRPC stubs from model.proto (run from aiod/ai-builder-wrapper).
#   uv run sh scripts/gen_proto.sh
set -eu
OUT=src/vera_verifier_client/_proto
python -m grpc_tools.protoc -I. --python_out="$OUT" --grpc_python_out="$OUT" --pyi_out="$OUT" model.proto
# protoc writes an absolute import; the stubs live inside a package.
sed -i 's/^import model_pb2 as model__pb2$/from . import model_pb2 as model__pb2/' "$OUT/model_pb2_grpc.py"
echo "stubs written to $OUT"
