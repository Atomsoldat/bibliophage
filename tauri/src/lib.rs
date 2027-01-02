use std::sync::Arc;
use std::time::Duration;

use tauri::RunEvent;
use tauri_plugin_shell::ShellExt;
// TODO: NoTls sounds like "NoGood"
use tokio_postgres::NoTls;

mod config;
mod download;
mod katamari;
mod supervisor;

use supervisor::{ManagedChild, Supervisor, http_is_ready, spawn_in_group, wait_for_ready};

async fn can_connect(conn_str: &str) -> bool {
    let Ok((client, connection)) = tokio_postgres::connect(conn_str, NoTls).await else {
        return false;
    };
    tauri::async_runtime::spawn(connection);
    client.simple_query("SELECT 1").await.is_ok()
}

//Returns true once Postgres answers.
async fn wait_until_ready(conn_str: &str, attempts: u32, interval: Duration) -> bool {
    for _ in 0..attempts {
        if can_connect(conn_str).await {
            return true;
        }
        tokio::time::sleep(interval).await;
    }
    false
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let cfg = config::load().expect("failed to load bibliophage.toml");

    // Dev mode gates development conveniences in child apps (e.g. passing
    // granian's --reload to the python-server sidecar). Resolved from
    // --dev / env / [dev].mode in config::load()
    if cfg.dev.mode {
        println!("[config] dev mode ENABLED (child apps get dev conveniences)");
    }

    // pg0 instance name the exit handler passes to `pg0 stop`. Cloned out of
    // cfg here because the RunEvent closure can't borrow cfg.
    let pg0_instance = cfg.database.name.clone();

    // Resolved artifact locations (config.rs is authoritative for the base
    // dir). Both the setup closure (launching children) and the exit closure
    // (`pg0 stop`) need the pg0 path, so resolve once here and clone the
    // owned PathBufs into each closure.
    let katamari_paths = katamari::Paths::from_base(
        &cfg.katamari
            .resolved_artifact_dir()
            .expect("failed to resolve external artifact directory"),
    );
    let pg0_bin = katamari_paths.pg0_bin();
    let llama_server_bin = katamari_paths.llama_server_bin();

    // The supervisor owns the in-tree children (llama/hindsight/python-server):
    // their kept process-group handles, the reverse-order graceful-then-forced
    // shutdown, the once-guard that makes shutdown run exactly once on every
    // exit path (including dev Ctrl-C), and the per-child healthcheck/restart
    // loops. pg0 is NOT an in-tree child — it daemonizes out of our tree and is
    // stopped via its own CLI, so we hand the supervisor the pg0 stop wiring
    // instead of a handle. Healthcheck/backoff defaults are chosen so an
    // unconfigured file behaves sensibly (design Open Question: these are
    // tunable knobs, not behaviour contracts).
    let pg0_stop = if cfg.database.external {
        None
    } else {
        Some((pg0_bin.clone(), pg0_instance.clone()))
    };
    let supervisor = Arc::new(Supervisor::new(
        // restart backoff: 1s min, 30s cap, 5 attempts before giving up.
        Duration::from_secs(1),
        Duration::from_secs(30),
        5,
        Duration::from_secs(10),
        pg0_stop,
    ));

    // first, we invoke the default constructor
    // all the chained calls are methods on the Builder struct that modify it
    // and then return self, so we can just chain them
    let supervisor_setup = Arc::clone(&supervisor);
    tauri::Builder::default()
        // https://docs.rs/tauri/latest/tauri/struct.Builder.html#method.setup
        // we throw an inline function into the setup() method.
        // it takes a parameter app, which is an app handle
        // so later, this function will be invoked  by tauri and the app handle will be passed
        // and at that point, we can use the app handle to start child processes (:
        .setup(move |app| {
            // before we start creating child processes, we have to make sure the stuff
            // we want to start is actually there; that's why we block until we have done that.
            // config.rs is authoritative for the artifact dir; katamari installs there.
            tauri::async_runtime::block_on(katamari::ensure_all(
                &cfg.katamari.resolved_artifact_dir()
                    .expect("failed to resolve external artifact directory")
            )).expect("failed to ensure presence of third party software");

            let sup = Arc::clone(&supervisor_setup);
            let app_handle = app.handle().clone();

            // Readiness probe URLs, shared by the startup gates, already-running
            // detection, and the periodic healthchecks (one mechanism, per the
            // design). llama/hindsight/python-server are HTTP; pg0 is SQL.
            //
            // llama-server has a real GET /v1/models JSON route, so its probe
            // demands a 2xx. hindsight and the python-server are probed with
            // require_success=false (any HTTP response, even a 404, means the
            // process is serving): the python-server is a Connect RPC app with
            // no plain-GET health route, and hindsight's root likewise need not
            // be a 2xx. A probe hits the root `/` so it does not depend on a
            // specific route existing.
            let llama_base = format!("http://{}:{}", cfg.inference.host, cfg.inference.port);
            let llama_probe_url = format!("{llama_base}/v1/models");
            let hs_probe_url = format!("http://{}:{}/", cfg.hindsight.host, cfg.hindsight.port);
            // The python-server binds granian's default localhost:8000 (the
            // spawn passes no --port); matches tests' TEST_SERVER_URL.
            let pyserver_probe_url = "http://localhost:8000/".to_string();
            let probe_timeout = Duration::from_secs(2);

            // pg0 SQL connection string, used for its readiness gate and as the
            // dependency gate hindsight/python-server wait on.
            let pg_port = cfg.database.port.to_string();
            let pg_user = cfg.database.user.clone();
            let pg_name = cfg.database.name.clone();
            let pg_password = cfg.database.password.clone();
            let pg_external = cfg.database.external;
            let conn_str = format!(
                "host={} port={} user={} password={} dbname={} connect_timeout=2",
                cfg.database.host, pg_port, pg_user, pg_password, pg_name
            );

            tauri::async_runtime::block_on(async {
            // `block_on` because setup() is synchronous but our startup checks
            // are async, and we *want* startup to wait until each dependency is
            // confirmed usable (database reachable, llama serving) before the
            // rest of tauri comes up.
            // BEGIN llama.cpp BUNDLED APPLICATION
            // this setup is slightly different from a sidecar, but it makes more sense for the dependency
            // juggling required for llama.cpp; sidecars are expected to be individual binaries, that tauri
            // expectes to be able to move around as it wishes (during building, they get moved into the target subdir)
            // in llama.cpp's case, the required libraries do not get moved as well, so we  just move the whole dang
            // pile of machine code by treating it as bundled files
            // rather than try to get the tauri sidecar-mechanism to play nice with it
            //
            // host/port/models-dir are pinned from bibliophage.toml. llama-server's
            // own default port is 9931; we always pass --port explicitly so the
            // Python client's base URL does not drift from what the server binds
            // --models-dir puts llama-server in router mode; the served model can be
            // discovered by the Python client via GET /v1/models at runtime.
            //
            // In-tree child: spawned in its own process group (orphan prevention)
            // and the handle is kept by the supervisor. The spawn is a closure so
            // the healthcheck loop can restart it on failure.
            let llama_bin = llama_server_bin.clone();
            let llama_port = cfg.inference.port.to_string();
            let llama_host = cfg.inference.host.clone();
            let llama_models_dir = cfg.inference.models_dir.clone();

            // Per-model launch args come from a router preset INI in bibliophage.toml
            // ([inference].models_preset), in llama.cpp's own syntax
            // Without a preset, router mode (`--models-dir`) applies the parent's flags
            // to every spawned child, which is dumb
            // The only transformation is substituting the `{models_dir}` placeholder 
            // so that we can toss an absolute path in there and prevent any weirdness
            let models_dir_abs = std::fs::canonicalize(&llama_models_dir)
                .unwrap_or_else(|_| std::path::PathBuf::from(&llama_models_dir));
            let preset_ini = cfg
                .inference
                .models_preset
                .replace("{models_dir}", &models_dir_abs.display().to_string());
            let preset_path = models_dir_abs.join("models-preset.generated.ini");
            std::fs::write(&preset_path, &preset_ini)
                .expect("failed to write llama-server models preset");
            let preset_arg = preset_path.to_string_lossy().to_string();

            let llama_spawn: supervisor::SpawnFn = Box::new(move |app: &tauri::AppHandle| {
                spawn_in_group(
                    app.shell()
                        .command(&llama_bin)
                        .arg("--host")
                        .arg(&llama_host)
                        .arg("--port")
                        .arg(&llama_port)
                        .arg("--models-dir")
                        .arg(&llama_models_dir)
                        .arg("--models-preset")
                        .arg(&preset_arg),
                )
            });

            // Already-running detection: only spawn if the probe does not
            // already answer (reuse, do not double-spawn on its port).
            if http_is_ready(&llama_probe_url, probe_timeout, true).await {
                println!("[llama.cpp] already up at {llama_base}; reusing, not spawning");
            } else {
                let (receiver, handle) = llama_spawn(&app_handle)
                    .expect("Failed to start llama.cpp server");
                Supervisor::spawn_log_forward("llama.cpp".into(), receiver);
                sup.register(ManagedChild {
                    name: "llama.cpp".into(),
                    spawn: llama_spawn,
                    probe_url: llama_probe_url.clone(),
                    probe_timeout,
                    probe_require_success: true,
                    handle: Some(handle),
                }).await;
                // Readiness gate: llama must be up before hindsight (which uses
                // it for embeddings/LLM) is started.
                if !wait_for_ready(&llama_probe_url, probe_timeout, true, 120, Duration::from_millis(1000)).await {
                    panic!("llama.cpp did not become ready within the timeout");
                }
            }
            // END llama.cpp BUNDLED APPLICATION

            // BEGIN pg0 SIDECAR
            // TODO: warn about default credentials in serious setups (the Rust
            //       shell launches pg0 with whatever password the TOML holds and
            //       currently says nothing when it's the insecure default).
            //
            // pg0 auto-allocates a port when the default is busy and
            // defaults to user/db "postgres", so we pin port/user/db explicitly
            // to match what the Python server connects with. The password goes in
            // via the PG0_PASSWORD env var. which we define below (pg0 reads it)
            // rather than a -P flag, so it never appears in the process list.
            //
            // When `database.external = true` we skip all postgres setup/configuration steps
            // and expect to be handed a fully configured (including extensions)
            // database at host:port
            //
            // pg0 is NOT an in-tree managed child: the already-running check,
            // start, and readiness gate live here; its SHUTDOWN is via the
            // pg0-stop CLI wiring handed to the supervisor above (never a group
            // SIGKILL — that would be an unclean postmaster shutdown).
            if pg_external {
                // Externally managed: don't touch it, just note the choice.
                println!(
                    "[postgres] database.external=true; assuming {}:{} is already \
                     provisioned (server, credentials, extensions). Skipping pg0.",
                    cfg.database.host, cfg.database.port
                );
            } else if can_connect(&conn_str).await {
                println!(
                    "[postgres] Postgres is already answering at {}:{}; \
                     skipping start of pg0 and extension setup",
                    cfg.database.host, cfg.database.port
                );
            } else {
                // Nothing there — start our bundled pg0. pgvector ships with it
                // but isn't active until CREATE EXTENSION, which we run below
                // once the server is accepting connections.
                //
                // We don't keep the returned child handle: `pg0 start` forks a
                // postmaster that daemonizes (reparents to init) and the CLI
                // exits within ~1s, so the handle is a corpse almost
                // immediately and killing it does nothing. The postmaster is
                // stopped on exit via `pg0 stop`
                let (mut receiver_postgres, _child) = app
                    .shell()
                    .command(&pg0_bin)
                    // TODO: we used to do this with pg0 0.18.1
                    // but we had to downgrade it because that version does not work on arch
                    // when we have a working current pg0 version, we should pass the pw via the 
                    // env var again
                    // password via env so it does not leak in e.g. ps output
                    //.env("PG0_PASSWORD", pg_password)
                    .arg("start")
                    .arg("--port")
                    .arg(&pg_port)
                    .arg("--username")
                    .arg(&pg_user)
                    .arg("--password")
                    .arg(&pg_password)
                    .arg("--database")
                    .arg(&pg_name)
                    .arg("--name")
                    .arg(&pg_name)
                    .spawn()
                    .expect("Failed to spawn pg0 sidecar");

                // Forward pg0's stdout/stderr to ours.
                tauri::async_runtime::spawn(async move {
                    while let Some(event) = receiver_postgres.recv().await {
                        match event {
                            tauri_plugin_shell::process::CommandEvent::Stdout(bytes) => {
                                print!("[postgres] {}", String::from_utf8_lossy(&bytes));
                            }
                            tauri_plugin_shell::process::CommandEvent::Stderr(bytes) => {
                                eprint!("[postgres] {}", String::from_utf8_lossy(&bytes));
                            }
                            _ => {}
                        }
                    }
                });

                if !wait_until_ready(&conn_str, 60, Duration::from_millis(1000)).await {
                    panic!("pg0 did not become ready within the timeout");
                }

                // Activate pgvector
                let (client, connection) = tokio_postgres::connect(&conn_str, NoTls)
                    .await
                    .expect("failed to connect to pg0 for extension setup");
                tauri::async_runtime::spawn(connection);
                client
                    .batch_execute("CREATE EXTENSION IF NOT EXISTS vector;")
                    .await
                    .expect("failed to create pgvector extension");
                println!("[postgres] pgvector extension ready");
            }
            // END pg0 SIDECAR

            // BEGIN hindsight SIDECAR
            // hindsight-api is a python console-script. In dev we provision it
            // the same way as the python-server: a uv project lives at
            // ../hindsight-sidecar (its pyproject.toml declares the hindsight
            // dependency), and `uv run hindsight-api` auto-syncs the venv on the first invocation
            // stupid, but it works for dev
            // TODO: what's the plan for prod o.o ?
            //
            // Gated on dev mode and [hindsight].enabled
            // pg0 is started above first, because hindsight connects to it.
            //
            // Embeddings reuse our llama-server over its openai-compatible
            // /v1/embeddings, so hindsight pulls no model of its own; the
            // reranker is a local onnx model inside the venv unless
            // [hindsight].reranker_provider is set, in which case we forward
            // the matching HINDSIGHT_API_RERANKER_* env for an external one.
            //
            // Readiness gates: hindsight depends on BOTH pg0 (SQL) and llama
            // (HTTP); we do not spawn it until both answer. It is an in-tree
            // child (process group + kept handle) so killing it reaps the uv
            // wrapper's Python grandchild that the old code orphaned.
            if cfg.dev.mode && cfg.hindsight.enabled {
                let hs_port = cfg.hindsight.port.to_string();
                let hs_db_url = cfg.hindsight.database_url.clone();
                // Embeddings endpoint = our own llama-server's /v1.
                let hs_embeddings_base =
                    format!("http://{}:{}/v1", cfg.inference.host, cfg.inference.port);
                let hs_embeddings_model = cfg.embedding.model_name.clone();
                // Hindsight's LLM (used by verbatim/concise extraction + the
                // observation/consolidation layer) points at the same
                // llama-server, via its chat model. Provider "lmstudio" is an
                // openai-compatible HTTP client that needs no API key (it is in
                // hindsight's _PROVIDERS_WITHOUT_API_KEY) and honors an explicit
                // LLM_BASE_URL override, so it stays fully offline/keyless.
                let hs_llm_base =
                    format!("http://{}:{}/v1", cfg.inference.host, cfg.inference.port);
                let hs_llm_model = cfg.inference.model_name.clone();

                // Optional external reranker. Empty provider => leave this empty
                // and hindsight uses its built-in local onnx reranker. When a
                // provider is set we translate the generic bibliophage knobs
                // into the provider-SPECIFIC env hindsight expects (there is no
                // single generic RERANKER_API_KEY/MODEL/BASE — each provider has
                // its own, verified against hindsight's config.py). tei is the
                // odd one out: it takes only a URL (its "api_base").
                let reranker_env: Vec<(String, String)> =
                    supervisor::build_reranker_env(&cfg.hindsight);

                // Launch via `uv run hindsight-api` in the hindsight-sidecar
                // uv project. Resolved at compile time like the python-server:
                // CARGO_MANIFEST_DIR is this crate (`tauri/`), so the sibling
                // project is at ../hindsight-sidecar. uv auto-syncs the venv on
                // first run and exposes the hindsight-api console-script.
                let hindsight_sidecar_dir = std::path::Path::new(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/../hindsight-sidecar"
                ));

                // The spawn is a closure (captures the resolved env/args) so the
                // healthcheck loop can restart hindsight on failure.
                let hs_spawn: supervisor::SpawnFn = Box::new(move |app: &tauri::AppHandle| {
                    spawn_in_group(
                        app
                            .shell()
                            .command("uv")
                            .current_dir(hindsight_sidecar_dir)
                            .arg("run")
                            .arg("hindsight-api")
                            .arg("--port")
                            .arg(&hs_port)
                            // hindsight reads the rest from env (its documented config
                            // surface), the same way it does inside its docker image.
                            .env("HINDSIGHT_API_DATABASE_URL", &hs_db_url)
                            // LLM = our llama-server. Per-document-type retain
                            // strategies (verbatim for canon, concise for notes) and
                            // the observation/consolidation layer all call an LLM.
                            // Provider "openai" targets any OpenAI-wire endpoint when
                            // given a custom BASE_URL; it needs an API key, so we send
                            // a throwaway (llama-server ignores it) — same shape as the
                            // embeddings wiring below.
                            .env("HINDSIGHT_API_LLM_PROVIDER", "openai")
                            .env("HINDSIGHT_API_LLM_BASE_URL", &hs_llm_base)
                            .env("HINDSIGHT_API_LLM_MODEL", &hs_llm_model)
                            .env("HINDSIGHT_API_LLM_API_KEY", "not-needed")
                            // Embeddings via the "openai" provider pointed at
                            // llama-server's /v1. (NB: the embeddings provider enum is
                            // NOT the same as the LLM one — there is no
                            // "openai-compatible" embeddings provider; "openai" with a
                            // custom BASE_URL is how you target an OpenAI-style
                            // /v1/embeddings endpoint)
                            .env("HINDSIGHT_API_EMBEDDINGS_PROVIDER", "openai")
                            .env("HINDSIGHT_API_EMBEDDINGS_OPENAI_BASE_URL", &hs_embeddings_base)
                            .env("HINDSIGHT_API_EMBEDDINGS_OPENAI_MODEL", &hs_embeddings_model)
                            // reranker_env is empty unless an external provider is
                            // configured, so the default build passes nothing extra.
                            .envs(reranker_env.clone())
                            // llama-server needs no key; send a throwaway so the openai
                            // client in hindsight does not refuse to construct.
                            .env("HINDSIGHT_API_EMBEDDINGS_OPENAI_API_KEY", "not-needed"),
                    )
                });

                // Dependency gates: wait for pg0 (SQL) AND llama (HTTP) before
                // spawning. Startup aborts loudly naming the unready dependency
                // rather than spawning against a backend that is not up.
                if !pg_external && !wait_until_ready(&conn_str, 60, Duration::from_millis(1000)).await {
                    panic!("hindsight dependency not ready: pg0 (database) never became ready");
                }
                if !wait_for_ready(&llama_probe_url, probe_timeout, true, 120, Duration::from_millis(1000)).await {
                    panic!("hindsight dependency not ready: llama.cpp (inference) never became ready");
                }

                // Already-running detection.
                if http_is_ready(&hs_probe_url, probe_timeout, false).await {
                    println!("[hindsight] already up on port {}; reusing, not spawning", cfg.hindsight.port);
                } else {
                    let (receiver, handle) = hs_spawn(&app_handle)
                        .expect("Failed to start hindsight-api sidecar");
                    Supervisor::spawn_log_forward("hindsight".into(), receiver);
                    sup.register(ManagedChild {
                        name: "hindsight".into(),
                        spawn: hs_spawn,
                        probe_url: hs_probe_url.clone(),
                        probe_timeout,
                        probe_require_success: false,
                        handle: Some(handle),
                    }).await;
                }
            } else if cfg.hindsight.enabled {
                println!(
                    "[hindsight] dev mode off; not starting the retrieval sidecar; TODO: figure out how to start in prod"
                );
            } else {
                println!(
                    "[hindsight] [hindsight].enabled=false; not starting the \
                     retrieval sidecar (python-server uses pgvector search)"
                );
            }
            // END hindsight SIDECAR

            // BEGIN python-server (dev)
            // in dev mode, tauri starts the python-server the
            // same way `just dev` does; we expect uv to be present on a dev machine;
            // cwd is set to the python-server directory, so that it looks the same 
            // 
            // The directory is compiled into the dev build in this case which makes figuring
            // out where what is easier; CARGO_MANIFEST_DIR is this crate (`tauri/`), so the
            // sibling python-server sits at `../python-server`. Same trick
            // download.rs uses for the cache dir, so we don't need a config key
            // for a path the repo layout already guarantees (during development)
            //
            // TODO: how do we do this in prod?
            // clean shutdown of the granian process tree is now handled by the
            // supervisor: it is an in-tree child (process group + kept handle),
            // so stopping it reaps granian's reloader workers that the old code
            // orphaned. Readiness wait + reuse handled via its probe below.
            if cfg.dev.mode {
                // tauri/ -> ../python-server (compile-time; dev layout only)
                let python_server_dir =
                    std::path::Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/../python-server"));

                println!(
                    "[python-server] dev mode: starting via uv in {}",
                    python_server_dir.display()
                );

                // The spawn is a closure so the healthcheck loop can restart it.
                let py_spawn: supervisor::SpawnFn = Box::new(move |app: &tauri::AppHandle| {
                    spawn_in_group(
                        app
                            .shell()
                            .command("uv")
                            .current_dir(python_server_dir)
                            .args([
                                "run",
                                "--extra",
                                "dev",
                                "python",
                                "-m",
                                "granian",
                                "--interface",
                                "asgi",
                                "--reload",
                                "bibliophage_server.server:api_server",
                            ]),
                    )
                });

                // Dependency gate: python-server depends on pg0.
                if !pg_external && !wait_until_ready(&conn_str, 60, Duration::from_millis(1000)).await {
                    panic!("python-server dependency not ready: pg0 (database) never became ready");
                }

                // Already-running detection.
                if http_is_ready(&pyserver_probe_url, probe_timeout, false).await {
                    println!("[python-server] already up; reusing, not spawning");
                } else {
                    let (receiver, handle) = py_spawn(&app_handle)
                        .expect("Failed to start python-server (uv run granian) in dev mode");
                    Supervisor::spawn_log_forward("python-server".into(), receiver);
                    sup.register(ManagedChild {
                        name: "python-server".into(),
                        spawn: py_spawn,
                        probe_url: pyserver_probe_url.clone(),
                        probe_timeout,
                        probe_require_success: false,
                        handle: Some(handle),
                    }).await;
                }
            } else {
                println!(
                    "[python-server] dev mode off; TODO: figure out how to start and bundle our python-server (:"
                );
            }
            // END python-server (dev)
            });

            // The healthcheck tasks and the signal handlers must be installed
            // from INSIDE the Tokio runtime context: `tokio::signal::unix::signal`
            // registers with the running reactor and panics ("there is no reactor
            // running") if called from the synchronous part of setup(). Wrap the
            // installs in a block_on so they execute within the runtime; the
            // tasks they spawn outlive it.
            tauri::async_runtime::block_on(async {
            // Periodic healthchecks + restart-on-failure now that every managed
            // child is registered.
            sup.start_healthchecks(app.handle().clone());

            // Close the SIGINT/SIGTERM gap: route an interrupt/termination signal
            // through the SAME orderly-shutdown routine the exit handler uses, so
            // dev Ctrl-C tears everything down cleanly. The routine is idempotent
            // (a once-guard), so a signal racing with ExitRequested — or SIGINT
            // racing with SIGTERM — runs it exactly once. Each signal gets its
            // own waiter task (no tokio::select! macro needed); whichever fires
            // first wins the guard and the others become no-ops.
            let install_signal_shutdown = |sup: Arc<Supervisor>, app: tauri::AppHandle, label: &'static str, fut: std::pin::Pin<Box<dyn std::future::Future<Output = ()> + Send>>| {
                tauri::async_runtime::spawn(async move {
                    fut.await;
                    println!("[supervisor] received {label}");
                    sup.shutdown(&app).await;
                    // After an orderly shutdown triggered by a signal, ask the
                    // app to exit so the process actually terminates.
                    app.exit(0);
                });
            };
            #[cfg(unix)]
            {
                use tokio::signal::unix::{SignalKind, signal};
                let mut sigint = signal(SignalKind::interrupt())
                    .expect("failed to install SIGINT handler");
                let mut sigterm = signal(SignalKind::terminate())
                    .expect("failed to install SIGTERM handler");
                install_signal_shutdown(
                    Arc::clone(&sup),
                    app.handle().clone(),
                    "SIGINT",
                    Box::pin(async move {
                        sigint.recv().await;
                    }),
                );
                install_signal_shutdown(
                    Arc::clone(&sup),
                    app.handle().clone(),
                    "SIGTERM",
                    Box::pin(async move {
                        sigterm.recv().await;
                    }),
                );
            }
            #[cfg(not(unix))]
            {
                install_signal_shutdown(
                    Arc::clone(&sup),
                    app.handle().clone(),
                    "Ctrl-C",
                    Box::pin(async move {
                        let _ = tokio::signal::ctrl_c().await;
                    }),
                );
            }
            });

            Ok(())
        })
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_opener::init())
        // here is where we register the tauri commands that other applications can invoke
        // TODO: this is neat as a demo, but goes against our grpc architecture, and this will not work, if the UI and
        // backend are ever split apart, so this needs to be reworked, unless there is a really compelling reason
        // to use the tauri way
        .invoke_handler(tauri::generate_handler![
            download::download_model,
            download::download_embedding_model
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        // RunEvent closure (instead of Builder::run) so we can run the orderly
        // shutdown on exit. The supervisor stops the in-tree children (process
        // group: graceful SIGTERM, bounded wait, then forced group-kill) in
        // reverse dependency order, then stops pg0 via `pg0 stop` (its postmaster
        // daemonizes out of our process tree — reparents to init — so only the
        // CLI, which finds it via the pidfile, tears it down; never a SIGKILL).
        // We don't care whether we started pg0 this run: if it's up, we stop it.
        // Dev tool.
        //
        // Ctrl-C is caught: the signal handler installed in setup() routes
        // through this same once-guarded shutdown routine, so a dev SIGINT no
        // longer leaks the child processes.
        .run(move |app, event| {
            if let RunEvent::ExitRequested { .. } = event {
                let sup = Arc::clone(&supervisor);
                let app = app.clone();
                tauri::async_runtime::block_on(async move {
                    sup.shutdown(&app).await;
                });
            }
        });
}
