# Capability: backend-connectivity

## ADDED Requirements

### Requirement: Embeddings served over the OpenAI-compatible endpoint

The Python server SHALL generate text embeddings by calling `llama-server`'s OpenAI-compatible `POST /v1/embeddings` endpoint at the configured inference base URL, rather than running an in-process embedding model. The embedding model SHALL be a GGUF served from the shared `models_dir` cache by the same `llama-server` that serves chat. The embedding model id SHALL be taken from configuration (`[embedding].model_name`) — the user defines which model is correct and the client uses that id directly, without querying the server to discover it at runtime. The Python server SHALL NOT depend on PyTorch for embedding generation.

#### Scenario: Embeddings come from the inference server

- **WHEN** the Python server embeds a chunk or a query
- **THEN** it issues a `POST /v1/embeddings` request to `llama-server` at the configured inference base URL, using the configured `[embedding].model_name`, and uses the returned vector, rather than loading a local PyTorch embedding model

#### Scenario: Embedding model id comes from config, not runtime discovery

- **WHEN** the embedding client is constructed
- **THEN** it uses the model id from `[embedding].model_name` as configured by the user, without issuing a `GET /v1/models` discovery request or any runtime model-detection round-trip

### Requirement: Embedding model is downloadable from the shell UI

The Tauri shell SHALL provide a user-triggered download for the embedding model GGUF into the shared model-weights cache directory, alongside the existing chat-model download. The download SHALL verify the fetched file against a pinned SHA-256 and re-download on mismatch, matching the existing chat-model download's integrity behaviour.

#### Scenario: User downloads the embedding model

- **WHEN** the user triggers the embedding-model download from the shell's settings UI
- **THEN** the embedding GGUF is fetched into the shared cache directory and verified against its pinned SHA-256, with a success or error message surfaced in the UI

#### Scenario: Existing valid embedding file is not re-downloaded

- **WHEN** the embedding GGUF already exists in the cache with the expected SHA-256
- **THEN** the download step verifies the hash and skips re-fetching

## MODIFIED Requirements

### Requirement: Shared model-weights directory and startup pre-warm

All components SHALL download and look for model weights under one shared directory configured per component (resolving to `tauri/sidecars/cache`), so the chat GGUF and the embedding GGUF live under a single parent. The embedding model SHALL be a GGUF in that shared directory, served by `llama-server`, not a HuggingFace model cached in HuggingFace's user-home layout. The Python server SHALL pre-warm the embedding path at startup (establishing connectivity to the inference server's `/v1/embeddings` endpoint and obtaining one vector) and SHALL assert the embedding output dimension against the expected embedding dimension (a fixed design constant that must equal the vector width declared in the database schema), failing loudly on a mismatch rather than corrupting search silently.

#### Scenario: Embedding model uses the shared cache directory

- **WHEN** the embedding model is provisioned
- **THEN** its GGUF weights live under the configured shared cache directory (the same parent as the chat GGUF), served by llama-server, rather than in a separate HuggingFace user-home cache

#### Scenario: Embedding dimension mismatch fails loudly

- **WHEN** the embedding endpoint's output dimension does not match the vector dimension declared in the database schema
- **THEN** startup fails with a clear one-line message instead of allowing dimension-mismatched vectors to be stored

#### Scenario: Startup pre-warms the embedding path

- **WHEN** the Python server starts
- **THEN** it exercises the embedding path once (a single embedding call against the inference server) at a visible startup log line, so a missing embedding model surfaces as an early, loud error rather than inside a user's first request
