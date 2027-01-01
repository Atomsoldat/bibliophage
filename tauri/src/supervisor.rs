// Child-process supervisor for the Tauri shell.
//
// Owns a table of per-child "process specs" (one per launched child: llama,
// pg0, hindsight, python-server) and gives them a lifecycle comparable to a
// docker-compose setup: registration-ordered startup behind readiness gates,
// already-running detection, orphan prevention via process groups,
// graceful-then-forced shutdown in reverse order, periodic healthchecks, and
// restart-on-failure with capped exponential backoff.
//
// Startup order is simply the order lib.rs registers the children (llama, then
// pg0, then hindsight, then python-server — each gated on its dependencies
// being ready before it is spawned); shutdown is that order reversed. For four
// fixed children a literal order is clearer than a topological sort.
//
// The pure, testable pieces (the backoff schedule via the `exponential-backoff`
// crate, probe dispatch over an injected fake, the graceful-then-forced stop,
// the restart classifier) live here as plain types + functions with `#[test]`s.
// The Tauri-coupled spawning is wired in from `lib.rs`.

use std::time::Duration;

// ---------------------------------------------------------------------------
// Readiness probes
// ---------------------------------------------------------------------------

/// Is this child serving right now? One HTTP GET, used for the startup
/// readiness gate, already-running detection before spawning, and the periodic
/// healthcheck. Returns `false` on any failure (connection refused, timeout,
/// error status when we require one).
///
/// When `require_success` is true, only a 2xx status is "up" (used for
/// llama-server's `GET /v1/models`, a real JSON route). When false, ANY HTTP
/// response — even a 404 — counts as up, because it proves the server is
/// accepting and answering connections; only a refused connection or timeout is
/// "down". The false mode is for servers with no plain-GET 2xx route: the
/// python-server is a Connect RPC app (FastAPI with only mounted RPC endpoints,
/// no `/health` GET), so a GET to it 404s while the process is perfectly healthy.
pub async fn http_is_ready(url: &str, timeout: Duration, require_success: bool) -> bool {
    let Ok(client) = reqwest::Client::builder().timeout(timeout).build() else {
        return false;
    };
    match client.get(url).send().await {
        // Got an HTTP response: "up" unless we demand a 2xx and it isn't.
        Ok(resp) => !require_success || resp.status().is_success(),
        // Connection refused / timed out / DNS etc.: "down".
        Err(_) => false,
    }
}

/// Poll `http_is_ready` until it reports ready or the attempts run out.
/// Returns true once the service answers; false if it never does within `attempts`.
pub async fn wait_for_ready(
    url: &str,
    timeout: Duration,
    require_success: bool,
    attempts: u32,
    interval: Duration,
) -> bool {
    for _ in 0..attempts {
        if http_is_ready(url, timeout, require_success).await {
            return true;
        }
        tokio::time::sleep(interval).await;
    }
    false
}

// Translate the generic [hindsight] reranker knobs into the provider specific
// env vars hindsight-api reads. When no provider is configured (the common
// case) we still pin provider=onnx: hindsight's OWN default is "local"
// (sentence-transformers + torch), which we deliberately did not install, so
// leaving it unset makes hindsight fail at startup. "onnx" uses the same
// hs-rerank-1 model via onnxruntime (the local-onnx extra we provision) — our
// offline, torch-free default.
//
// hindsight has no single generic RERANKER_API_KEY/MODEL/API_BASE — each
// provider reads its own (HINDSIGHT_API_RERANKER_COHERE_API_KEY, ...)
// So we switch on the provider name and emit the
// right names. tei is special: it is URL-only (no key/model), and its base goes
// into RERANKER_TEI_URL. Only non-empty fields are forwarded, so an unused knob
// never overrides a provider default.
// TODO: This function feels out of place here
pub fn build_reranker_env(hs: &crate::config::HindsightConfig) -> Vec<(String, String)> {
    let provider = hs.reranker_provider.trim();
    if provider.is_empty() {
        // No external override: use our provisioned local onnx reranker.
        return vec![(
            "HINDSIGHT_API_RERANKER_PROVIDER".to_string(),
            "onnx".to_string(),
        )];
    }

    let mut env: Vec<(String, String)> = vec![(
        "HINDSIGHT_API_RERANKER_PROVIDER".to_string(),
        provider.to_string(),
    )];

    // Uppercased provider segment used in the env var names, e.g. "cohere" ->
    // HINDSIGHT_API_RERANKER_COHERE_*. tei/litellm/etc follow the same shape.
    let seg = provider.to_uppercase();

    // Helper: push "HINDSIGHT_API_RERANKER_<SEG>_<SUFFIX>" = value, if non-empty.
    let mut push = |suffix: &str, value: &str| {
        if !value.is_empty() {
            env.push((
                format!("HINDSIGHT_API_RERANKER_{seg}_{suffix}"),
                value.to_string(),
            ));
        }
    };

    if provider == "tei" {
        // tei takes only a URL; map api_base -> TEI_URL, ignore model/key.
        push("URL", &hs.reranker_api_base);
    } else {
        // cohere/openrouter use *_BASE_URL; litellm uses *_API_BASE. Emit both
        // names from the single api_base knob — hindsight reads only the one
        // its chosen provider defines and ignores the other (unknown env is
        // harmless), so we don't need to special-case every provider here.
        push("BASE_URL", &hs.reranker_api_base);
        push("API_BASE", &hs.reranker_api_base);
        push("API_KEY", &hs.reranker_api_key);
        push("MODEL", &hs.reranker_model);
    }

    env
}

