# backend-connectivity Specification

## Purpose

How every bibliophage component (the Tauri shell and the Python data server) discovers and connects to its inference and database backends: the unified project configuration file, the explicit pinned port/credential contract shared between shell and server, OpenAI-compatible inference with a config-defined model id, fail-fast-with-a-tidy-message on backend misconfiguration, and the shared model-weights directory.

## Requirements

### Requirement: Unified project configuration file

Every bibliophage component (the Tauri shell and the Python data server) SHALL read its backend connection settings from a single project-root configuration file, `bibliophage.toml`, selected via a `--config <path>` argument. The file SHALL be organised into per-component sections (`[database]`, `[inference]`, `[embedding]`), and in a development environment all components SHALL be able to point at the same file.

#### Scenario: Components share one config file in dev

- **WHEN** the Tauri shell and the Python server are both started with `--config` pointing at the same `bibliophage.toml`
- **THEN** both resolve the same database host/port/credentials and the same inference host/port, so the server connects to exactly the backends the shell started

#### Scenario: Each side parses with its native loader

- **WHEN** the config file is read
- **THEN** the Rust side parses it via clap + config-rs and the Python side parses the identical file via pydantic-settings' `TomlConfigSettingsSource`

### Requirement: Explicit pinned backend ports and credentials

The Tauri shell SHALL start `pg0` and `llama-server` with their port, and (for the database) user, password, and database name, passed explicitly from the configuration rather than relying on either binary's built-in defaults. The database password SHALL be passed to `pg0` via the `PG0_PASSWORD` environment variable rather than a command-line flag, so it does not appear in the process list. The inference port default SHALL be 9931, matching `llama-server`'s own default, and SHALL be passed explicitly so it cannot drift between binary versions.

#### Scenario: pg0 is pinned, not auto-allocated

- **WHEN** the shell starts pg0
- **THEN** pg0 receives an explicit port, user, and database name, and its password via `PG0_PASSWORD`, so the running instance matches the connection values the Python server will use — pg0 never silently auto-allocates a different port

#### Scenario: Inference port is pinned to the configured value

- **WHEN** the shell starts llama-server
- **THEN** it passes `--host`, `--port`, and `--models-dir` from the configuration, defaulting the port to 9931, so the Python inference client's base URL always matches the listening port

#### Scenario: pgvector is enabled before schema init

- **WHEN** the database backend is started for the first time
- **THEN** the `pgvector` extension is installed into the instance before the Python server runs its schema initialisation, so vector columns can be created

### Requirement: OpenAI-compatible inference client with config-defined model

The Python inference client SHALL talk to `llama-server` over its OpenAI-compatible API at `http://<host>:<port>/v1` rather than via an Ollama-specific client. The chat model id SHALL be taken from configuration (`[inference].model_name`) — the user defines which model is correct and the client uses that id directly in the OpenAI `model` field, without querying the server to discover it at runtime. 

#### Scenario: Chat model id comes from config, not runtime discovery

- **WHEN** the chat client initialises against a llama-server in router mode
- **THEN** it uses the model id from `[inference].model_name` as configured by the user for subsequent chat requests. Swapping the served GGUF means editing `[inference].model_name` rather than relying on runtime detection

#### Scenario: Client construction does no network I/O

- **WHEN** the chat client is constructed
- **THEN** it only stores the configured base URL and model id, deferring the actual OpenAI-compatible `ChatOpenAI` build and all network contact to the first chat request, with no startup probe of the server

### Requirement: Fail-fast with a tidy message on backend misconfiguration

A missing or invalid database configuration SHALL remain a hard startup failure, but SHALL be reported as a concise, human-readable message rather than a raw validation stacktrace. Code-level defaults (`localhost`, port `5432`, user `bibliophage`, password `bibliophage`, database `bibliophage`) MAY supply the connection when nothing else is set, and the server SHALL emit a loud warning whenever the insecure default password is in effect.

#### Scenario: Invalid database config prints tidily

- **WHEN** the database configuration cannot be resolved to a valid connection
- **THEN** the server exits with a one-line explanation of what is missing or wrong, not a pydantic/Python traceback

#### Scenario: Insecure default password warns loudly

- **WHEN** the server starts using the built-in default database password
- **THEN** it logs a prominent warning that an insecure default credential is in use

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
