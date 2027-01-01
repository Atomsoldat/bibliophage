# Supervise child processes (orderly lifecycle for the Tauri-launched sidecars)

## Why

The Tauri shell launches four heterogeneous child processes — `llama-server`,
`pg0`, the `hindsight-api` sidecar, and (in dev) the `granian` python-server —
but has no lifecycle model for them. Each is spawned inline in `setup()` with
copy-pasted spawn+log-forward blocks (`tauri/src/lib.rs:156`, `:247`, `:357`,
`:446`), and the code itself documents the gaps:

- **No orphan prevention.** `llama-server`, `hindsight`, and `python-server`
  keep their `CommandChild` handles in throwaway bindings (`_child_llama`,
  `_child_hindsight`, `_child_pyserver`). The plugin defaults to
  `kill_on_drop = false` (verified in the installed `tauri-plugin-shell`
  2.6.0 source, `process/mod.rs:234`), so a dropped handle **leaves the
  process running**. Worse, `hindsight` and `python-server` are launched via
  `uv run …`, a wrapper that spawns the real process as a *child*; and
  `granian --reload` spawns its own reloader workers — so even killing the
  tracked process would orphan grandchildren.
- **No clean shutdown for the trees.** Only `pg0` is stopped on exit
  (`lib.rs:508-534`, via `pg0 stop --name`). The other three get no shutdown
  path at all. `python-server`'s block literally carries
  `// TODO: readiness wait, clean shutdown of granian process tree on exit`
  (`lib.rs:435`).
- **Ctrl-C leaks everything.** The `RunEvent::ExitRequested` handler never
  fires on `SIGINT`, which the code calls out: *"this does not catch
  `CTRL + C`-ing the dev process … so our cleanup doesn't run"* (`lib.rs:506`).
  Every dev `Ctrl-C` leaks the full set, including pg0's daemonized postmaster.
- **Already-running detection only exists for Postgres.** `can_connect` /
  `wait_until_ready` (`lib.rs:13-30`) answer "is pg0 already up?" so the shell
  reuses it instead of double-spawning. `llama`, `hindsight`, and
  `python-server` have no such probe — a second shell instance blindly spawns
  duplicates on already-bound ports.
- **No orphan *handling*, no healthchecks, no restart.** The pg0 block's
  `// TODO: robustify the sidecar handling; i start and sidecar is still there?
  -> nuke/reuse, do not recreate …` (`lib.rs:188`) is unimplemented. Nothing
  notices a child that dies mid-session, and nothing restarts it.

The ask is to bring child-process management at least level with a
`docker-compose` setup: orderly startup and shutdown, orphan prevention and
handling, periodic healthchecks, and restart-on-failure.

## What Changes

- Add a **process-supervisor module** to the Tauri shell that owns a table of
  child *process specs* (one per child) and replaces the four inline
  spawn+forward blocks in `setup()`. Each spec declares: how to start, a
  **readiness probe**, how to stop (graceful vs forced), a **restart policy**,
  and its **dependencies** (what must be ready first).
- **Orderly startup** in dependency order with per-child readiness gates:
  pg0 ready before hindsight and python-server; llama ready before hindsight
  (hindsight uses llama for embeddings/LLM). Generalises today's pg0-only
  `wait_until_ready`.
- **Already-running detection for every child**, not just Postgres: each spec's
  readiness probe (SQL for pg0, HTTP for llama/hindsight/python-server)
  answers "is it already up?" so a second shell reuses rather than
  double-spawns.
- **Orphan prevention** via `Command::set_process_group(true)` (verified
  present in `tauri-plugin-shell` 2.6.0, `process/mod.rs:308`) plus **kept
  handles** for the in-tree children. On POSIX this spawns each child as a
  process-group leader and `kill()` reaps the whole group with
  `killpg(pgid, SIGKILL)` (`process/mod.rs:107`), killing the `uv`/granian
  grandchildren the current code orphans. pg0 is the exception: it daemonizes
  out of our tree and is managed via its own CLI (`pg0 start`/`stop` + pidfile).
- **Orderly shutdown** in reverse dependency order: a **graceful-then-timeout-
  then-forced** contract per child. pg0 gets graceful `pg0 stop` (never
  SIGKILL — SIGKILL on a postmaster is an unclean shutdown). The in-tree trees
  get a graceful signal where supported, then the process-group kill as the
  bounded fallback.
- **Close the SIGINT/SIGTERM gap**: install a signal handler that routes
  through the same orderly-shutdown path, so dev `Ctrl-C` tears everything
  down cleanly.
- **Periodic healthchecks**: a background task per child polls its readiness
  probe on an interval and marks the child up/down.
- **Restart-on-failure with capped exponential backoff**: a child that exits
  unexpectedly or fails its healthcheck is restarted with backoff; after a
  capped number of attempts the supervisor gives up and surfaces a loud error
  rather than looping. Clean/expected exits are not restarted.
- Retire the four copy-pasted spawn+log-forward blocks in `lib.rs`; the
  per-child env/arg wiring (e.g. `build_reranker_env`, the hindsight env) moves
  into that child's spec.

## Capabilities

### New Capabilities
- `child-process-supervision`: the lifecycle contract for the processes the
  Tauri shell launches — dependency-ordered startup with readiness gates,
  already-running detection, orphan prevention (process groups) and handling,
  graceful-then-forced shutdown, the SIGINT/SIGTERM shutdown path, periodic
  healthchecks, and restart-on-failure with capped backoff.

### Modified Capabilities
<!-- None. backend-connectivity's pinned-ports/credentials contract is
     unchanged; supervision is a new, orthogonal concern. -->

## Impact

- `tauri/src/lib.rs` — the four inline spawn blocks (`:156`, `:247`, `:357`,
  `:446`) and the exit handler (`:508`) are replaced by calls into the new
  supervisor; `can_connect`/`wait_until_ready` fold into it as the pg0
  readiness probe.
- New `tauri/src/supervisor.rs` (module name TBD in design) — the supervisor,
  the process-spec type, readiness probes, the healthcheck/restart loop, and
  the signal handler.
- `tauri/Cargo.toml` — a signal-handling dependency (e.g. `tokio::signal`,
  already available via the `tokio` dep) and possibly a subreaper/process-group
  helper; the shell plugin's `set_process_group` needs no new dependency.
- `bibliophage.toml` — may gain optional per-child supervision knobs
  (healthcheck interval, restart cap/backoff) under a new section; defaults
  chosen so an unconfigured file behaves sensibly.
- No data migrations (prototyping stage; store is disposable).