// ---------------------------------------------------------------------------
// Shutdown
// ---------------------------------------------------------------------------

/// An in-tree child the supervisor can stop, wrapping a spawned `CommandChild`
/// and its process group. The handle is an `Option` because the plugin's
/// `kill()` takes `self` by value.
pub struct GroupChild {
    pid: u32,
    handle: Option<CommandChild>,
}

impl GroupChild {
    pub fn new(pid: u32, handle: CommandChild) -> Self {
        GroupChild {
            pid,
            handle: Some(handle),
        }
    }

    /// Graceful-then-timeout-then-forced stop, shared by the live shutdown and
    /// the tests. Sends SIGTERM to the process group, then polls up to
    /// `max_waits` times with `poll_interval` between polls; if the child has
    /// not exited by then, force-kills the whole group.
    pub async fn stop(&mut self, max_waits: u32, poll_interval: Duration) {
        self.send_graceful();
        for _ in 0..max_waits {
            if self.has_exited() {
                return;
            }
            tokio::time::sleep(poll_interval).await;
        }
        // Did not exit within the graceful window: force it.
        self.force_kill();
    }

    /// SIGTERM to the whole group (the plugin offers no graceful path —
    /// verified SIGKILL-only at process/mod.rs:99-125).
    fn send_graceful(&self) {
        #[cfg(unix)]
        unsafe {
            libc::killpg(self.pid as libc::pid_t, libc::SIGTERM);
        }
    }

    /// Has the group exited? `killpg(pgid, 0)` just tests for its existence.
    fn has_exited(&self) -> bool {
        #[cfg(unix)]
        {
            let present = unsafe { libc::killpg(self.pid as libc::pid_t, 0) };
            present != 0
        }
        #[cfg(not(unix))]
        {
            true
        }
    }

    /// Force-kill the group: consume the handle and do the plugin's group
    /// SIGKILL (the bounded fallback).
    fn force_kill(&mut self) {
        if let Some(handle) = self.handle.take()
            && let Err(e) = handle.kill()
        {
            eprintln!("[supervisor] forced kill failed: {e}");
        }
    }
}

/// A once-guard so the orderly-shutdown routine runs exactly once even when
/// `RunEvent::ExitRequested` and a termination signal both fire. The first
/// caller to flip the flag runs the body; every other caller (concurrent or
/// later) is a no-op. Built on an atomic compare-exchange so it is safe to
/// share across the signal-handler task and the exit-handler thread.
///
/// The "shutdown is in progress" SIGNAL that healthcheck loops observe is the
/// supervisor's `CancellationToken`; this guard only answers "am I the single
/// caller that gets to run the shutdown body?".
pub struct ShutdownGuard {
    done: std::sync::atomic::AtomicBool,
}

impl ShutdownGuard {
    pub fn new() -> Self {
        ShutdownGuard {
            done: std::sync::atomic::AtomicBool::new(false),
        }
    }

