#! /bin/env bash

set -euo pipefail

binary_dir="./bin"
cache_dir="./cache"
mkdir -p "${cache_dir}"
mkdir -p "${binary_dir}"

#  hindsight ships as a python package. their container image just does
# `uv pip install` into a venv; so we do the same here
#
# we install hindsight-api-slim, not the hindsight-api meta-package
# hindsight-api depends on hindsight-api-slim[all], and [all] includes local-ml
# (torch + sentence-transformers, multiple GB) which we do NOT want. installing
# the slim package with only the extras we need keeps torch out entirely:
#   - embedded-db: the pg0-embedded support (we point it at our shared pg0)
#   - local-onnx:  onnxruntime reranker (hs-rerank-1), offline, no torch
# embeddings are served by our own llama.cpp-server so no local embedding model is needed
# the hindsight-api console-script is defined on the slim package, so tauri can
# still spawn `hindsight-api` from this venv's bin dir.
# TODO: validate that the onnx reranker (hs-rerank-1) loads offline here
# TODO: pin to a checksum once hindsight publishes release artifacts we can verify
# TODO: it appears really dang messy to me to use this shellscript as some kind of
# package manager ... ; we should find a more declarative way of installing our stuff
hindsight_version="1.4.1"
hindsight_venv="${binary_dir}/hindsight-venv"
uv venv "${hindsight_venv}"
VIRTUAL_ENV="${hindsight_venv}" uv pip install \
    "hindsight-api-slim[local-onnx,embedded-db]==${hindsight_version}"
