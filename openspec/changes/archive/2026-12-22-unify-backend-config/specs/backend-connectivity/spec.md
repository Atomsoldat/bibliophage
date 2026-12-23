# Capability: backend-connectivity

## ADDED Requirements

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

### Requirement: OpenAI-compatible inference client with model discovery

The Python inference client SHALL talk to `llama-server` over its OpenAI-compatible API at `http://<host>:<port>/v1` rather than via an Ollama-specific client. Because the server runs in router mode (`--models-dir`), the client SHALL discover the served model name via `GET /v1/models` at startup rather than hardcoding a model name. The client SHALL tolerate the server's "model still loading" (HTTP 503) state on first contact by retrying rather than surfacing an immediate error.

#### Scenario: Model name is discovered, not hardcoded

- **WHEN** the inference client initialises against a llama-server in router mode
- **THEN** it queries `GET /v1/models` and uses a served model id for subsequent chat requests, so adding or swapping a GGUF in the models directory needs no configuration change

#### Scenario: First request tolerates model loading

- **WHEN** the first inference request arrives while llama-server is still loading its model and returns HTTP 503
- **THEN** the client retries with backoff rather than failing the request outright

### Requirement: Fail-fast with a tidy message on backend misconfiguration

A missing or invalid database configuration SHALL remain a hard startup failure, but SHALL be reported as a concise, human-readable message rather than a raw validation stacktrace. Code-level defaults (`localhost`, port `5432`, user `bibliophage`, password `bibliophage`, database `bibliophage`) MAY supply the connection when nothing else is set, and the server SHALL emit a loud warning whenever the insecure default password is in effect.

#### Scenario: Invalid database config prints tidily

- **WHEN** the database configuration cannot be resolved to a valid connection
- **THEN** the server exits with a one-line explanation of what is missing or wrong, not a pydantic/Python traceback

#### Scenario: Insecure default password warns loudly

- **WHEN** the server starts using the built-in default database password
- **THEN** it logs a prominent warning that an insecure default credential is in use

### Requirement: Shared model-weights directory and startup pre-warm

All components SHALL download and look for model weights under one shared directory configured per component (resolving to `tauri/sidecars/cache`), so GGUF files and the embedding model cache live under a single parent even if their on-disk layouts differ. The Python server SHALL pre-warm the embedding model at startup and SHALL assert the model's embedding dimension against the database vector schema, failing loudly on a mismatch rather than corrupting search silently.

#### Scenario: Embedding model uses the shared cache directory

- **WHEN** the embedding model is loaded
- **THEN** its weights are read from / written to the configured shared cache directory rather than HuggingFace's user-home default

#### Scenario: Embedding dimension mismatch fails loudly

- **WHEN** the configured embedding model's output dimension does not match the vector dimension declared in the database schema
- **THEN** startup fails with a clear message instead of allowing dimension-mismatched vectors to be stored
