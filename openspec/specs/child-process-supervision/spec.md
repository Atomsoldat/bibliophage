# child-process-supervision Specification

## Purpose

Defines the lifecycle contract the Tauri shell guarantees for the external
processes it launches (the inference server, the database, the retrieval
sidecar, and the dev python-server): how they start in order behind readiness
gates, how already-running instances are reused instead of duplicated, how
orphans are prevented and cleaned up on every exit path, how each is shut down
gracefully then forcibly, and how a failed child is health-checked and
restarted.

## Requirements

### Requirement: Dependency-ordered startup with readiness gates

The shell SHALL start its managed child processes in an order that respects
their declared dependencies, and SHALL NOT consider a dependent child startable
until every child it depends on has passed a readiness check. The database
SHALL be ready before the retrieval sidecar and the python-server are started,
and the inference server SHALL be ready before the retrieval sidecar is
started.

#### Scenario: A dependent child waits for its dependency to be ready

- **WHEN** the shell starts and the retrieval sidecar depends on both the
  database and the inference server
- **THEN** the sidecar is not spawned until the database answers a connection
  check AND the inference server answers a readiness check

#### Scenario: Startup aborts loudly if a dependency never becomes ready

- **WHEN** a child's dependency does not pass its readiness check within the
  configured timeout
- **THEN** startup stops with a clear error naming the unready dependency,
  rather than spawning the dependent child against a backend that is not up

### Requirement: Already-running detection reuses instead of double-spawning

For every managed child, the shell SHALL run that child's readiness probe
before spawning it, and SHALL reuse an already-answering instance instead of
spawning a duplicate. This SHALL apply to the inference server, the database,
the retrieval sidecar, and the python-server — not only the database.

#### Scenario: A second shell instance reuses a running child

- **WHEN** a managed child is already answering its readiness probe on its
  configured port (for example, a first shell instance started it)
- **THEN** the shell logs that the child is already up and does not spawn a
  second instance on the same port

#### Scenario: A missing child is spawned

- **WHEN** a managed child's readiness probe does not answer at startup
- **THEN** the shell spawns that child and waits for its readiness probe to
  pass before proceeding

### Requirement: Orphan prevention for in-tree children

Every child the shell keeps in its own process tree SHALL be spawned such that
terminating it also terminates any descendant processes it spawned, and the
shell SHALL retain a handle to each such child for the duration of its life so
the child is never silently left running by a dropped handle.

#### Scenario: Killing a wrapper child also kills its grandchildren

- **WHEN** a child launched via a wrapper process (which spawns the real
  workload as its own child) is terminated by the shell
- **THEN** the wrapper AND the workload it spawned are both terminated, leaving
  no orphaned grandchild

#### Scenario: A reload-worker tree is fully terminated

- **WHEN** the dev python-server (which spawns reloader worker subprocesses) is
  terminated by the shell
- **THEN** the server and all of its worker subprocesses are terminated
  together

### Requirement: Graceful-then-forced shutdown in reverse order

On shutdown the shell SHALL stop its managed children in the reverse of their
startup dependency order. Each in-tree child SHALL first be asked to stop
gracefully and given a bounded time to exit; only if it has not exited within
that time SHALL it be forcibly killed. The database SHALL be stopped only via
its own graceful stop command and SHALL NOT be forcibly killed.

#### Scenario: A child is asked to stop before being forced

- **WHEN** the shell shuts down an in-tree child that exits on request
- **THEN** the child receives a graceful stop signal, exits within the timeout,
  and is NOT force-killed

#### Scenario: A hung child is force-killed after the timeout

- **WHEN** an in-tree child does not exit within the graceful-shutdown timeout
- **THEN** the shell force-kills the child's process group as a bounded
  fallback

#### Scenario: The database is always stopped gracefully

- **WHEN** the shell shuts down and a shell-started database instance is running
- **THEN** the database is stopped via its graceful stop command (never a
  forced kill), so its data directory is left in a clean state

### Requirement: All exit paths run the shutdown routine exactly once

The shell SHALL run its orderly-shutdown routine on normal application exit AND
on receiving an interrupt or termination signal (including a development
`Ctrl-C`). The shutdown routine SHALL be idempotent so that concurrent exit
triggers run it exactly once.

#### Scenario: Ctrl-C tears everything down

- **WHEN** the developer presses `Ctrl-C` in the terminal running the shell
- **THEN** the orderly-shutdown routine runs and all managed children are
  stopped, leaving no orphaned processes

#### Scenario: A signal racing with normal exit does not double-stop

- **WHEN** a termination signal arrives at the same time as a normal exit
  request
- **THEN** the shutdown routine executes a single time and each child is
  stopped once

### Requirement: Periodic healthchecks on managed children

While the shell is running, it SHALL periodically probe each managed child's
readiness on a configured interval. On a probe that does not answer, the shell
SHALL treat the child as down and act to remedy it (restart; see
restart-on-failure). It need not retain or expose any up/down status beyond
acting on a failed probe.

#### Scenario: A child that stops responding is noticed and remedied

- **WHEN** a running child stops answering its readiness probe
- **THEN** the shell notices this on the next healthcheck and acts to restart
  the child, without needing to store a separate up/down state

### Requirement: Restart-on-failure with capped exponential backoff

When a managed child exits unexpectedly (without the shell having requested its
shutdown) or fails its healthcheck, the shell SHALL restart it using capped
exponential backoff between attempts. After a configured maximum number of
consecutive failed attempts the shell SHALL stop retrying and surface a loud,
persistent error. A child that exits during a requested shutdown, or that exits
cleanly when a clean exit is expected, SHALL NOT be restarted.

#### Scenario: A crashed child is restarted with backoff

- **WHEN** a managed child exits unexpectedly mid-session
- **THEN** the shell restarts it, waiting a backoff interval that grows with
  each consecutive failure up to a cap

#### Scenario: A persistently failing child stops being restarted

- **WHEN** a child fails to come back up after the configured maximum number of
  consecutive restart attempts
- **THEN** the shell stops restarting it and surfaces a clear, persistent error
  identifying the failed child, rather than looping forever

#### Scenario: A child stopped on purpose is not restarted

- **WHEN** the shell itself requests a child's shutdown (during app exit or an
  intentional stop)
- **THEN** that child's exit does not trigger a restart