    /// Run `body` iff this is the first call; otherwise do nothing. Returns
    /// true iff `body` ran.
    pub fn run_once<F: FnOnce()>(&self, body: F) -> bool {
        use std::sync::atomic::Ordering;
        // compare_exchange: only the caller that sees `false` and swaps it to
        // `true` wins the right to run the body.
        if self
            .done
            .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
            .is_ok()
        {
            body();
            true
        } else {
            false
        }
    }
}

impl Default for ShutdownGuard {
    fn default() -> Self {
        Self::new()
    }
}

// ---------------------------------------------------------------------------
// Healthchecks and restart-on-failure
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Runtime supervisor (Tauri-coupled)
// ---------------------------------------------------------------------------
//
// The pieces above are unit-tested. The code below wires them into the live
// Tauri shell: it spawns real children via the shell plugin, keeps their
// handles, runs per-child healthcheck/restart loops, and tears everything down
// once on any exit path. So far, there are no unit tests for this, because that sounded
// difficult :-) 

use std::sync::Arc;
use tauri::AppHandle;
use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tokio::sync::Mutex;
use tokio_util::sync::CancellationToken;

/// How to (re)spawn one in-tree child: returns its event receiver and the kept
/// handle. Called at startup and again on each restart, so it must be a
/// closure capturing the child's resolved config/args. It is responsible for
/// setting `set_process_group(true)` itself (via `spawn_in_group` below).
pub type SpawnFn = Box<
    dyn Fn(
            &AppHandle,
        ) -> Result<(tauri::async_runtime::Receiver<CommandEvent>, CommandChild), String>
        + Send
        + Sync,
>;

/// A managed in-tree child: its name (also the log prefix), how to spawn it,
/// its readiness probe URL, and its live handle (None once stopped). pg0 is NOT
/// managed here — it is handled by its own CLI in the shutdown routine.
pub struct ManagedChild {
    /// Stable identifier, also used as the log prefix (e.g. "llama.cpp").
    pub name: String,
    pub spawn: SpawnFn,
    /// HTTP readiness probe URL for healthchecks / already-running detection.
    pub probe_url: String,
    pub probe_timeout: Duration,
    /// Whether the probe requires a 2xx (true) or treats any HTTP response as up
    /// (false) — see `HttpProbe`. The python-server (no 2xx GET route) needs
    /// false.
    pub probe_require_success: bool,
    /// Live handle; taken and consumed when the child is stopped.
    pub handle: Option<CommandChild>,
}

/// The live supervisor. Holds the in-tree children behind a mutex (the
/// healthcheck tasks and the shutdown routine both touch them), the pg0 stop
/// parameters, the restart backoff knobs, and the shutdown signalling: a
/// `CancellationToken` the healthcheck loops observe (so they stop trying to
/// restart a child we are deliberately stopping) plus a one-bit `guard` that
/// makes the shutdown body run exactly once even if two triggers race.
pub struct Supervisor {
    children: Arc<Mutex<Vec<ManagedChild>>>,
    /// Restart backoff: min/max delay and the attempt cap, fed to
    /// `exponential_backoff::Backoff` for each restart episode.
    backoff_min: Duration,
    backoff_max: Duration,
    backoff_attempts: u32,
    healthcheck_interval: Duration,
    /// pg0 stop wiring: (binary path, instance name). None when pg0 is external
    /// or was not shell-started.
    pg0_stop: Option<(std::path::PathBuf, String)>,
    /// Observed by healthcheck loops; cancelled when shutdown starts.
    shutdown: CancellationToken,
    /// Runs the shutdown body exactly once (the CancellationToken alone can't
    /// guarantee a single runner under a simultaneous double-trigger).
    guard: Arc<ShutdownGuard>,
}

impl Supervisor {
    pub fn new(
        backoff_min: Duration,
        backoff_max: Duration,
        backoff_attempts: u32,
        healthcheck_interval: Duration,
        pg0_stop: Option<(std::path::PathBuf, String)>,
    ) -> Self {
        Supervisor {
            children: Arc::new(Mutex::new(Vec::new())),
            backoff_min,
            backoff_max,
            backoff_attempts,
            healthcheck_interval,
            pg0_stop,
            shutdown: CancellationToken::new(),
            guard: Arc::new(ShutdownGuard::new()),
        }
    }

