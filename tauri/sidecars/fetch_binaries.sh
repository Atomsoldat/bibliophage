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
#https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-x64.tar.gz
#https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-arm64.tar.gz
#https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-ubuntu-rocm-10.0-x64.tar.gz
release="b13171"
tuple="ubuntu-cuda-13.5-x64"
archive_name="llama-${release}-bin-${tuple}.tar.gz"
url="https://github.com/ggml-org/llama.cpp/releases/download/${release}/${archive_name}"
cache_dir="./cache"
binary_dir="./bin"
# tauri expects external binaries to have a suffix according to what
# `rustc --print host-tuple` says
tauri_tuple="x86_64-unknown-linux-gnu"

mkdir -p "${cache_dir}"

set -x
# --location follows redirects
# --fail returns an error if we receive any HTTP 4xx response
curl --fail --location --output "${cache_dir}/${archive_name}" "${url}"


tar -xzf "${cache_dir}/${archive_name}" -C "${binary_dir}"


ln -s "llama-${release}/llama-server" "bin/llama-server-${tauri_tuple}"
