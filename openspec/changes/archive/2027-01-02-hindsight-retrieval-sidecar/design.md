## Context

See proposal.md — Why. The python-server today owns documents in Postgres and retrieves chunks with a single pgvector cosine search (`db/postgres_db.py::search_similar`, called from `chat/service.py`). It already runs the pg0 embedded Postgres (vectorize-io/pg0) and llama-server on pinned, config-defined ports (`backend-connectivity` spec). Hindsight (github.com/hindsightai/hindsight, MIT) is itself a Python Postgres+pgvector service that supports a `pg0://` database URL, so it can share bibliophage's pg0 instance with a dedicated database.

Facts below were verified against the cloned Hindsight source at `github.com/hindsightai/hindsight`, version `1.4.1` (not from memory). Clone on this machine: `/datengruft/programming/upstreams/hindsightai/hindsight`:
- Hindsight is a Python package, not a Deno/TS service: the engine source lives in `hindsight-api-slim/hindsight_api/` and the `hindsight-api` dist (`hindsight-api/pyproject.toml`, v1.4.1) re-exports it and exposes console-scripts `hindsight-api = hindsight_api.main:main` (plus `hindsight-worker`, `hindsight-admin`). The repo's Deno/npm workspaces are only the control-plane, docs, and TS client.
- `retain_extraction_mode: "chunks"` is a bank-config field — "store the text, no extraction", no LLM call. Confirmed in source: `hindsight-api-slim/hindsight_api/api/http.py` lists the modes as `'concise' (default), 'verbose', 'custom', 'verbatim', 'chunks'`.
- The verbatim source is persisted and retrievable: `recall(..., include_chunks=true, max_chunk_tokens=N)` returns raw chunk text (`developer/retrieval.md`; system test `test_81_source_text_scope.py` asserts recall chunks contain text that was never extracted into any fact; `test_92d` asserts stored `chunk_text` survives byte-for-byte across config changes).
- Python HTTP client: package `hindsight-client`, version `1.4.1` (`hindsight-clients/python/pyproject.toml`) — an OpenAPI-generated urllib3/aiohttp client. This is NOT the unrelated PyPI package named `hindsight` (0.1.x). Signatures: `aretain(bank_id, content, document_id=, tags=)`, `arecall(bank_id, query, include_chunks=, max_chunk_tokens=, budget=, max_tokens=, tags=)`, `delete_documents(bank_id, document_ids=)`, `acreate_bank(bank_id, name=)`, `banks.update_bank_config(bank_id, {"updates": {...}})`.
- Server launch: `hindsight-api --port <N>` (default 8888); `HINDSIGHT_API_DATABASE_URL` selects the Postgres. A `pg0://<name>` marker is supported and translated to a libpq URL by `hindsight_api/db_url.py`, so Hindsight can be pointed at the already-pinned bibliophage pg0 rather than embedding its own.

## Goals / Non-Goals

**Goals:**
1. Give the python-server a strictly better retriever (4-way fused, reranked, token-budgeted) without moving ownership of any document off the python-server.
2. Keep Hindsight a disposable index: everything in it is reconstructable from the python-server by replaying mirrors, so purging it is always safe.
3. Honour the backend-connectivity stance: config-defined host/port/bank/database, no runtime discovery, fail-fast on misconfiguration, degrade-safe when the sidecar is absent.
4. Treat documents differently by kind: canonical/authoritative text (rules) is preserved verbatim and indexed but NOT editorialized by the LLM; free-form notes (campaign notes) get Hindsight's memory layer (observations, mental models) so emergent story is reasoned over. Selected per document from its `document_type` tag, in one bank.
5. Reuse the already-running llama-server for every model Hindsight needs (embeddings AND the general LLM for extraction/observations), so there is no second model server and no API key.

**Non-Goals:**
1. `reflect` (interactive agent querying) and Hindsight's `pages` feature — not wired. Observations/mental models ARE used, but only for notes-type documents (see D2); canon documents get none.
2. Making the existing python-server graph (`graph_edges`) interact with Hindsight.
3. Backfills or data migration — per project stage, both stores start empty and are purged together.
4. Removing or replacing `search_similar` — it stays as the degrade-safe default; routing chat through Hindsight is an opt-in switch, not a cutover.

## Decisions