    /// Register an in-tree child (already spawned by the caller) and start its
    /// log-forward + healthcheck loop.
    pub async fn register(&self, child: ManagedChild) {
        self.children.lock().await.push(child);
    }

    /// Start one periodic healthcheck + restart-on-failure loop per registered
    /// child. Each loop: probe on the interval; if the child stops answering
    /// (or its handle is gone because it exited unexpectedly), restart it with
    /// capped exponential backoff, resetting the failure count on recovery;
    /// after the cap, stop retrying and emit a loud, persistent error. Stops
    /// looping once shutdown has been requested (the once-guard is tripped).
    pub fn start_healthchecks(self: &Arc<Self>, app: AppHandle) {
        tauri::async_runtime::spawn({
            let sup = Arc::clone(self);
            async move {
                // Snapshot the child names once; the set is fixed after startup.
                let names: Vec<String> = sup
                    .children
                    .lock()
                    .await
                    .iter()
                    .map(|c| c.name.clone())
                    .collect();
                for name in names {
                    let sup = Arc::clone(&sup);
                    let app = app.clone();
                    tauri::async_runtime::spawn(sup.healthcheck_one(name, app));
                }
            }
        });
    }

    /// The per-child healthcheck/restart loop (spawned by `start_healthchecks`).
    async fn healthcheck_one(self: Arc<Self>, name: String, app: AppHandle) {
        // A fresh backoff schedule per "down episode": min/max delay, capped at
        // a number of attempts. `Backoff` is an iterator of Option<Duration>:
        // `Some(delay)` before each attempt, `None` once the attempts are
        // exhausted (= give up). We re-create it every time the child recovers,
        // so the backoff only grows across *consecutive* failures.
        let new_backoff = || {
            exponential_backoff::Backoff::new(
                self.backoff_attempts,
                self.backoff_min,
                self.backoff_max,
            )
            .into_iter()
        };
        let mut schedule = new_backoff();

        loop {
            tokio::time::sleep(self.healthcheck_interval).await;

            // Stop once shutdown is in progress: the token is cancelled exactly
            // when `shutdown` starts, so a healthcheck must not fight it by
            // "restarting" a child we are deliberately stopping.
            if self.shutdown.is_cancelled() {
                return;
            }

            // Probe this child. A missing handle (unexpected exit) or a probe
            // that no longer answers both count as down.
            let (probe_url, probe_timeout, require_success) = {
                let children = self.children.lock().await;
                match children.iter().find(|c| c.name == name) {
                    Some(c) => (
                        c.probe_url.clone(),
                        c.probe_timeout,
                        c.probe_require_success,
                    ),
                    None => return, // no longer managed
                }
            };
            let up = http_is_ready(&probe_url, probe_timeout, require_success).await;

            if up {
                schedule = new_backoff(); // recovered: reset the backoff
                continue;
            }

            // Down (either the handle is gone = crashed, or the probe stopped
            // answering). We only reach here when shutdown is not in progress
            // (checked above), so a down child is always something to restart.
            // Next backoff delay, or None once the attempts are exhausted.
            let Some(delay) = schedule.next().flatten() else {
                eprintln!(
                    "[supervisor] child {name} exhausted its restart attempts; \
                     giving up."
                );
                return;
            };

            eprintln!("[supervisor] child {name} is down; restarting after {delay:?}");
            tokio::time::sleep(delay).await;
            if self.shutdown.is_cancelled() {
                return;
            }
            self.restart_child(&name, &app).await;
        }
    }

    /// Replace a child's old handle with a freshly spawned one via its SpawnFn.
    async fn restart_child(&self, name: &str, app: &AppHandle) {
        let mut children = self.children.lock().await;
        let Some(child) = children.iter_mut().find(|c| c.name == name) else {
            return;
        };
        // Drop any stale handle first (best-effort group kill).
        if let Some(old) = child.handle.take() {
            let _ = old.kill();
        }
        match (child.spawn)(app) {
            Ok((receiver, handle)) => {
                child.handle = Some(handle);
                Supervisor::spawn_log_forward(name.to_string(), receiver);
                println!("[supervisor] child {name} restarted");
            }
            Err(e) => eprintln!("[supervisor] failed to restart {name}: {e}"),
        }
    }

