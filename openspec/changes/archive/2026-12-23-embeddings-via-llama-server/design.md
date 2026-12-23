## Context

See proposal.md — Why. This change builds directly on the archived `unify-backend-config`, which moved the chat client to `ChatOpenAI` against `llama-server`'s OpenAI-compatible `/v1` API in router mode (using the configured model id). Facts verified by probing the actual bundled binary (build `b13171`), not documentation:

- `llama-server --help` exposes `--embeddings` (restrict to embedding use), `--pooling {none,mean,cls,last,rank}`, `--embd-normalize`, and `--rerank`. In `--models-dir` router mode, a model whose GGUF carries embedding metadata is auto-served with embeddings enabled.
- Launching the bundled `llama-server --host 127.0.0.1 --port 9931 --models-dir <cache> --embeddings`: `GET /v1/models` lists `bge-large-en-v1.5-q8_0`; `POST /v1/embeddings` with that model id returns a 1024-element vector. This matches `vector(1024)` in `db/schema/vectors.sql`.
- `langchain-openai` (already a dependency, added by the archived change) ships `OpenAIEmbeddings`, the embeddings twin of the `ChatOpenAI` the chat client already uses — same base-url/api-key construction, so the embedding client mirrors `chat/llm_access.py`.
- `embeddings/model.py` currently: `import torch`, `_resolve_embedding_device` probing cuda/xpu/mps, and a `HuggingFaceEmbeddings` singleton. Public API is `embed_texts(list[str])` and `embed_query(str)`; callers are `embeddings/service.py` (2) and `chat/service.py` (1), plus a `get_embedding_model()` pre-warm in `server.py`.
- `server.py`'s lifespan has a standing `TODO` (line 48) to assert embedding dimension vs the schema — never implemented. `db/schema/vectors.sql` declares the vector width.

## Goals / Non-Goals

**Goals:**
1. Produce embeddings via `llama-server`'s `/v1/embeddings` endpoint, reusing the already-bundled CUDA-capable binary, so the Python embedder no longer needs torch.
2. Remove the embedder's torch dependency (`sentence-transformers`, `langchain-huggingface`, the device probe), leaving torch pulled only by docling (CPU-only).
3. Preserve the public embedding API (`embed_texts`/`embed_query`) so no call site changes.
4. Actually implement the startup dimension assertion the prior change specified but left as a TODO.
5. Let a user fetch the embedding GGUF from the UI, like the existing LLM-weights button.

**Non-Goals:**
- Removing torch entirely — docling's layout/table vision models still need it (CPU wheel). Out of scope.
- Any re-embed or data migration — prototyping stage, store is disposable (project context: "design as if the store starts empty").
- Changing the embedding model family or vector dimension — stays `bge-large-en-v1.5`, 1024-dim, to match the existing schema.
- A production download-integrity story beyond the pinned-sha256 check the existing `download.rs` already does.

## Decisions

### Serve embeddings from the same llama-server; model id from config

The embedding GGUF lives in the same `--models-dir` cache as the chat GGUF; one `llama-server` serves both and routes per request `model` field. The Python embedding client is `OpenAIEmbeddings(base_url=<.../v1>, api_key=<dummy>, model=settings.embedding.model_name)`. The model id comes from config — the user declares which model is correct in `bibliophage.toml`; the client uses that id directly. There is no runtime `GET /v1/models` discovery and no 503 "model loading" retry: the chat client already works this way (it uses `settings.inference.model_name` directly), and the earlier change's task notes describing a discovery+503 mechanism never corresponded to real code.

Alternative considered: query `GET /v1/models` at init to auto-detect the served id. Rejected per the user's direction — the config is the single source of truth for the model; detecting it at runtime adds a startup round-trip and a failure mode for no benefit when the id is already declared.

Alternative considered: a second, dedicated `llama-server --embeddings` process on another port. Rejected — router mode already multiplexes models in one server; a second process doubles the lifecycle management in `lib.rs` for no benefit, since the one server already serves both roles.

Alternative considered: keep an in-process embedder but swap torch for an ONNX runtime. Rejected — it keeps a second inference runtime in the Python bundle when we already ship llama-server; the whole point is to converge on the bundled binary.

### Mirror `chat/llm_access.py`'s client shape; keep `embed_texts`/`embed_query` stable

The new embedding client reuses the chat client's construction (dummy api key, base url from `inference` config, model id from config). `embed_texts`/`embed_query` keep their exact signatures and delegate to the new singleton, so `embeddings/service.py` and `chat/service.py` are untouched.

Alternative considered: route embeddings through a distinct `embedding` config section with its own host/port. Rejected — the embedding model is served by the *same* llama-server as chat, so it shares the `[inference]` host/port; `[embedding]` keeps only `model_name` (the configured GGUF id to request) and `cache_dir` (download target).

### Assert the embedding dimension against a hardcoded constant at startup

The embedding width is a fixed design constant, not something to rediscover at runtime. It is hardcoded as `EMBEDDING_DIMENSION` in `config.py` (1024 for bge-large-en-v1.5), matching the `embedding VECTOR(1024)` column in `db/schema/vectors.sql`. The lifespan pre-warms the embedder (one `embed_query` call) and asserts `len(vector) == EMBEDDING_DIMENSION`, exiting with a one-line message on mismatch. A unit test guards `EMBEDDING_DIMENSION` against the SQL column so the two hardcoded copies can't silently drift.

Alternative considered: parse the `VECTOR(N)` width out of vectors.sql at runtime to avoid a second hardcoded copy. Rejected per the user's direction — the dimension is a fixed constant, and reading SQL to recover it is indirection for its own sake. The several places it lives (model, config constant, SQL column, model_name) are documented as "must match", with a cheap test asserting config vs SQL agree.

### Download the embedding GGUF via a generalised `download.rs` + a second UI button

`download.rs` currently hardcodes one model's URL/sha256 in a `download_model` command. Generalise so there is a second command (or a parameterised one) for the embedding GGUF, with its own pinned URL and sha256. The frontend gets a second button in `Settings.vue`, mirroring the LLM button's state handling.

Alternative considered: one button that fetches both models. Rejected — the existing UI presents weights per-model with per-model status; a user may already have one. Two buttons matches the established pattern and the existing per-file sha256 verification.

## Risks / Trade-offs

- Embedding values differ from the previous HF `bge-large` (quantised GGUF, llama.cpp pooling). → Acceptable: prototyping stage, store is disposable; a fresh ingest re-embeds everything. The dimension (1024) is unchanged, so the schema is compatible.
- The embedding model must be present in `models_dir` for llama-server to serve it. → Mitigated: startup pre-warm surfaces a missing model as a loud early error, and the UI download button puts the GGUF in the right place; an absent model is a clear startup failure, not silent bad vectors.
- `bge-large-en-v1.5` has a 512-token input limit (BERT). → Acceptable: unchanged from the prior HF model (same architecture); chunking already produces sub-512-token chunks.
- Pinned to `CompendiumLabs/bge-large-en-v1.5-gguf` q8_0 at a specific sha256; upstream could move the file. → Mitigated: sha256 pinned in `download.rs`; a changed upstream fails the hash check loudly (same behaviour as the existing LLM download) rather than silently fetching a different model.
- `llama-server`'s embeddings/router behaviour is version-pinned to build `b13171`. → Mitigated by: the build is pinned in `fetch_binaries.sh`; re-probe `--help`/`/v1/models` on any bump. Only the server args in `lib.rs` would change, not the Python client.
