## Context

See proposal.md — Why. The verified facts this design rests on come from probing the actual fetched binaries, not documentation:

- `llama-server --help` (build `b13171`): default `--port` is **9931**, default `--host` is `127.0.0.1`. `--models-dir PATH` puts the server in **router mode** ("directory containing models for the router server (default: disabled)"), where the request's `model` field selects which loaded GGUF answers. `-m`/`-hf` single-model flags, `--host`, `--port`, `--api-key` all exist. It serves the OpenAI-compatible `POST /v1/chat/completions` and exposes `GET /v1/models` and `/health`.
- `pg0 start --help` (v0.18.1): `-p/--port` (**auto-allocates if the default is in use** — non-deterministic unless pinned), `-u/--username` default `postgres`, `-P/--password` default `postgres` and **also readable from `PG0_PASSWORD`** (which "keeps it out of the process list"), `-n/--database` default `postgres`, `--name` instance default `default`. pgvector is a separate `pg0 install-extension pgvector` step; it is not enabled by default.
- Python config is pydantic-settings v2 (`pydantic-settings>=2.12` in `pyproject.toml`), which ships `TomlConfigSettingsSource`. `langchain-community` is already a dependency; `langchain-openai` is not yet.
- The embedding model is loaded by `HuggingFaceEmbeddings` (`langchain-huggingface`), which accepts a `cache_folder` kwarg; device auto-detection in `embeddings/model.py:23-45` stays as-is.
- `lib.rs` currently spawns llama as a bundled command (not a tauri sidecar) and pg0 as a sidecar; this design keeps that split and only changes the arguments and adds config reading.

## Goals / Non-Goals

**Goals:**
1. One `bibliophage.toml` at the project root, read by every component via `--config`, as the single source of truth for backend connection settings.
2. Explicit, pinned port/credential contract shared between the Tauri shell (spawn side) and the Python server (connect side) — no reliance on either binary's drifting defaults.
3. Correct inference: OpenAI-compatible client against llama-server with model discovery, replacing the Ollama client.
4. Fresh-clone "just works": sane code defaults, no `.env` juggling, tidy fail-fast on genuine misconfiguration, all model weights under one directory.

**Non-Goals:**
- A production secret-management story — prod still overrides via environment variables; this change only makes the *dev* default coherent.
- Bundling model weights for fully-offline first run — a one-time online download remains acceptable.
- Unifying the two on-disk cache layouts (flat `.gguf` vs nested HF `models--org--name/`) — they coexist under one parent dir, with a `TODO`.
- Changing the RPC surface, the document/graph schema, or the embedding model choice.

## Decisions

### `bibliophage.toml` with per-component sections, two native parsers

The file lives at the repo root with `[database]` (host, port, user, password, name), `[inference]` (host, port, models_dir), and `[embedding]` (cache_dir, model_name). Rust reads it with clap (`--config`) + config-rs; Python reads the same file with pydantic-settings' `TomlConfigSettingsSource`, so env vars still override for prod and nested sections map to nested settings models.

Alternative considered: a single shared parser, e.g. wrapping a Rust config crate for Python. Rejected — there is no clean shared parser across the two languages; forcing one is more fragile than two well-chosen native loaders reading the same bytes. `TomlConfigSettingsSource` is already part of the installed pydantic-settings, so "use what's already there" is honoured.

### Each component names its own model/cache path; they just converge on disk

Rather than one canonical `model_weights_dir` string resolved relative to the TOML, each section carries its own path key (`[inference].models_dir`, `[embedding].cache_dir`) written to be correct from *that* component's working directory, both ending at `tauri/sidecars/cache`. The requirement is same-dir-on-disk, not same-string.

Alternative considered: a single key resolved relative to the TOML file's location. Rejected per the user's direction — per-section paths are simpler to reason about given the components run from different cwds, and avoid a path-rewriting step.

### Pin pg0 explicitly; password via `PG0_PASSWORD`; install pgvector first

`lib.rs` starts pg0 with explicit `-p`, `-u`, `-n` from the config and sets `PG0_PASSWORD` in the child's environment (not `-P`), so the password never lands in `ps` output. Before the Python server initialises the schema, `pg0 install-extension pgvector` runs so `vectors.sql`'s vector columns can be created. The Python `VECTOR_DB_URL` is assembled from the same section.

Alternative considered: keep bare `pg0 start` and let it auto-allocate. Rejected — auto-allocation makes the port non-deterministic, which is the exact failure mode (Python guessing 5432) this change exists to kill.

### Pin llama to 9931 and keep router mode; client discovers the model

`lib.rs` passes `--host`, `--port` (default 9931, matching the binary), and `--models-dir` from config. The Python client is `ChatOpenAI` at `http://<host>:<port>/v1`. Since router mode means `model` selects a file, the client calls `GET /v1/models` at startup and uses a served id — so dropping a new GGUF into the cache needs no config edit. First-call HTTP 503 ("loading model") is retried with backoff.

Alternative considered: single-model mode (`-m <file>`) with a `"local"` sentinel. Rejected per the user's direction — router mode preserves the "cache of many models" vision and removes the hardcoded model name entirely.

### Database required, but fail tidy; code defaults with an insecure-password warning

`get_settings()` catches pydantic's `ValidationError` and exits with a one-line message naming the missing/invalid field instead of a traceback (resolving the `config.py:14` TODO). Database fields get code defaults (`localhost`/`5432`/`bibliophage`/`bibliophage`/`bibliophage`); when the default password is in effect the server logs a prominent warning.

Alternative considered: make the DB URL optional with a silent default. Rejected — the user wants a hard failure on genuine misconfiguration; defaults are a dev convenience, not a license to boot silently against an unknown DB.

### Drop `.env` juggling; pre-warm embeddings and assert dimension

With defaults + the TOML, `config.py` stops reading `.env`, `runscript.sh` stops sourcing `.env.example`, and `.env.example` is deleted; `runscript.sh` and `justfile` converge on one module root. The embedding loader gets `cache_folder=<cache_dir>` plus a unify-layout `TODO`. The FastAPI lifespan pre-warms the embedding model (so the ~1.3 GB download happens at a visible log line, not inside a user's first chat) and asserts the model's output dimension against the `vector(N)` in `vectors.sql`, failing loudly on mismatch.

Alternative considered: keep lazy embedding load. Rejected — lazy load hides both the first-run download stall and the silent dimension-mismatch corruption; pre-warm + assert turns both into visible, early signals.

## Risks / Trade-offs

- llama-server flag/behaviour is version-pinned to build `b13171`; a future bump could rename flags or change router semantics. → Mitigated by: pinning the build in `fetch_binaries.sh` and re-probing `--help` on any bump; the config indirection means only `lib.rs` arg-wiring changes, not the whole stack.
- `GET /v1/models` adds a startup round-trip to llama-server and assumes at least one model is loaded. → Acceptable: it is one call, guarded by the same 503-retry as chat; an empty model list is a clear, loud startup error (no model to serve) rather than a mid-chat 404.
- Code-level default credentials are insecure if they leak into a non-dev deployment. → Mitigated by: the loud insecure-password warning and env-var override for prod; the defaults exist only so a fresh dev clone boots.
- The two cache layouts (flat GGUF, nested HF) share a parent dir but are not uniform. → Acceptable: documented as a `TODO`; "same dir on disk" is the user's stated bar, not identical layout.
- Removing `.env` support could surprise an existing local workflow that relied on it. → Mitigated by: env-var overrides still work via pydantic-settings; only the `.env`-*file* sourcing goes away, and the unified TOML + defaults replace it.
