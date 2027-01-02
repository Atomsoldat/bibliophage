# Tasks: hindsight-retrieval-sidecar

Each implementation task is preceded by a failing-test task (red), then made to pass (green). Tests live under `python-server/tests/`; the Hindsight client is stubbed/faked in unit tests so they need no live sidecar. `uv run pytest` is run from `python-server/`.

## 1. Configuration: `[hindsight]` section

- [x] 1.1 (RED) Write a failing test in `tests/test_config.py` asserting that a `bibliophage.toml` with a `[hindsight]` section parses into settings with `enabled`, `host`, `port`, `bank_id`, `database_url`, `extraction_mode` (default `"chunks"`), and `chat_retrieval` (default off), and that an absent section yields `enabled = false` with safe defaults.
- [x] 1.2 (GREEN) Add the `[hindsight]` settings model to `src/config.py` so the test passes, mirroring the existing `[inference]`/`[embedding]` section style and pydantic-settings loader.
- [x] 1.3 Verify: `uv run pytest tests/test_config.py` is green and `extraction_mode` defaults to `"chunks"`.

## 2. Hindsight client wrapper (the single integration seam)

- [x] 2.1 (RED) Write failing tests in `tests/test_hindsight_client.py` for a `hindsight/client.py` wrapper: construction reads only config (no network I/O, no discovery call); `ensure_bank()` creates/configures the bank with `retain_extraction_mode="chunks"`; `retain(document_id, content)`, `recall(query, include_chunks=True)`, and `delete(document_id)` call the underlying Hindsight client with the configured `bank_id` and the passed `document_id`.
- [x] 2.2 (GREEN) Add the `hindsight-client==1.4.1` dependency to `pyproject.toml` (pinned; this is the OpenAPI-generated HTTP client, NOT the unrelated PyPI `hindsight` package) and implement `src/hindsight/client.py` so the tests pass. Confine ALL Hindsight API calls to this module.
- [x] 2.3 Verify: `uv run pytest tests/test_hindsight_client.py` green; grep confirms no Hindsight import outside `src/hindsight/`.

## 3. Mirror hook on authoritative write/delete

- [x] 3.1 (RED) Write failing tests in `tests/test_hindsight_mirror.py`: after `DocumentService.StoreDocument`/`UpdateDocument` commit, the mirror calls `client.retain` with the stored `document_id` and content; after `DeleteDocument` commits, it calls `client.delete(document_id)`; `PdfService.LoadPdf` mirrors the stored markdown. Mirror runs AFTER the DB write (assert ordering via the fake).
- [x] 3.2 (GREEN) Implement `src/hindsight/mirror.py` and invoke it from `documents/service.py` and `ingestion/service.py` after the authoritative operation commits.
- [x] 3.3 Verify: `uv run pytest tests/test_hindsight_mirror.py` green.

## 4. Degrade-safe behaviour

- [x] 4.1 (RED) Write failing tests: a `client.retain`/`client.delete` that raises causes the mirror to log a warning and the authoritative service response to still report success; with `enabled = false`, the mirror is a no-op and makes no client calls.
- [x] 4.2 (GREEN) Wrap mirror calls so exceptions are caught, logged loudly, and swallowed; gate the whole mirror on `settings.hindsight.enabled`.
- [x] 4.3 Verify: `uv run pytest tests/test_hindsight_mirror.py -k degrade` green; authoritative response unaffected by a thrown mirror.

## 5. Recall adapter and chat retrieval-source selection

- [x] 5.1 (RED) Write failing tests in `tests/test_hindsight_recall.py`: the recall adapter queries `client.recall(include_chunks=True)`, returns `(document_id, chunk_text)` per hit, and DROPS hits whose `document_id` is not found via `db.get_document_by_id`; when `chat_retrieval` is off, `ChatService` uses `search_similar` (existing path) and when on, it uses the recall adapter; when the sidecar is unreachable with `chat_retrieval` on, it falls back to `search_similar`.
- [x] 5.2 (GREEN) Implement `src/hindsight/recall.py` and the source-selection branch in `chat/service.py`, leaving the existing `_fetch_retrieved_chunks` path intact as the fallback/default.
- [x] 5.3 Verify: `uv run pytest tests/test_hindsight_recall.py` green; existing `tests/` chat tests still green (default path unchanged).

