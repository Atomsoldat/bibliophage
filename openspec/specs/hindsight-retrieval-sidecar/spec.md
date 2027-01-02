# hindsight-retrieval-sidecar Specification

## Purpose

Define how bibliophage runs and uses a Hindsight retrieval sidecar: a disposable, rebuildable index that the python-server mirrors its documents into and queries for higher-quality retrieval, while the python-server remains the single source of truth for all document data.

## Requirements

### Requirement: Config-defined, shell-managed Hindsight sidecar

The Hindsight sidecar SHALL be configured from a `[hindsight]` section of `bibliophage.toml` (enabled flag, host, port, bank id, database connection, extraction mode) and addressed only via those configured values. The python-server SHALL NOT discover the sidecar endpoint, bank, or any model at runtime — no probing, no `GET /v1/models`, no port auto-detection. The Tauri shell SHALL start the `hindsight-api` process with its port passed explicitly from configuration and its database selected via an explicit connection string, consistent with how pg0 and llama-server are launched, and SHALL point it at a dedicated database on the already-pinned pg0 instance rather than letting it embed its own Postgres.

#### Scenario: Endpoint and bank come from config, not discovery

- **WHEN** the python-server's Hindsight client is constructed
- **THEN** it uses the host, port, and bank id from the `[hindsight]` configuration section directly, issuing no discovery or model-detection round-trip before its first real request

#### Scenario: Sidecar runs on a pinned port against the shared pg0

- **WHEN** the Tauri shell starts the Hindsight sidecar
- **THEN** it passes the configured port explicitly and a database connection string pointing at a dedicated database on the shared pg0 instance, so the python-server's configured endpoint always matches the listening port and no second Postgres is started

### Requirement: python-server is the single source of truth; Hindsight is a disposable mirror

Hindsight SHALL hold only a mirror of documents owned by the python-server, keyed by the python-server's own `document_id`. Hindsight SHALL NOT be the authoritative store for any document, and the system SHALL be able to reconstruct the entire Hindsight index by replaying python-server documents. A rebuild/reindex operation SHALL exist that mirrors all current python-server documents into Hindsight without requiring any pre-existing Hindsight data to be preserved.

#### Scenario: Mirrored document shares the python-server document id

- **WHEN** a python-server document is mirrored into Hindsight
- **THEN** it is stored under the same `document_id` as the owning python-server row, so any later recall hit can be mapped back to that authoritative row

#### Scenario: Index is rebuildable from the source of truth

- **WHEN** the reindex operation runs against an empty or stale Hindsight bank
- **THEN** it mirrors every current python-server document into Hindsight, restoring the index purely from the authoritative store with no dependency on prior Hindsight contents

### Requirement: Per-document-type retain strategy with observation gating

The sidecar bank SHALL be configured with named Hindsight retain strategies, and each document SHALL be mirrored under the strategy selected from its `document_type` tag via a configurable `[hindsight]` map. Canonical/authoritative documents SHALL be retained with their text preserved verbatim and with observation/consolidation (and therefore mental-model) synthesis DISABLED, so the LLM produces no interpretive memory over authoritative text. Free-form note documents SHALL be retained with observation/consolidation ENABLED so Hindsight's memory layer reasons over them. A document whose `document_type` is unrecognized or absent SHALL be mirrored under a configurable default strategy. All document kinds SHALL share one bank so a single recall spans them.

#### Scenario: Canonical document is stored verbatim without interpretive synthesis

- **WHEN** a document whose `document_type` maps to the canonical strategy is mirrored into the sidecar
- **THEN** its text is retained verbatim under that strategy with observation/consolidation disabled, so no synthesized observations or mental models are produced for that document

#### Scenario: Note document is retained with observations enabled

- **WHEN** a document whose `document_type` maps to the notes strategy is mirrored into the sidecar
- **THEN** it is retained under that strategy with observation/consolidation enabled, so Hindsight's memory layer may form and evolve observations over it

#### Scenario: Unrecognized document type falls back to the default strategy

- **WHEN** a document is mirrored whose `document_type` tag is absent or not in the configured map
- **THEN** it is retained under the configured default strategy rather than failing the mirror

### Requirement: Hindsight's models are served by the local llama-server

The sidecar's embeddings and general-purpose LLM SHALL be configured to use the already-running llama-server over its OpenAI-compatible endpoint, requiring no separate model server and no external API key. The reranker SHALL default to the local ONNX reranker provisioned in the sidecar's environment, while an external reranker MAY be selected purely by `[hindsight]` configuration without code changes.

#### Scenario: Extraction and embeddings use llama-server

