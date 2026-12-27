#! /bin/env bash

set -euo pipefail

# until we have set up a proper compilation
# or fetch from some more authoritative source, just
# grab the github releases


# TODO: actually make this  work as a cache so we don't fetch stuff we already have
# We can probably move this work into the python server in the long run, or just bundle it 

# https://github.com/ggml-org/llama.cpp/releases

# TODO: make this more intelligent so we can just define sets of supported CPU/GPU architectures and  OSes
# TODO: somehow intelligently pick the right one  for the build / installation
# TODO: validate sha256sum
# TODO: i think the vulkan variant might be interesting, because it does not depend on silly extra libraries like
# rocm or cuda (may cost some performance, but i think this is worth testing)
# so then we should be able to cover all gpus and still be able to fall back to CPU in one binary
# https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-vulkan-x64.tar.gz
# https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-x64.tar.gz
# https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-arm64.tar.gz
# https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-rocm-10.0-x64.tar.gz
# TODO not sure why they don't publish compiled binaries for their "normal" releases like 1.2.0 but
# we are using prereleases here, so that should be moved to a proper release in the future
release="b13171"
tuple="ubuntu-cuda-13.5-x64"
# gave the vulkan stuff a go, maxed out my GPU during inference and lead to sluggish UI responses
# may be because i used a prerelease
# TODO: give this another go in a few versions 20261218
#tuple="ubuntu-vulkan-x64"
cache_dir="./cache"
binary_dir="./bin/llama.cpp"
# tauri expects external binaries to have a suffix according to what
# `rustc --print host-tuple` says
tauri_tuple="x86_64-unknown-linux-gnu"

mkdir -p "${cache_dir}"
mkdir -p "${binary_dir}"

set -x

# cuda stuff comes with extra library dependencies, because its extra special
# those are distributed separately because <REASONS>
# too lazy to come up with a proper variable name
# TODO: rename prefix
for prefix in "" cudart-; do
    archive_name="${prefix}llama-${release}-bin-${tuple}.tar.gz"
    url="https://github.com/ggml-org/llama.cpp/releases/download/${release}/${archive_name}"

    # --location follows redirects
    # --fail returns an error if we receive any HTTP 4xx response
    curl --fail --location --output "${cache_dir}/${archive_name}" "${url}"

    # --strip-components X removes the first X elements (parent directories) of a file name
    tar -xzf "${cache_dir}/${archive_name}" -C "${binary_dir}" --strip-components 1
done

binary_dir="./bin"
# 18.1 does not work on arch linux as of 20261225 , hence the downgrade
# https://github.com/hindsightai/pg0/issues/62
#release="v0.18.1"
release="v0.17.0"
tuple="linux-x86_64-gnu"
url="https://github.com/hindsightai/pg0/releases/download/${release}/pg0-${tuple}"
# TODO: enable this to support multiple architectures
curl --fail --location --output "${cache_dir}/pg0-${tuple}" "${url}"
cp "${cache_dir}/pg0-${tuple}" "${binary_dir}/pg0-${tauri_tuple}"
chmod +x  "${binary_dir}/pg0-${tauri_tuple}"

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