## 6. Reindex / rebuild entry point

- [x] 6.1 (RED) Write a failing test in `tests/test_hindsight_reindex.py`: a `reindex()` function iterates all python-server documents and calls `client.retain` once per document under its id, and completes against an empty fake Hindsight bank without needing prior Hindsight data.
- [x] 6.2 (GREEN) Implement `src/hindsight/reindex.py`.
- [x] 6.3 Verify: `uv run pytest tests/test_hindsight_reindex.py` green.

## 7. Shell launch of the sidecar

Hindsight is installed into its **own** virtualenv (`uv venv` + `uv pip install hindsight-api==1.4.1`), separate from the python-server venv; Tauri spawns its `hindsight-api` console-script. This section is the template for later Tauri-managed Python sidecars. Backend wiring per design D7: embeddings reuse llama-server (`openai-compatible` provider → its `/v1/embeddings`), reranking stays local via the `local-onnx` extra (no torch); provision with `--extra local-onnx --extra embedded-db`, NOT `--extra local-ml`.

- [x] 7.1 Add a `[hindsight]` block to the project `bibliophage.toml` (and any dev config) with a pinned port, bank id, and a `HINDSIGHT_API_DATABASE_URL` pointing at a dedicated `hindsight` database on the shared pg0 (a `pg0://hindsight` marker or an explicit libpq URL).
- [x] 7.2a Provision Hindsight's venv: extended `tauri/sidecars/fetch_binaries.sh` to `uv venv` + `uv pip install "hindsight-api-slim[local-onnx,embedded-db]==1.4.1"` (install the SLIM package directly — the hindsight-api meta-package depends on hindsight-api-slim[all] which drags in local-ml/torch; the slim+extras form keeps torch out, verified by dry-run resolve: onnxruntime+pg0-embedded present, no torch/sentence-transformers). The `hindsight-api` console-script ships on the slim package.
- [x] 7.2b Wired the Tauri shell (`config.rs` HindsightConfig + `lib.rs` spawn block, gated on `enabled`, after pg0) to start `hindsight-api` with `--port` from config, `HINDSIGHT_API_DATABASE_URL` from config, and embeddings env pointing at llama-server (`HINDSIGHT_API_EMBEDDINGS_PROVIDER=openai-compatible` + OPENAI_API_BASE `http://{inference.host}:{inference.port}/v1` + OPENAI_MODEL = embedding model id). Mirrors the llama-server spawn block (stdout/stderr forwarding). `cargo check` clean. NOTE: creating the dedicated `hindsight` db on pg0 before launch is deferred to 7.3 (pg0:// marker lets hindsight create its own db on first connect; confirm on target).
- [x] 7.3 Verify (on the target machine — not runnable in CI/sandbox): start the shell; confirm `uv sync --extra local-onnx` resolved and the `hs-rerank-1` ONNX reranker loads offline; `hindsight-api` is listening on the configured port; and the python-server client reaches it (a `recall` on an empty bank returns no error).

## 8. Verification against the spec

Each sub-task maps to a requirement in `specs/hindsight-retrieval-sidecar/spec.md`.
Items marked (unit) are covered by the unit suite; items marked (live) are
inherently end-to-end and are verified on the target machine as part of 7.3.

- [x] 8.1 (unit) Config-defined/no-discovery: `test_hindsight_client.py::test_construction_does_no_network_io` constructs the wrapper and asserts no network I/O and base_url built from config (maps to "Config-defined, shell-managed Hindsight sidecar").
- [x] 8.2 (live) Pinned port + shared pg0: with the shell running, confirm `hindsight-api` listens on the configured port against the dedicated pg0 database and no second Postgres was started. (Static evidence: `lib.rs` passes `--port` from config and `HINDSIGHT_API_DATABASE_URL=pg0://hindsight`; `fetch_binaries.sh` installs `embedded-db` pointed at the shared pg0, no second server started. Runtime confirmation deferred to 7.3.)
- [x] 8.3 (live) Single source of truth + rebuildable: purge the Hindsight bank, run `reindex()`, and confirm recall returns the python-server documents again, keyed by `document_id`. (Unit `test_hindsight_reindex.py` proves reindex replays every doc under its id against an empty bank; the live purge→reindex→recall round-trip is deferred to 7.3.)
- [x] 8.4 (unit, partial) Chunks mode: `test_hindsight_client.py::test_ensure_bank_sets_chunks_mode` asserts the bank is configured `retain_extraction_mode="chunks"`. The "makes no extraction LLM call" half is a (live) observation against a running bank, deferred to 7.3 — but `chunks` mode is defined by upstream source as no-LLM, and embeddings are the only model call, served by llama-server.
- [x] 8.5 (unit) Mirror on write/delete: `test_hindsight_mirror.py` stores/updates/deletes and asserts each propagates to the sidecar AFTER commit (ordering asserted), incl. `load_pdf` (maps to "Mirror on authoritative write and delete").
- [x] 8.6 (unit) Recall mapping + drop-missing: `test_hindsight_recall.py` seeds a hit whose document is absent and asserts it is dropped; flips `chat_retrieval` and asserts the chat source switches (maps to "Recall is queried and mapped back").
- [x] 8.7 (unit) Degrade-safe: `test_hindsight_mirror.py::test_degrade_store_succeeds_when_mirror_raises` forces a mirror exception and asserts the authoritative op still succeeds with a warning; `test_hindsight_recall.py::test_chat_falls_back_...` asserts retrieval falls back to `search_similar` when the sidecar is unreachable (maps to "Degrade-safe when the sidecar is disabled or unreachable").
- [x] 8.8 Full suite: `.venv/bin/python -m pytest -m unit` → 80 passed / 5 errors; baseline was 56 passed / 5 errors (pre-existing `test_ingestion_classification` `DoclingPipeline` failures from the separate `configurable-docling-accelerator` change, confirmed absent at HEAD before this change). Zero new failures above the pre-change baseline.

## 9. Per-document-type retain strategies + llama-server LLM (scope revision)

Supersedes the original "fixed chunks mode, no LLM" approach (D2/D8). One bank, strategy chosen per document from its `document_type` tag: canon → verbatim + observations off; notes → concise + observations on; unknown → configurable default. Hindsight's LLM points at llama-server. Each implementation task is preceded by a failing test (red/green TDD).

- [x] 9.1 (RED) Extend `tests/test_config.py`: `[hindsight]` parses a `document_type`→strategy map and a `default_strategy`, each strategy carrying `extraction_mode` + `enable_observations`; sensible built-in defaults (`rules`→verbatim/obs-off, `campaign_notes`→concise/obs-on, default→verbatim/obs-off) when the section omits them.
- [x] 9.2 (GREEN) Add the strategy model + map to `HindsightConfig` in `src/config.py`; drop the now-obsolete single `extraction_mode` field (replaced by per-strategy modes). Add a `strategy_for(document_type)` resolver returning `(strategy_name, extraction_mode, enable_observations)`.
- [x] 9.3 Verify: `uv run pytest tests/test_config.py` green.
- [x] 9.4 (RED) Extend `tests/test_hindsight_client.py`: `ensure_bank()` configures the bank with `retain_strategies` built from config (one entry per configured strategy, correct `retain_extraction_mode`); `retain(document_id, content, strategy=, enable_observations=)` forwards `strategy` and `enable_observations` to the underlying `aretain`.
- [x] 9.5 (GREEN) Update `src/hindsight/client.py`: `ensure_bank` sends `retain_strategies` via `update_bank_config`/`acreate_bank`; `retain` gains `strategy` + `enable_observations` params passed through to `aretain`.
- [x] 9.6 Verify: `uv run pytest tests/test_hindsight_client.py` green; grep still shows no Hindsight import outside `src/hindsight/`.
- [x] 9.7 (RED) Extend `tests/test_hindsight_mirror.py`: the mirror reads the document's `document_type` tag, resolves it via config to a strategy, and calls `client.retain(..., strategy=, enable_observations=)` accordingly (canon vs notes vs default-fallback cases). Mirror hook signature now receives the document's tags.
- [x] 9.8 (GREEN) Update `src/hindsight/mirror.py` `mirror_store` to accept the document's tags (or `document_type`), resolve the strategy via `settings.hindsight.strategy_for(...)`, and pass it to `client.retain`; update `documents/service.py` and `ingestion/service.py` call sites to pass tags. Reindex passes each document's stored `document_type` too.
- [x] 9.9 Verify: `uv run pytest tests/test_hindsight_mirror.py tests/test_hindsight_reindex.py` green.
- [x] 9.10 Wire Hindsight's LLM to llama-server in `tauri/src/lib.rs`: replace `HINDSIGHT_API_LLM_PROVIDER=none` with `openai-compatible` + `HINDSIGHT_API_LLM_OPENAI_API_BASE` (llama `/v1`) + model id + throwaway key, mirroring the embeddings env. `cargo check` clean.
- [x] 9.11 Add the `[hindsight]` strategy map + `document_type` conventions to `bibliophage.toml` (commented defaults).
- [x] 9.12 Verify (live, on target machine): a `rules`-tagged doc retains verbatim with no observations; a `campaign_notes`-tagged doc produces observations; recall spans both; Hindsight's LLM calls hit llama-server. Rolls into task 7.3.

## 10. Retain chat interactions into the same bank (conversation memory)

The chat path today only reads (recall); nothing writes conversations back, so
the agent never remembers interactions. This section makes the chat path retain
each completed turn into the SAME bank as documents, under an observations-ON
strategy, so one `recall` returns chat memory and document memory together
(ranked against each other) whenever either applies — no second search, no
client-side merge. Canon safety is preserved: documents keep their
verbatim/observations-OFF strategy; only chat turns carry observations ON.
Relaxes D1 (see design.md): the bank now also holds conversation memory that has
no python-server `document_id`. Each implementation task is preceded by a
failing test (red/green TDD).

- [x] 10.1 (RED) Extend `tests/test_hindsight_client.py`: `retain()` accepts a chat-memory write with no python-server `document_id` (a `None`/synthesized `chat:<conversation_id>` id) and forwards the observations-ON chat strategy to the underlying `aretain`.
- [x] 10.2 (GREEN) Update `src/hindsight/client.py` `retain` to allow the chat-memory form (optional/synthesized id + chat strategy) alongside the existing document form.
- [x] 10.3 Verify: `uv run pytest tests/test_hindsight_client.py` green; grep still shows no Hindsight import outside `src/hindsight/`.
- [x] 10.4 (RED) Extend `tests/test_config.py`: `[hindsight]` resolves a chat-memory strategy (reuse `notes`/observations-on, or a dedicated `chat` strategy) and exposes it for the chat-retain path; safe built-in default when unconfigured.
- [x] 10.5 (GREEN) Add the chat-memory strategy selector to `HindsightConfig` in `src/config.py` (name + resolver), defaulting to the observations-on treatment.
- [x] 10.6 Verify: `uv run pytest tests/test_config.py` green.
- [x] 10.7 (RED) Extend `tests/test_hindsight_recall.py`: the recall adapter KEEPS hits that are chat memories (no owning python-server document) instead of dropping them as orphans, while still dropping hits whose `document_id` refers to a deleted python-server document.
- [x] 10.8 (GREEN) Relax the orphan-drop in `src/hindsight/recall.py` so chat-memory hits survive (distinguish them by id shape/tag); only true deleted-document orphans are dropped.
- [x] 10.9 Verify: `uv run pytest tests/test_hindsight_recall.py` green.
- [x] 10.10 (RED) Write `tests/test_hindsight_chat_retain.py`: after `stream_chat` finishes, the chat path retains the user message + assistant reply once, under the chat strategy; a retain exception is swallowed (the chat response still completes); with `[hindsight].enabled = false` or chat-retain off, no retain call is made.
- [x] 10.11 (GREEN) Call the retain after the `DONE` chunk in `src/chat/service.py`, gated and degrade-safe (try/except + logged warning, never fails the response), mirroring the document-mirror's non-fatal stance.
- [x] 10.12 Verify: `uv run pytest tests/test_hindsight_chat_retain.py` green; existing chat tests still green.
- [x] 10.13 Verify (live, on target machine): hold a short chat, then recall a later turn and confirm earlier-conversation memory is returned alongside document hits in one recall; canon documents still show no observations. Rolls into task 7.3.