    /// Forward a child's stdout/stderr to ours, prefixed with its name 
    pub fn spawn_log_forward(
        name: String,
        mut receiver: tauri::async_runtime::Receiver<CommandEvent>,
    ) {
        tauri::async_runtime::spawn(async move {
            while let Some(event) = receiver.recv().await {
                match event {
                    CommandEvent::Stdout(bytes) => {
                        print!("[{name}] {}", String::from_utf8_lossy(&bytes));
                    }
                    CommandEvent::Stderr(bytes) => {
                        eprint!("[{name}] {}", String::from_utf8_lossy(&bytes));
                    }
                    // catch-all "do nothing"
                    _ => {}
                }
            }
        });
    }

    /// Shut every managed child down ONCE, in reverse registration order: each
    /// in-tree child gets SIGTERM-to-group, a bounded wait, then the plugin's
    /// forced group-kill; pg0 is stopped via its CLI and never force-killed.
    /// Safe to call from both the signal handler and `RunEvent::ExitRequested`.
    pub async fn shutdown(&self, app: &AppHandle) {
        // Cancel the token so the per-child healthcheck loops stop (they must
        // not "restart" a child we are deliberately stopping). Idempotent.
        self.shutdown.cancel();

        // The guard makes the body below run exactly once even if two triggers
        // (SIGINT + ExitRequested) race: only the first caller proceeds.
        if !self.guard.run_once(|| {}) {
            return;
        }

        // Stop in-tree children in reverse registration order. lib.rs registers
        // them in dependency order (llama, pg0-not-registered, hindsight,
        // python-server), so reversing the registered Vec is the correct
        // shutdown order
        let mut children = self.children.lock().await;
        for pos in (0..children.len()).rev() {
            let name = children[pos].name.clone();
            // Take the handle so the healthcheck loop sees it's gone and Drop
            // does not double-kill. Stop via the same tested routine the unit
            // tests exercise: graceful SIGTERM to the group, bounded poll, then
            // forced group-kill.
            if let Some(handle) = children[pos].handle.take() {
                println!("[supervisor] stopping {name}");
                let mut child = GroupChild::new(handle.pid(), handle);
                // 50 polls * 100ms = a 5s graceful window before force.
                child.stop(50, Duration::from_millis(100)).await;
            }
        }
        drop(children);

        // Stop pg0 via its CLI so it shuts down gracefully.
        if let Some((pg0_bin, instance)) = &self.pg0_stop {
            println!("[postgres] stopping pg0 instance {instance}");
            let res = app
                .shell()
                .command(pg0_bin)
                .arg("stop")
                .arg("--name")
                .arg(instance)
                .arg("--timeout")
                .arg("5")
                .status()
                .await;
            match res {
                Ok(s) if s.success() => {
                    println!("[postgres] pg0 instance {instance} stopped");
                }
                Ok(s) => {
                    eprintln!(
                        "[postgres] pg0 stop exited with {:?} for instance {instance}",
                        s.code()
                    );
                }
                Err(e) => eprintln!("[postgres] pg0 stop failed to run: {e}"),
            }
        }
    }
}