- **WHEN** the sidecar retains a document under a strategy that invokes the LLM
- **THEN** both its embeddings and its extraction/observation LLM calls are issued against the configured llama-server endpoint, with no external provider or API key required

### Requirement: Mirror on authoritative write and delete

A successful authoritative document write (store, update, or PDF load) and a successful authoritative delete SHALL propagate to the sidecar — a write as a retain under the document's id, a delete as a removal of that document from the sidecar. The mirror SHALL run after the authoritative database operation has committed.

#### Scenario: Store and update propagate to the sidecar

- **WHEN** the python-server stores or updates a document and the authoritative write commits
- **THEN** the same content is retained into the sidecar under the document's id, replacing any prior mirrored content for that id

#### Scenario: Delete propagates to the sidecar

- **WHEN** the python-server deletes a document and the authoritative delete commits
- **THEN** the document is removed from the sidecar so it can no longer be returned by recall

### Requirement: Recall is queried and mapped back to python-server documents

The python-server SHALL be able to retrieve context by querying the sidecar's recall with verbatim source chunks requested. A recall hit that carries a python-server `document_id` SHALL be mapped back to the owning document, and a hit whose `document_id` names a document that no longer exists SHALL be dropped rather than surfaced. A recall hit that is not owned by a python-server document — a derived memory unit (extracted fact, observation, or world memory) with no `document_id`, or conversation memory keyed by a `chat:` id — SHALL be kept and surfaced as memory, since these are Hindsight's memory layer and map to no document row. Routing the chat path through sidecar recall SHALL be selectable by configuration; when not selected, the existing single-vector similarity search remains in use.

#### Scenario: Document recall hits resolve to owning documents

- **WHEN** the recall adapter queries the sidecar for a chat message with source chunks requested
- **THEN** it returns the retrieved chunk text together with the owning python-server `document_id` for each document hit, dropping any hit whose named document no longer exists in the python-server

#### Scenario: Derived and conversation memory hits are kept

- **WHEN** recall returns a hit with no `document_id` (a derived fact/observation/world memory) or a `chat:`-keyed conversation-memory hit
- **THEN** the hit is surfaced as memory rather than dropped as a missing-document orphan

#### Scenario: Chat retrieval source follows configuration

- **WHEN** the configured chat retrieval source is the sidecar
- **THEN** the chat path obtains its context chunks from sidecar recall; and **WHEN** it is not, the chat path uses the existing pgvector similarity search unchanged

### Requirement: Degrade-safe when the sidecar is disabled or unreachable

A sidecar mirror failure SHALL NOT fail the authoritative write or delete: the python-server SHALL log a prominent warning and report the authoritative operation as successful. When the sidecar is disabled by configuration or its endpoint is unreachable, retrieval SHALL fall back to the existing pgvector similarity search, and the python-server SHALL continue serving from its own store.

#### Scenario: Mirror failure does not fail the authoritative operation

- **WHEN** an authoritative write or delete commits but the subsequent sidecar mirror call fails
- **THEN** the python-server logs a loud warning and still reports the authoritative operation as successful, leaving repair to the reindex operation

#### Scenario: Retrieval falls back when the sidecar is absent

- **WHEN** the sidecar is disabled by configuration or its endpoint cannot be reached during retrieval
- **THEN** the python-server retrieves context via the existing pgvector similarity search instead of failing the request

### Requirement: Chat turns are retained as conversation memory

When the sidecar is enabled, a completed chat turn SHALL be retained into the same bank as documents, as conversation memory, under a dedicated chat strategy that is distinct from the document strategies and runs with observation/consolidation enabled. Conversation memory SHALL NOT be keyed by a python-server `document_id` — it is not owned by any document — and a recall SHALL return conversation memory alongside document hits so either may inform an answer. Retaining a chat turn SHALL be degrade-safe: a retain failure SHALL be logged and SHALL NOT affect the chat response already delivered, and when the sidecar is disabled no retain SHALL be attempted.

#### Scenario: A completed chat turn becomes conversation memory

- **WHEN** a chat turn finishes streaming and the sidecar is enabled
- **THEN** the user message and assistant reply are retained into the bank as a single conversation memory under the chat strategy, not keyed by any python-server document id

#### Scenario: Recall spans conversation memory and documents

- **WHEN** the chat path queries recall after conversation memory has been retained
- **THEN** the results may include both conversation-memory hits and document hits, and conversation-memory hits are not dropped as missing-document orphans

#### Scenario: Chat-memory retention is degrade-safe

- **WHEN** retaining a completed chat turn fails, or the sidecar is disabled
- **THEN** the chat response is unaffected — on failure a warning is logged and the response still completes, and when disabled no retain is attempted
