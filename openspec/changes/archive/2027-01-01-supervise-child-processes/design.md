## Context

See proposal.md — Why. The Tauri shell launches four heterogeneous children
inline in `setup()` with no lifecycle model. This design covers HOW to give
them a supervisor comparable to a `docker-compose` setup.

Three facts constrain every decision below. All were verified against the
**installed** `tauri-plugin-shell` 2.6.0 (`~/.cargo/registry/.../tauri-plugin-shell-2.6.0/src/process/mod.rs`),
not docs:

1. **`Command::set_process_group(true)` exists** (`mod.rs:308`). On POSIX it
   spawns the child as a process-group leader (`command.process_group(0)`,
   `mod.rs:401`); `kill()`/drop then does `killpg(pgid, SIGKILL)`
   (`mod.rs:107`), reaping the **whole group** — children and grandchildren.
   On Windows the equivalent is a Job Object (`mod.rs:119`). This is the
   mechanism added upstream specifically for "wrappers that spawn a child"
   (the PyInstaller orphan bug, tauri-apps #1332).
2. **The plugin's kill is SIGKILL-only** (`mod.rs:99-125`). There is no
   graceful-signal path and no built-in timeout. A child that needs a clean
   shutdown (flush, teardown hooks) must be sent a graceful signal by *us*
   before we fall back to the plugin's kill.
3. **`kill_on_drop` defaults to `false`** (`mod.rs:234`). A dropped
   `CommandChild` leaves the process running — which is exactly today's leak,
   since `llama`/`hindsight`/`python-server` drop their handles into `_`
   bindings.

The four children are NOT uniform, which is the crux of the whole design:

- **llama-server** — direct in-tree child; stays in our process tree.
- **pg0** — a CLI that forks a postmaster which **daemonizes and reparents to
  init**. The `pg0 start` process is a corpse within ~1s; the real server is a
  grandchild *outside* our tree, tracked by pg0's own pidfile, stopped only via
  `pg0 stop --name` (`lib.rs:508-534`).
- **hindsight** — `uv run hindsight-api`: `uv` is a wrapper; the real Python
  process is its child (grandchild of us).
- **python-server (dev)** — `uv run … granian --reload`: wrapper **plus**
  granian spawns its own reloader workers. A process *tree*, not a process.

## Goals / Non-Goals

**Goals:**
1. One supervisor owning a table of per-child *process specs*; the four inline
   blocks in `lib.rs` collapse into entries in that table.
2. Dependency-ordered startup with per-child readiness gates; reverse-order
   shutdown.
3. Already-running detection for every child via its readiness probe (reuse,
   don't double-spawn).
4. No orphans on any exit path, including dev `Ctrl-C` (SIGINT) and SIGTERM.
5. Per-child graceful-then-timeout-then-forced shutdown contract.
6. Periodic healthchecks + restart-on-failure with capped exponential backoff.

**Non-Goals:**
- A general-purpose supervisor framework or a `docker-compose` replacement.
  This is four known children with hand-written specs, not arbitrary workloads.
- Managing pg0's postmaster directly (we defer to pg0's CLI + pidfile).
- A production launch story for hindsight/python-server (those remain dev-only;
  their existing prod TODOs are untouched by this change).
- Hot-reconfiguration of the child table at runtime; specs are fixed at build.

## Decisions

### Process groups for the in-tree children, NOT PID files

Every in-tree child (`llama`, `hindsight`, `python-server`) is spawned with
`.set_process_group(true)` and its `CommandChild` handle is **kept** in the
supervisor's state (not dropped). Shutdown calls `kill()` on the handle, which
reaps the entire group — killing the `uv` wrapper's Python grandchild and
granian's reloader workers that the current code orphans.

Alternative considered: **PID files** (the user's initial instinct). Rejected
as the general mechanism for three reasons: (a) a bare PID is reuse-racy — the
OS can recycle it, so a stale file may point at an unrelated process (mitigable
with `flock` or start-time/cmdline checks, but that reinvents what a process
group gives for free); (b) a PID file for the `uv` wrapper says nothing about
its Python grandchild or granian's workers — the actual orphan risk — so it
points at the wrong process; (c) the one child where PID-file *identity*
genuinely matters, pg0, already has its own pidfile and `pg0 stop` CLI, so we
defer to that rather than building a second PID-file system on top. PID-file
identity is used only implicitly, via pg0's own tooling.

### pg0 stays daemonized and externally-supervised

pg0 is modelled as a special "externally-supervised" child: started with
`pg0 start`, readiness-probed by SQL (`SELECT 1`), and stopped with graceful
`pg0 stop --name` — **never** the process-group SIGKILL. SIGKILL on a
postmaster is an unclean shutdown that forces crash recovery on next boot.
The supervisor does not keep (or try to kill) pg0's `CommandChild`.

Alternative considered: a foreground/no-daemonize pg0 mode so it lives in our
process group like the others (uniform handling). Rejected — pg0's daemonizing
is its designed behaviour, the downgraded pg0 version in use has its own
quirks (see `lib.rs:250-255`), and forcing it in-tree would lose the graceful
`pg0 stop` path that protects the data directory. Keeping it CLI-managed is
both safer and closer to how pg0 is meant to be run.

### Readiness probe per child, doubling as already-running detection

Each spec carries a readiness probe returning up/down:
- pg0 → SQL `SELECT 1` (today's `can_connect`, `lib.rs:13-19`, folded in).
- llama-server → HTTP `GET /v1/models` (or `/health`) on its configured port.
- hindsight → HTTP health/readiness on its port.
- python-server → HTTP health on its port.

The same probe is run **before** spawning: if it already answers, the child is
reused and not re-spawned (generalising today's pg0-only check at
`lib.rs:229-236`). This is the "I start and the sidecar is still there →
reuse, do not recreate" half of the `lib.rs:188` TODO.

Alternative considered: PID-file / port-bind probing for liveness. Rejected —
an HTTP/SQL readiness probe proves the service is actually *serving*, not just
that a process or socket exists, and it's the same check startup already needs
for the dependency gates, so there's one mechanism instead of two.

### Graceful-then-timeout-then-forced shutdown, per child

Because the plugin kill is SIGKILL-only (fact 2), the supervisor owns the
graceful step. Shutdown of an in-tree child: send a graceful signal (SIGTERM
to the process group on POSIX) → wait a bounded timeout for the readiness probe
to go down / the `Terminated` event to arrive → if it doesn't, call the
plugin's `kill()` (group SIGKILL) as the bounded fallback. pg0 uses its own
`pg0 stop --timeout` which already implements this shape. This mirrors the
canonical desktop-shell pattern (tauri-apps QwenPaw issue #6219: graceful →
bounded wait → forced fallback, idempotent stop).

Alternative considered: just call the plugin's `kill()` everywhere. Rejected —
it skips graceful teardown (granian/uvicorn lifespan handlers, hindsight
cleanup) and is outright wrong for pg0. Forced kill is the *fallback*, not the
default.

### Close the SIGINT/SIGTERM gap by routing signals through orderly shutdown

A `tokio::signal` handler (SIGINT + SIGTERM on Unix, Ctrl-C on Windows) invokes
the same orderly-shutdown routine the `RunEvent::ExitRequested` handler does,
so dev `Ctrl-C` tears everything down cleanly. The shutdown routine is made
**idempotent** (a once-guard) so a signal racing with `ExitRequested` runs it
exactly once. This fixes the leak documented at `lib.rs:506`.

Alternative considered: a Linux `PR_SET_CHILD_SUBREAPER` subreaper as the
guarantee-of-last-resort. Deferred — process groups + a signal handler cover
every current child and every exit path; a subreaper is heavier, Linux-only,
and only earns its keep against children that deliberately re-parent (which,
besides pg0 — handled separately — none of ours do). Left as an Open Question.

### Healthcheck loop + restart-on-failure with capped exponential backoff

One background task per child polls its readiness probe on a configured
interval and tracks up/down. A child that exits unexpectedly (its forwarded
`Terminated` event arrives without a shutdown having been requested) or that
fails healthchecks is restarted with **capped exponential backoff**; after N
attempts the supervisor stops retrying and surfaces a loud, persistent error
(matches the project's anti-silent-fallback stance). A child that exits during
a requested shutdown, or exits cleanly when expected, is **not** restarted.

Alternative considered: detect-and-log only, no auto-restart (the original
"advisory-only" default). Overridden by the user: they want backoff-restart so
a transient child crash self-heals the way a `docker-compose restart: on-failure`
would, with the cap + loud error preventing an infinite crash-loop.

Alternative considered: restart-always (treat every child as a must-stay-up
service). Rejected — a clean/expected exit (e.g. a child told to stop) must not
be fought by the supervisor.

### Supervisor shape: a child-spec table + owned handle state

A `ProcessSpec` describes one child (name, start command builder, readiness
probe, dependencies, stop strategy {group-signal | pg0-cli}, restart policy
{on-failure capped | never}). The supervisor holds the live `CommandChild`
handles and per-child state (starting / ready / down / giving-up). The
per-child env/arg wiring that is inline today (`build_reranker_env` at
`lib.rs:46`, the hindsight env at `:367-393`, the granian args at `:450-461`)
moves into each spec's start builder. Startup iterates specs in dependency
order, awaiting each readiness gate; shutdown iterates in reverse.

Alternative considered: keep the four blocks and bolt lifecycle onto each
inline. Rejected — the blocks are already near-identical copy-paste
(spawn + a log-forward task); a spec table removes the duplication and makes
ordering/shutdown a single loop instead of four ad-hoc sites.

## Risks / Trade-offs

- **SIGKILL-only plugin kill means our graceful step is the only graceful
  step.** If a child ignores SIGTERM, it gets SIGKILL after the timeout and
  loses its teardown. → Acceptable: bounded-wait-then-force is the standard
  contract; pg0 (the one child where unclean kill corrupts state) never takes
  this path.
- **Process-group kill on POSIX relies on the child staying in its group.** A
  child that calls `setsid()` to escape (pg0's postmaster does) would survive.
  → Mitigated: pg0 is handled by its own CLI, not group-kill; no other child
  daemonizes.
- **Restart-on-failure can mask a real, persistent failure as flapping.** →
  Mitigated by the attempt cap + loud terminal error on give-up; the cap and
  backoff are config-tunable.
- **A readiness probe can report "already running" for a *stale/foreign*
  process on the same port** (e.g. an unrelated Postgres on 5432). → Acceptable
  for a dev tool and already the behaviour today for pg0; the probe checks the
  service responds, and the pinned-port contract (backend-connectivity) assumes
  the configured port is ours.
- **Windows parity.** Group-kill maps to a Job Object in the plugin, but the
  graceful SIGTERM step has no clean Windows equivalent. → Acceptable:
  development is POSIX; Windows falls back to the forced Job-Object kill, which
  is still correct for orphan prevention (just not graceful).

## Open Questions

- Whether to add a Linux `PR_SET_CHILD_SUBREAPER` backstop later as a
  belt-and-suspenders orphan guarantee. Deferrable: it does not change the
  specs, the spec table, or the task breakdown — it would only harden an edge
  (a future child that re-parents) that no current child hits.
- Exact default values for healthcheck interval, backoff base/cap, and max
  restart attempts. Deferrable: these are config knobs with sensible built-in
  defaults; tuning them does not change behaviour contracts.