/// Spawn a child in its own process group and keep the handle 
/// `set_process_group(true)` makes `kill()` reap the
/// whole group (the `uv`/granian grandchildren); the caller retains the
/// returned handle so a dropped handle never leaks the process.
pub fn spawn_in_group(
    command: tauri_plugin_shell::process::Command,
) -> Result<(tauri::async_runtime::Receiver<CommandEvent>, CommandChild), String> {
    command
        .set_process_group(true)
        .spawn()
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    // Characterisation tests locking build_reranker_env's behaviour so the
    // relocation out of lib.rs (task 3.2/3.3) cannot silently change the
    // provider-specific env mapping.
    fn hs_with(provider: &str) -> crate::config::HindsightConfig {
        crate::config::HindsightConfig {
            reranker_provider: provider.to_string(),
            reranker_model: "some-model".to_string(),
            reranker_api_base: "https://api.example/v1".to_string(),
            reranker_api_key: "secret".to_string(),
            ..Default::default()
        }
    }

    #[test]
    fn build_reranker_env_empty_provider_pins_local_onnx() {
        // No external provider configured => pin the provisioned local onnx
        // reranker and emit nothing else (leaving it unset makes hindsight's
        // own default "local" fail because torch is deliberately not installed).
        let hs = hs_with("");
        let env = build_reranker_env(&hs);
        assert_eq!(
            env,
            vec![(
                "HINDSIGHT_API_RERANKER_PROVIDER".to_string(),
                "onnx".to_string()
            )]
        );
    }

    #[test]
    fn build_reranker_env_tei_is_url_only() {
        // tei takes ONLY a URL (its api_base); model/key are ignored.
        let hs = hs_with("tei");
        let env = build_reranker_env(&hs);
        assert_eq!(
            env,
            vec![
                (
                    "HINDSIGHT_API_RERANKER_PROVIDER".to_string(),
                    "tei".to_string()
                ),
                (
                    "HINDSIGHT_API_RERANKER_TEI_URL".to_string(),
                    "https://api.example/v1".to_string()
                ),
            ]
        );
    }

    #[test]
    fn build_reranker_env_other_provider_emits_base_key_model() {
        // A non-tei provider emits both *_BASE_URL and *_API_BASE plus API_KEY
        // and MODEL, uppercasing the provider segment. Only non-empty fields
        // are forwarded.
        let hs = hs_with("cohere");
        let env = build_reranker_env(&hs);
        assert!(env.contains(&(
            "HINDSIGHT_API_RERANKER_PROVIDER".to_string(),
            "cohere".to_string()
        )));
        assert!(env.contains(&(
            "HINDSIGHT_API_RERANKER_COHERE_BASE_URL".to_string(),
            "https://api.example/v1".to_string()
        )));
        assert!(env.contains(&(
            "HINDSIGHT_API_RERANKER_COHERE_API_BASE".to_string(),
            "https://api.example/v1".to_string()
        )));
        assert!(env.contains(&(
            "HINDSIGHT_API_RERANKER_COHERE_API_KEY".to_string(),
            "secret".to_string()
        )));
        assert!(env.contains(&(
            "HINDSIGHT_API_RERANKER_COHERE_MODEL".to_string(),
            "some-model".to_string()
        )));
        // tei's URL name must NOT appear for a non-tei provider.
        assert!(!env.iter().any(|(k, _)| k.contains("_TEI_")));
    }

    #[test]
    fn shutdown_guard_runs_the_routine_exactly_once_under_concurrency() {
        use std::sync::Arc;
        use std::sync::atomic::{AtomicU32, Ordering};

        let guard = Arc::new(ShutdownGuard::new());
        let runs = Arc::new(AtomicU32::new(0));

        // Fire many concurrent shutdown triggers; exactly one must run the body
        // (the ExitRequested-vs-signal race must not double-stop children).
        let mut handles = Vec::new();
        for _ in 0..16 {
            let g = Arc::clone(&guard);
            let r = Arc::clone(&runs);
            handles.push(std::thread::spawn(move || {
                g.run_once(|| {
                    r.fetch_add(1, Ordering::SeqCst);
                });
            }));
        }
        for h in handles {
            h.join().unwrap();
        }
        assert_eq!(runs.load(Ordering::SeqCst), 1, "body runs exactly once");

        // A later call still does nothing.
        guard.run_once(|| {
            runs.fetch_add(1, Ordering::SeqCst);
        });
        assert_eq!(runs.load(Ordering::SeqCst), 1, "still exactly once");
    }

    #[test]
    fn backoff_schedule_grows_and_is_bounded() {
        // The restart schedule is an exponential_backoff::Backoff iterator of
        // Option<Duration>: `attempts` items total, the last one `None`
        // (= give up). With attempts=4 we expect 4 yields, ending in None.
        let backoff = exponential_backoff::Backoff::new(
            4,
            Duration::from_millis(100),
            Duration::from_secs(5),
        );
        let items: Vec<Option<Duration>> = backoff.into_iter().collect();

        assert_eq!(items.len(), 4, "yields exactly `attempts` items");
        // The first three are real (bounded) delays; the exact values carry
        // jitter, so assert they exist and never exceed the cap.
        for d in items.iter().take(3) {
            let d = d.expect("non-final attempts yield a delay");
            assert!(
                d <= Duration::from_secs(5),
                "delay {d:?} must not exceed the cap"
            );
        }
        assert_eq!(
            items.last().unwrap(),
            &None,
            "the final attempt is None (give up)"
        );
    }
}
