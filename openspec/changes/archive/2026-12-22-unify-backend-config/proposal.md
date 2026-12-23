## Why

Bibliophage now starts PostgreSQL (`pg0`) and the LLM runtime (`llama.cpp`'s `llama-server`) as processes managed by the Tauri shell (`tauri/src/lib.rs`), but the Python data server still reaches both backends through assumptions that match neither binary's actual defaults:

- `python-server/src/config.py` makes `VECTOR_DB_URL` a required field with no default, and the TODO on line 14 admits it "throws stacktraces, when values are not set". The shipped `.env.example` points at `postgresql://pgvector:***@localhost:5432/pgvector` — but `pg0 start --help` shows pg0's real defaults are user `postgres`, password `postgres`, database `postgres`, and a port that **auto-allocates when 5432 is busy**. The URL in `.env.example` matches none of them, so a fresh clone cannot connect.
- The inference client is hard-wired to `ChatOllama` (`chat/llm_access.py:11,38`) against `OLLAMA_URL` default `http://localhost:11435` with model `mistral`. The actual backend is `llama-server`, which is OpenAI-compatible, whose verified default port is **9931** (not 11435, not 8080), and which — when started with `--models-dir` as `lib.rs:34` does — runs in *router* mode where the request's `model` field selects a loaded GGUF. `mistral` names nothing it serves.
- `lib.rs` spawns both backends inheriting their built-in defaults (pg0 bare `start`, llama only `--models-dir`), while Python independently guesses different values. Nothing pins the two sides to a shared contract (`lib.rs:58-61` TODOs flag exactly this).
- Config loading is split and inconsistent: `runscript.sh` sources `.env.example` as a live base (so the broken `***` URL becomes the effective config), while `justfile`'s `dev` relies on pydantic's `env_file` and never sources it — two launchers, two effective configs, plus a `src.server` vs `server` module-root mismatch.
- The HuggingFace embedding model downloads lazily on first use into HF's default cache (`embeddings/model.py:56`), ignoring the `tauri/sidecars/cache` directory the Rust downloader (`download.rs:29`) already uses, so model weights scatter across two locations.

The goal is a fresh clone that "just works": one unified config file, explicit pinned ports/credentials shared by every component, loud-and-tidy failure when a backend genuinely isn't reachable, and all model weights in one place.

## What Changes

- Introduce a single **`bibliophage.toml`** at the project root with per-component sections (`[database]`, `[inference]`, `[embedding]`). Every component takes a `--config <path>` pointing at it; in dev, all point at the same file.
- Rust side parses the TOML with **clap** (`--config`) + **config-rs**; Python side parses the *same file* with pydantic-settings' built-in **`TomlConfigSettingsSource`** (no new dependency, env-vars still override for prod).
- `lib.rs` pins pg0 and llama-server explicitly from the config: pg0 `start -p <port> -u <user> -n <db>` with password via the `PG0_PASSWORD` env var (keeps it off the process list), plus an `install-extension pgvector` step; llama-server `--host <host> --port <port> --models-dir <dir>`. **The default inference port is 9931**, matching llama-server's real default, passed explicitly so it never drifts.
- Replace `ChatOllama` with **`ChatOpenAI`** (langchain-openai) pointed at `http://<host>:<port>/v1`. Because llama-server runs in router mode, the client **discovers the served model via `GET /v1/models` at startup** rather than hardcoding a name.
- Rename the `OllamaConfig` block to **`InferenceConfig`** with the **`INFERENCE_`** env prefix.
- Database config stays a **hard requirement** but a missing/invalid value is caught and printed as a tidy one-line message, not a pydantic stacktrace. Code-level defaults (`localhost`, `5432`, user `bibliophage`, password `bibliophage`, db `bibliophage`) are allowed, with a **loud warning** when the insecure default password is in use.
- Remove the `.env` / `.env.example` sourcing and the `runscript.sh`-vs-`just` split; with sane defaults + the unified TOML, env juggling is unnecessary. One documented launch path, one module root.
- Point the embedding model loader at the shared **`cache_dir`** (under `tauri/sidecars/cache`) via `cache_folder`, with a `TODO` that unifying the on-disk layout properly is later work. Pre-warm the model at startup and assert its dimension against the DB schema.

## Capabilities

### New Capabilities
- `backend-connectivity`: how every bibliophage component discovers and connects to its inference and database backends — the unified config file, the explicit pinned port/credential contract shared between the Tauri shell and the Python server, model discovery in router mode, fail-fast-with-a-tidy-message on unreachable backends, and the shared model-weights directory.

## Impact

- **Config (new)**: `bibliophage.toml` at repo root — `[database]` (host/port/user/password/name), `[inference]` (host/port 9931/models_dir), `[embedding]` (cache_dir/model_name).
- **Python `config.py`**: add `TomlConfigSettingsSource` + `--config` handling; rename `OllamaConfig` → `InferenceConfig` (`INFERENCE_` prefix); give database fields code defaults with an insecure-password warning; catch `ValidationError` in `get_settings()` and exit with a one-line message.
- **Python `chat/llm_access.py`**: `ChatOllama` → `ChatOpenAI` at `/v1`; model discovered via `GET /v1/models`; keep temperature/max_tokens/timeout; retry on llama-server's 503-while-loading.
- **Python `embeddings/model.py`**: pass `cache_folder=<cache_dir>`; add unify-layout `TODO`.
- **Python `server.py`**: lifespan pre-warms the embedding model and asserts embedding dim vs `vectors.sql`; startup preflight pings DB + llama `/health`.
- **Rust `tauri/src/lib.rs`**: read `bibliophage.toml`; pin pg0 flags (port/user/db + `PG0_PASSWORD` env) and run `install-extension pgvector`; pin llama `--host/--port/--models-dir`.
- **Rust `tauri/Cargo.toml`**: add `clap` + `config` (config-rs) dependencies.
- **Removed**: `python-server/.env.example`; `.env` sourcing in `runscript.sh`; the `env_file` reliance in `config.py`. `justfile`/`runscript.sh` converge on one module root.
- **Out of scope**: a production secret-management story (prod still overrides via env); bundling model weights for offline first-run (one-time online download stays acceptable); unifying the two on-disk cache layouts (flat GGUF vs nested HF cache) — left as a `TODO`.