### D1: Hindsight is a mirror of python-server documents, never a second source of truth
Every authoritative write (`StoreDocument`, `UpdateDocument`, `LoadPdf`) and delete propagates to Hindsight using the python-server's own `document_id` as Hindsight's `document_id`. A recall hit is resolved back to the authoritative row by that id; a hit whose id no longer exists in the python-server is dropped, not shown.
Alternative considered: let Hindsight ingest files directly and be queried standalone. Rejected — it creates a second store that can hold documents the python-server doesn't know about, breaking the single-source-of-truth guarantee the user asked for.

**D1 amendment (conversation memory, see tasks §10):** the bank additionally holds chat conversation memory that has NO python-server `document_id`, retained by the chat path under an observations-ON strategy so one `recall` returns chat memory and document memory together. This relaxes the original "everything in Hindsight maps to a python-server document" rule: Hindsight now holds two kinds of entry — document mirrors (authoritative, keyed by `document_id`, reconstructable via reindex) and conversation memory (not owned by python-server, not reconstructable). The single-source-of-truth guarantee still holds for DOCUMENTS (Hindsight never holds a document the python-server doesn't own); conversation memory is a new, Hindsight-native class of data, deliberately accepted as the cost of the agent remembering interactions. Canon safety is unaffected: documents keep verbatim/observations-OFF, only chat turns carry observations ON. The recall adapter's orphan-drop therefore narrows to "drop hits for DELETED python-server documents" and must no longer drop chat-memory hits.

### D2: Per-`document_type` retain strategy in one bank (not a single fixed extraction mode)
The bank is configured with Hindsight `retain_strategies` (verified against `configuration.mdx` / `api/http.py`: named strategies override `retain_extraction_mode` et al. per retain call, and `enable_observations` is a per-retain-request field). The mirror reads each document's `document_type` tag and picks:
- canon (default `document_type: rules`) → strategy `verbatim`, `enable_observations=false`: the exact chunk text is stored and entity/temporal-indexed, but Hindsight runs NO observation/consolidation/mental-model synthesis over it. Authoritative rules are never paraphrased into LLM "facts" or editorialized.
- notes (default `document_type: campaign_notes`) → strategy `concise`, `enable_observations=true`: Hindsight's memory layer distills facts and forms/evolves observations + mental models, which is exactly what you want for emergent campaign story.
- any other/absent `document_type` → a configurable default strategy (default: the canon/verbatim-observations-off treatment, the conservative choice for unknown content).

Three distinct LLM layers exist and are gated independently (verified in source): (1) extraction — the `retain_extraction_mode` per strategy; (2) observations/consolidation — `enable_observations` per retain; (3) mental models — follow from observations. Canon turns (2)/(3) off; notes leave them on.

Why one bank, not two: a single `recall` must span both kinds (a chat question may be answered by a rule and a note together), and the bank_id is the recall namespace. Strategies + the per-retain observation flag give per-document behavior without splitting the namespace.

The `document_type`→strategy map is config (`[hindsight]`), so the tag names and their treatment are tunable without a spec rewrite, and new document kinds are added by config, not code.

Alternative considered: a single fixed `chunks` mode (pure retrieval, zero LLM). Rejected — it throws away Hindsight's memory layer wholesale, including for notes where it is the main value. Alternative considered: `verbatim` everywhere with observations on. Rejected — it lets the LLM synthesize interpretive "observations" over authoritative rules text, which is precisely the paraphrase-of-canon risk we must avoid. Alternative considered: a separate bank per kind. Rejected — recall could not span kinds without fan-out, and it doubles the namespaces for no gain.

### D3: Share pg0 via a dedicated database, set through `HINDSIGHT_API_DATABASE_URL`
bibliophage already pins a pg0 instance; Hindsight points at it with a dedicated database (e.g. `hindsight`) via `HINDSIGHT_API_DATABASE_URL` (a `pg0://` marker or a libpq URL) rather than embedding its own Postgres. One Postgres to run, back up, and purge.
Alternative considered: let Hindsight embed its own pg0. Rejected — a second Postgres on an unpinned port contradicts the pinned-port stance and doubles the moving parts.
Alternative considered: share the same database as the python-server. Rejected — Hindsight owns and migrates its own schema; a separate database avoids table collisions while still being one server.

### D4: Shell-managed process on a pinned port from `[hindsight]`, run as a separate venv sidecar
The Tauri shell launches the `hindsight-api` console-script with an explicit `--port` and `HINDSIGHT_API_DATABASE_URL` built from config, exactly as it launches pg0 and llama-server. Hindsight runs as a **separate entity**: installed into its own virtualenv (`pip install hindsight-api==1.4.1`), coupled to the python-server only over HTTP via the `hindsight-client` package. The python-server client reads the same `[hindsight]` host/port/bank_id — it never probes or discovers the endpoint.
This change is the **template** for later Tauri-managed Python sidecars (including pulling the python-server itself under Tauri supervision): a config-defined port, an explicit DB URL, its own venv, HTTP-only coupling, spawned alongside pg0/llama-server.
Alternative considered: run Hindsight *as a library* — import `hindsight_api.engine.MemoryEngine` inside the python-server process. Rejected — it co-mingles Hindsight's dependency tree, schema migrations, and worker/poller threads into the python-server, undoing the isolation that confines all Hindsight coupling to one HTTP client. A dependency bump in Hindsight would then be a python-server dependency bump.
Alternative considered: ship Hindsight as a self-built standalone binary (PyInstaller/pex) downloaded by release URL + checksum. Rejected for v1 — upstream publishes a Python package, not a prebuilt binary, so this means owning a build pipeline across their releases for no gain over a venv during prototyping. It stays open as a later packaging option without changing this contract.
Alternative considered: python-server spawns Hindsight itself. Rejected — process lifecycle lives in the shell by existing convention (pg0, llama-server); the python-server is a child of that same supervision.

### D5: Mirror failures are non-fatal; sidecar absence degrades to `search_similar`
A retain/delete mirror runs after the authoritative DB write commits; if it throws, the python-server logs a loud warning and returns success for the authoritative operation. If `[hindsight].enabled = false` or the endpoint is unreachable, the chat recall adapter falls back to the existing `search_similar` path.
Alternative considered: make the mirror transactional with the DB write (fail the write if the mirror fails). Rejected — it couples the authoritative store's availability to a disposable index, the opposite of the intended dependency direction. Divergence after a failed mirror is repaired by a reindex (D6), not by blocking writes.

### D6: A rebuild/reindex entry point, since the index is disposable
Because Hindsight holds nothing authoritative, there is an explicit "replay all python-server documents into Hindsight" operation (a function callable at startup or on demand). This is the recovery path after mirror failures or a Hindsight purge — not a data migration (no existing Hindsight data is preserved).
Alternative considered: rely only on per-write mirroring. Rejected — there is then no way to recover from a dropped mirror or a wiped sidecar without re-touching every document through the API.

### D7: Provision Hindsight via `uv` into its own venv (no Docker); reuse llama-server for embeddings, keep reranking local via ONNX
Verified against the upstream `docker/standalone/Dockerfile` (v1.4.1): Hindsight's container "install" is nothing more than `uv sync` of the `hindsight-api` package into a venv (`UV_PROJECT_ENVIRONMENT=/app/api/.venv`, `uv sync --extra local-ml --extra embedded-db`); the rest of that image is the optional Next.js Control Plane (unused here) and Debian hardening. Docker is therefore a box around a plain `uv` build, not the installer — so provisioning is a `uv venv` + `uv pip install hindsight-api==1.4.1[<extras>]` step in `tauri/sidecars/fetch_binaries.sh`, alongside how llama.cpp/pg0 binaries are fetched today. This keeps the "installable by non-experts, no Docker" goal intact.

Backend choices that keep the venv light and reuse existing infrastructure:
- **Embeddings: reuse llama-server.** Set `HINDSIGHT_API_EMBEDDINGS_PROVIDER=openai-compatible` (or `litellm`) with `HINDSIGHT_API_EMBEDDINGS_<...>_API_BASE` pointing at the already-running llama-server `/v1/embeddings` and the configured embedding model id. This drops Hindsight's default `local` embeddings provider and with it the entire `local-ml` torch/sentence-transformers stack for the embeddings path (multiple GB). Even in `chunks` mode Hindsight still embeds chunk text for vector recall, so an embeddings backend is required — reusing llama-server satisfies it without a second model server.
- **Reranker: keep local but via ONNX, not torch.** Cross-encoder reranking is Hindsight's primary retrieval-quality lever (the reason for borrowing it over plain pgvector), and it is NOT expressible as an OpenAI-style endpoint, so it cannot ride on llama-server. Rather than drop it, use the `local-onnx` extra (`onnxruntime`) with the default `hs-rerank-1` model's ONNX variant: offline, no torch, a few hundred MB instead of multiple GB.
- Net: provision with `--extra local-onnx --extra embedded-db` (NOT `local-ml`); embeddings come from llama-server over HTTP. Hindsight's own `pg0://` database still rides the shared pg0 (D3).

Alternative considered: external rerank API (cohere/openrouter). Rejected for v1 — it needs internet + an API key, fighting the offline, normie-installable goal. Alternative considered: disable reranking entirely. Rejected — it discards most of the retrieval-quality gain that motivates the change.
Open item to confirm at provisioning time (part of task 7.3, verified on the target machine): that `uv sync --extra local-onnx` resolves and the `hs-rerank-1` ONNX reranker loads offline end-to-end. The config knobs and extras are verified present in source; the offline onnx load has not been run here.

External reranker is a one-config-flip escape hatch (wired, off by default). The local ONNX reranker is the shipped default, but Hindsight exposes reranking as a provider (`cohere`, `openrouter`, `litellm`, `tei`, ... — verified in `engine/cross_encoder.py`'s dispatch). Rather than bury that, `[hindsight]` carries four optional, empty-by-default knobs — `reranker_provider`, `reranker_model`, `reranker_api_base`, `reranker_api_key` — that the Tauri shell translates into the provider-SPECIFIC `HINDSIGHT_API_RERANKER_*` env at launch (Hindsight has no single generic reranker env; each provider reads its own, so `lib.rs::build_reranker_env` switches on the provider name; `tei` is URL-only). Empty provider forwards nothing, so the default stays the local ONNX reranker. This keeps the offline/normie default while making an external reranker a config change, not a code change. Trade-off surfaced in the config comments: external reranking needs network + usually a key and sends query+candidate text to the provider.

### D8: Hindsight's general LLM points at llama-server (supersedes the earlier `provider=none`)
Because D2 uses `verbatim`/`concise` strategies (and observations for notes), Hindsight needs a working general-purpose LLM for extraction and observation/consolidation — the `chunks`-only design that needed no LLM is gone. Rather than add a cloud LLM + key (defeats offline/normie) the shell points Hindsight's LLM at the already-running llama-server over its OpenAI-compatible `/v1`, exactly like embeddings: `HINDSIGHT_API_LLM_PROVIDER=openai-compatible`, base URL `http://{inference.host}:{inference.port}/v1`, model = the configured chat model id, a throwaway API key (llama-server ignores it). Verified in `provider_auth.py`: `openai-compatible` needs no key.
This replaces the transitional `HINDSIGHT_API_LLM_PROVIDER=none` the shell set when the design was chunks-only. `none` would now break retain, since verbatim/concise call the LLM.
Operational cost owned explicitly: extraction/observation is an LLM call per document on retain, served by the local Ministral model — ingest is slower than chunks mode. Acceptable: ingest is not latency-critical, the model is already running, and recall (the hot path) is unaffected.
Alternative considered: run a second, smaller LLM just for Hindsight. Rejected — a second model server contradicts the one-llama-server stance (D7) for no benefit; the chat model extracts fine.

## Risks / Trade-offs

- Chunking is Hindsight's (~3000-char cuts, or its config), not the python-server's ProposeChunks boundaries, so a chunk hit's span won't line up with a python-server chunk. → Acceptable: hits resolve to the owning document_id, which is what the UI/chat needs; we are not asking Hindsight to honour our boundaries in chunks mode.
- Index divergence after a non-fatal mirror failure (D5). → Mitigated by the reindex entry point (D6) and by the project-stage reality that both stores are purged together during prototyping.
- Double storage of the corpus text (python-server Postgres + Hindsight Postgres on the same pg0). → Acceptable: it is the cost of a disposable index; disk is cheap relative to the retrieval-quality gain, and the duplicate lives in one server.
- New runtime dependency (`hindsight-api` process + Python client). → Mitigated by degrade-safe fallback (D5): with the sidecar off, the python-server behaves exactly as today.
- Hindsight client/server version drift could change recall/retain field names. → Mitigated by pinning the client version in `pyproject.toml` and confining all Hindsight calls to the one `hindsight/` client wrapper module, so an API change is a single-file fix.

## Open Questions

- Exact `budget` / `max_tokens` / `max_chunk_tokens` defaults for the recall adapter (quality-vs-latency tuning). Safely deferrable: these are numeric knobs that don't change the contract or task breakdown, and the spec treats them as config with sensible defaults (mid / 4096).
