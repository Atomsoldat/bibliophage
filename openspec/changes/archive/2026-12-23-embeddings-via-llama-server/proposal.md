## Why

The embedding path still runs on PyTorch + `sentence-transformers` (`HuggingFaceEmbeddings` in `python-server/src/embeddings/model.py`), which is the single largest reason the Python server drags in a multi-GB, GPU-specific dependency stack. `pyproject.toml` pins `sentence-transformers>=5.5.0` and routes `torch`/`torchvision` through `cpu`/`cuda`/`rocm` index variants; `embeddings/model.py:13,33-43` imports `torch` purely to probe `cuda`/`xpu`/`mps` for the embedder. This makes bundling the Python server into the Tauri app (the project's stated direction) impractical: the CUDA torch wheel alone is ~2-3 GB and platform-pinned.

Meanwhile the Tauri shell already bundles `llama-server` and runs it in router mode (`--models-dir`, see the archived `unify-backend-config`), and `llama-server` exposes an OpenAI-compatible `POST /v1/embeddings` endpoint. The inference client was already moved to `ChatOpenAI` against `http://<host>:<port>/v1` using the configured model id. Embeddings are the obvious next consumer of that same server: moving them there removes the embedder's reason to pull CUDA torch, so the only remaining torch user is `docling` (CPU-only, in the PDF ingestion path) — the difference between a multi-GB GPU-specific bundle and a portable one.

Verified against the actual bundled binary (build `b13171`): a reputable GGUF conversion of the current model, `CompendiumLabs/bge-large-en-v1.5-gguf` (`bge-large-en-v1.5-q8_0.gguf`, sha256 `3475a261c0c52536503b8266ea94c6c76a3b282f0ce5d0b12452288ee7eff48a`, 342 MB, MIT), loaded into `llama-server --models-dir <cache> --embeddings` in router mode, serves `POST /v1/embeddings` and returns **1024-dimensional** vectors — matching the existing `vector(1024)` schema (`db/schema/vectors.sql`). No schema change or re-embed is required beyond a fresh ingest (this project is in rapid-prototyping stage; stored data is disposable).

## What Changes

- Replace `HuggingFaceEmbeddings` in `embeddings/model.py` with `OpenAIEmbeddings` (langchain-openai, already a dependency) pointed at the same `llama-server` `/v1` base URL the chat client uses. `embed_texts`/`embed_query` keep their signatures; the two call sites (`embeddings/service.py`, `chat/service.py`) are untouched.
- Discover the embedding model id from configuration (`[embedding].model_name`) — the user defines the correct model; the client uses that id directly against `/v1/embeddings` with no runtime `GET /v1/models` probing. (This mirrors how the chat client already uses `settings.inference.model_name`.)
- Drop the torch device probe (`_resolve_embedding_device`) and remove `sentence-transformers` and `langchain-huggingface` from `pyproject.toml`. `torch`/`torchvision` remain (docling needs them) but default to the `cpu` extra.
- Implement the startup embedding-dimension assertion that the archived change specified but left as a TODO in `server.py`: pre-warm the embedder and assert its output dimension equals the `vector(N)` in `db/schema/vectors.sql`, failing loudly on mismatch.
- Add an embedding-model download path in `tauri/src/download.rs` (generalise the single-model `download_model` command) and a second "Download embedding model" button in the frontend (`web-ui/src/views/Settings.vue`), mirroring the existing LLM-weights button.
- Add `[embedding].model_name` default pointing at the served GGUF id (`bge-large-en-v1.5-q8_0`); `[embedding].cache_dir` stays the shared `tauri/sidecars/cache`.

## Capabilities

### Modified Capabilities
- `backend-connectivity`: the "Shared model-weights directory and startup pre-warm" requirement changes — embeddings are now produced by `llama-server`'s OpenAI-compatible `/v1/embeddings` endpoint (served from the shared `models_dir` cache as a GGUF), not by an in-process HuggingFace/torch model. The shared-cache and dimension-assertion guarantees are preserved; the mechanism changes.

## Impact

- **Config** `bibliophage.toml` + `config.py` `EmbeddingConfig`: `model_name` becomes the served GGUF id (`bge-large-en-v1.5-q8_0`); drop `embedding_device`; `cache_dir` unchanged.
- **Python `embeddings/model.py`**: `HuggingFaceEmbeddings` → `OpenAIEmbeddings` against `/v1` with the configured model id; drop `import torch` + `_resolve_embedding_device`.
- **Python `server.py`**: implement the lifespan dimension assertion against `vectors.sql` (resolves the standing TODO).
- **Python `pyproject.toml`**: remove `sentence-transformers`, `langchain-huggingface`; default torch to the `cpu` extra. `torch`/`torchvision` stay for docling.
- **Rust `tauri/src/download.rs`**: generalise to download the embedding GGUF (url + sha256 pinned); expose a command for it.
- **Frontend `web-ui/src/views/Settings.vue`**: second download button + its invoke wiring.
- **Out of scope**: removing torch entirely (docling keeps it, CPU-only); any data migration / re-embed (prototyping stage — store is disposable); changing the embedding model family or vector dimension (stays bge, 1024).
- **Depends on**: the archived `unify-backend-config` (router-mode llama-server, `/v1` client, shared cache) — landed.
