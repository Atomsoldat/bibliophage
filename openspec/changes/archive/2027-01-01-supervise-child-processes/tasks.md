# Tasks — Supervise child processes

Red/green TDD throughout: each implementation task is preceded by a task that
writes its failing test first. Some supervisor behaviour is inherently
integration-shaped (spawning real `uv`/`pg0`/`llama` processes inside a Tauri
`setup()` closure) and cannot be unit-tested in isolation; those tasks pair a
pure-logic unit test where one exists and a scripted manual verification where
it does not. Pure, testable units (backoff schedule, dependency ordering,
shutdown once-guard, spec-table wiring) get real `#[test]`s.

## 1. Supervisor module scaffold and process-spec model

- [x] 1.1 Write failing tests for a `ProcessSpec` table: construct the four
      child specs (llama, pg0, hindsight, python-server) and assert each
      carries a name, dependency list, stop strategy (group-signal vs pg0-cli),
      and restart policy (on-failure-capped vs never).
- [x] 1.2 Create `tauri/src/supervisor.rs` with the `ProcessSpec` type and the
      supervisor state (owned child handles + per-child status
      starting/ready/down/giving-up); make 1.1 pass. Register the module in
      `lib.rs`.
- [x] 1.3 Write a failing test for dependency-ordered iteration: given the four
      specs, assert startup order places pg0 before hindsight and
      python-server, and llama before hindsight; assert shutdown order is the
      exact reverse.
- [x] 1.4 Implement the dependency-ordering function; make 1.3 pass.

## 2. Readiness probes and already-running detection

- [x] 2.1 Write a failing test for the probe abstraction: an SQL probe and an
      HTTP probe each return up/down; fold today's `can_connect`/
      `wait_until_ready` (`lib.rs:13-30`) in as the pg0 SQL probe behind the
      same interface.
- [x] 2.2 Implement the SQL and HTTP readiness probes; make 2.1 pass.
- [x] 2.3 Write a failing test: given a spec whose probe already answers,
      `ensure_started` reuses (does not spawn); given one whose probe does not
      answer, it spawns. Use a fake/injected probe so no real process is needed.
- [x] 2.4 Implement probe-before-spawn reuse for every child; make 2.3 pass.

## 3. Spawning with orphan prevention

- [x] 3.1 Write a failing test asserting every in-tree spec's spawn builder
      sets `set_process_group(true)` and that the supervisor retains (does not
      drop) the returned `CommandChild` handle.
- [x] 3.2 Implement spawning via the shell plugin with `set_process_group(true)`
      and handle retention; move the inline env/arg wiring (`build_reranker_env`
      `lib.rs:46`, hindsight env `:367-393`, granian args `:450-461`) into each
      spec's start builder; make 3.1 pass.
- [x] 3.3 Keep `build_reranker_env` and its existing unit behaviour intact when
      relocating it (do not alter the provider-specific env mapping); add/retain
      a test asserting the empty-provider and `tei` cases are unchanged.

## 4. Graceful-then-forced shutdown

- [x] 4.1 Write a failing test for the shutdown decision per child: an in-tree
      child that exits within the timeout is NOT force-killed; one that does not
      is force-killed; pg0 always takes the `pg0 stop` path and never a group
      kill. Drive it with a fake child whose "exit latency" is injectable.
- [x] 4.2 Implement the per-child graceful-then-timeout-then-forced stop
      (SIGTERM-to-group → bounded wait → plugin `kill()`), and the pg0-CLI stop
      strategy reusing the existing `pg0 stop --name --timeout` call
      (`lib.rs:508-534`); make 4.1 pass.
- [x] 4.3 Write a failing test that reverse-order shutdown stops children in the
      reverse of startup order.
- [x] 4.4 Wire reverse-order shutdown into the supervisor; make 4.3 pass.

## 5. Signal handling and idempotent shutdown

- [x] 5.1 Write a failing test for an idempotent shutdown once-guard:
      concurrent shutdown triggers invoke the underlying routine exactly once.
- [x] 5.2 Implement the once-guard around the shutdown routine; make 5.1 pass.
- [x] 5.3 Install a `tokio::signal` handler (SIGINT + SIGTERM on Unix, Ctrl-C
      on Windows) that routes through the once-guarded shutdown routine; wire
      the `RunEvent::ExitRequested` handler to the same routine; remove the
      stale `lib.rs:506` "does not catch CTRL+C" comment only once this is true.

## 6. Healthchecks and restart-on-failure

- [x] 6.1 Write a failing test for the backoff schedule: consecutive failures
      produce an exponentially growing delay capped at the configured ceiling,
      and attempts stop after the configured maximum.
- [x] 6.2 Implement the capped-exponential-backoff schedule; make 6.1 pass.
- [x] 6.3 Write a failing test for restart classification: an unexpected exit or
      a healthcheck failure triggers a restart; an exit during a requested
      shutdown, or a clean expected exit, does NOT.
- [x] 6.4 Implement the restart classifier and the per-child healthcheck loop
      (periodic probe → mark up/down → restart via 6.2 on failure → loud
      persistent error on give-up); make 6.3 pass.

## 7. Integrate into the Tauri shell and retire the inline blocks

- [x] 7.1 Replace the four inline spawn+log-forward blocks in `lib.rs`
      (`:156`, `:247`, `:357`, `:446`) with supervisor spec registrations and a
      single dependency-ordered startup call; keep the per-child stdout/stderr
      forwarding behaviour.
- [x] 7.2 Preserve the existing dev-mode / `[hindsight].enabled` / `external`
      gates (`lib.rs:219`, `:320`, `:411`, `:436`) as spec-inclusion conditions,
      and preserve every hand-written comment and TODO in the replaced blocks
      that is not fully resolved by this change (edit via scoped `patch`, not a
      whole-file rewrite; diff comment lines vs HEAD before accepting).
- [x] 7.3 `cargo build` the `tauri` crate clean; `cargo clippy` with no new
      warnings on the changed files.

## 8. Verification (one check per spec requirement)

- [x] 8.1 Dependency-ordered startup + gates: with pg0/llama stubbed to delay
      readiness, confirm hindsight is not spawned until both report ready, and
      that an unready dependency aborts startup with a naming error.
- [x] 8.2 Already-running detection: start the shell twice (or pre-start a child
      on its port) and confirm the second run logs "already up" and spawns no
      duplicate, for each managed child — not just pg0.
- [x] 8.3 Orphan prevention: launch in dev, record the `uv`/granian grandchild
      PIDs, trigger shutdown, and confirm (`ps`/`pgrep`) no grandchild survives.
- [x] 8.4 Graceful-then-forced shutdown: confirm a cooperative child exits via
      the graceful signal (not force), a hung child is force-killed after the
      timeout, and pg0 is always stopped via `pg0 stop` (data dir clean, no
      recovery banner on next start).
- [x] 8.5 All exit paths once: confirm normal quit AND dev `Ctrl-C` both leave
      zero orphans, and that a signal racing with exit runs shutdown once
      (assert via a log/counter from the once-guard).
- [x] 8.6 Periodic healthchecks: kill a child out-of-band and confirm the next
      healthcheck marks it down.
- [x] 8.7 Restart-on-failure with cap: kill a child repeatedly and confirm it
      restarts with growing backoff, then after the cap stops retrying and emits
      the loud persistent error; confirm a shell-requested stop does NOT restart.
- [x] 8.8 `openspec validate supervise-child-processes --strict` passes.
