## Why

The python-server's RAG is a single pgvector cosine search (`chat/service.py` → `db.search_similar`): top-k by one embedding, no keyword arm, no fusion, no reranking, no token budget. A rulebook corpus full of proper nouns (spell names, feat names, class features) is exactly where single-vector recall is weakest — "the feat that lets you cast while grappled" and the literal string "Deft Hands" each miss what the other finds. Hindsight (MIT) already implements 4-way fused + cross-encoder-reranked + token-budgeted recall over Postgres+pgvector, and in `chunks` extraction mode it stores chunk text verbatim with no LLM extraction and no per-document cost. We can borrow its retriever without surrendering ownership of our documents.

## What Changes

- Add a Hindsight retrieval sidecar that the python-server mirrors documents into and queries, with the python-server remaining the single source of truth. Hindsight holds a disposable, rebuildable index — never authoritative data.
- Mirror on write: `DocumentService.StoreDocument` / `UpdateDocument` / `DeleteDocument` (and `PdfService.LoadPdf`) propagate to Hindsight `retain` / `delete`, keyed by the python-server `document_id` so every Hindsight hit maps back to the owning row.
- Retain each document under a Hindsight retain *strategy* chosen from its own `document_type` tag, so canonical references and free-form notes get different treatment in one bank: canon (e.g. `document_type: rules`) ingests `verbatim` with observation/consolidation OFF — the exact text is preserved and entity/temporal-indexed, but the LLM forms no synthesized "opinions" over authoritative rules; notes (e.g. `document_type: campaign_notes`) ingest `concise` with observations ON, so Hindsight's memory layer (observations, mental models) reasons over emergent story. A document with no recognized `document_type` falls back to a safe default strategy. The python-server stays the single source of truth; Hindsight's extracted facts/observations are derived, rebuildable data, never authoritative.
- Wire Hindsight's LLM (needed for extraction/observations) to the already-running llama-server over its OpenAI-compatible `/v1`, so no second model server and no API key — consistent with the embeddings wiring.
- Add a retrieval adapter the chat path can call to run Hindsight `recall(..., include_chunks=true)` and map returned chunks back to python-server documents, as an alternative retrieval source alongside the existing `search_similar`. Wiring chat to prefer it is behind a config switch; the existing single-vector path stays the default-safe fallback.
- Run Hindsight as a local, shell-managed process on a pinned port, configured from a new `[hindsight]` section in `bibliophage.toml`, pointed at a dedicated database on the already-pinned pg0 instance via `HINDSIGHT_API_DATABASE_URL`. No runtime discovery: host, port, bank id and database are config-defined, consistent with the existing backend-connectivity stance.
- Fail-fast and degrade safe: if the sidecar is unreachable the python-server logs a loud warning and continues serving from its own store; a mirror failure never fails the authoritative write.

## Capabilities

### New Capabilities
- `hindsight-retrieval-sidecar`: the contract for the Hindsight sidecar — how it is configured and addressed, how python-server documents are mirrored into it keyed by `document_id` under a per-`document_type` retain strategy (canon verbatim + observations off; notes concise + observations on; default fallback), how its LLM is pointed at llama-server, how recall is queried and mapped back to documents, and the source-of-truth and degrade-safe guarantees.

### Modified Capabilities
<!-- None. The new [hindsight] config section, strategies, and shell-managed process are specified entirely within the new capability so backend-connectivity's requirements are untouched. -->

## Impact

- `python-server/src/config.py` — new `[hindsight]` settings section (enabled, host, port, bank_id, database_url, chat_retrieval switch, a `document_type`→strategy map with a default strategy, and the external-reranker knobs).
- `python-server/src/` — new `hindsight/` module: a thin client wrapper (ensure_bank configures retain strategies; retain takes a strategy + observation flag; recall/delete), a mirror hook that derives the strategy from the document's `document_type` tag, and a recall adapter for the chat path.
- `python-server/src/documents/service.py`, `ingestion/service.py` — call the mirror hook after an authoritative write/delete, passing the document's tags so the mirror can read `document_type`.
- `python-server/src/chat/service.py` — optional recall source selection behind the config switch.
- `python-server/pyproject.toml` — add the `hindsight-client==1.4.1` Python HTTP-client dependency.
- Tauri shell + `bibliophage.toml` — start the `hindsight-api` console-script (from Hindsight's own venv) with pinned `--port`, `HINDSIGHT_API_DATABASE_URL` on pg0, embeddings AND the general LLM pointed at llama-server's `/v1`, and the local ONNX reranker — matching how pg0 and llama-server are launched today.
- New tests under `python-server/tests/` for the client wrapper, strategy selection, mirror hook, and recall adapter (TDD red first).
