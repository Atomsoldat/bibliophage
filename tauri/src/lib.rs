use std::time::Duration;

use tauri::RunEvent;
use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::CommandEvent;
// TODO: NoTls sounds like "NoGood"
use tokio_postgres::NoTls;

mod config;
mod download;
mod katamari;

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
fn build_reranker_env(hs: &config::HindsightConfig) -> Vec<(String, String)> {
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
    // Path the exit handler spawns for `pg0 stop`.
    let pg0_bin_for_exit = pg0_bin.clone();

    // first, we invoke the default constructor
    // all the chained calls are methods on the Builder struct that modify it
    // and then return self, so we can just chain them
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

            let llama = llama_server_bin.clone();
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
            let llama_port = cfg.inference.port.to_string();
            let llama_host = cfg.inference.host.clone();
            let llama_models_dir = cfg.inference.models_dir.clone();
            let (mut receiver_llama, mut _child_llama) = app
                .shell()
                .command(llama)
                .arg("--host")
                .arg(&llama_host)
                .arg("--port")
                .arg(&llama_port)
                .arg("--models-dir")
                .arg(&llama_models_dir)
                .arg("--embeddings")
                .spawn()
                .expect("Failed to start llama.cpp server");

            // this ayncronously waits for events coming out of our receiver
            // so whenever the child process prints stuff to stdout or stderr, we print that to our own stdout/err
            tauri::async_runtime::spawn(async move {
                while let Some(event) = receiver_llama.recv().await {
                    match event {
                        CommandEvent::Stdout(bytes) => {
                            print!("[llama.cpp] {}", String::from_utf8_lossy(&bytes));
                        }
                        CommandEvent::Stderr(bytes) => {
                            eprint!("[llama.cpp] {}", String::from_utf8_lossy(&bytes));
                        }
                        // catch-all "do nothing"
                        _ => {}
                    }
                }
            });
            // END llama.cpp BUNDLED APPLICATION

            // BEGIN pg0 SIDECAR
            // TODO: robustify the sidecar handling; i.e.:
            // i start and sidecar is still there? -> nuke/reuse, do not recreate
            // i terminate and sidecar is not done shutting down? -> i wait until it is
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
            let pg_port = cfg.database.port.to_string();
            let pg_user = cfg.database.user.clone();
            let pg_name = cfg.database.name.clone();
            let pg_password = cfg.database.password.clone();
            let pg_external = cfg.database.external;

            let conn_str = format!(
                "host={} port={} user={} password={} dbname={} connect_timeout=2",
                cfg.database.host, pg_port, pg_user, pg_password, pg_name
            );

            // `block_on` because setup() is synchronous but our checks are
            // async, and we *want* startup to wait until the database is
            // confirmed usable before the rest of tauri comes up.
            tauri::async_runtime::block_on(async {
                if pg_external {
                    // Externally managed: don't touch it, just note the choice.
                    println!(
                        "[postgres] database.external=true; assuming {}:{} is already \
                         provisioned (server, credentials, extensions). Skipping pg0.",
                        cfg.database.host, cfg.database.port
                    );
                    return;
                }

                if can_connect(&conn_str).await {
                    println!(
                        "[postgres] Postgres is already answering at {}:{}; \
                         skipping start of pg0 and extension setup",
                        cfg.database.host, cfg.database.port
                    );
                    return;
                }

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
                            CommandEvent::Stdout(bytes) => {
                                print!("[postgres] {}", String::from_utf8_lossy(&bytes));
                            }
                            CommandEvent::Stderr(bytes) => {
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
            });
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
            // TODO: robustify (readiness wait, reuse, clean shutdown)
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
                    build_reranker_env(&cfg.hindsight);

                // Launch via `uv run hindsight-api` in the hindsight-sidecar
                // uv project. Resolved at compile time like the python-server:
                // CARGO_MANIFEST_DIR is this crate (`tauri/`), so the sibling
                // project is at ../hindsight-sidecar. uv auto-syncs the venv on
                // first run and exposes the hindsight-api console-script.
                let hindsight_sidecar_dir = std::path::Path::new(concat!(
                    env!("CARGO_MANIFEST_DIR"),
                    "/../hindsight-sidecar"
                ));

                let (mut receiver_hindsight, mut _child_hindsight) = app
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
                    .envs(reranker_env)
                    // llama-server needs no key; send a throwaway so the openai
                    // client in hindsight does not refuse to construct.
                    .env("HINDSIGHT_API_EMBEDDINGS_OPENAI_API_KEY", "not-needed")
                    .spawn()
                    .expect("Failed to start hindsight-api sidecar");

                // Forward hindsight's stdout/stderr to ours
                tauri::async_runtime::spawn(async move {
                    while let Some(event) = receiver_hindsight.recv().await {
                        match event {
                            CommandEvent::Stdout(bytes) => {
                                print!("[hindsight] {}", String::from_utf8_lossy(&bytes));
                            }
                            CommandEvent::Stderr(bytes) => {
                                eprint!("[hindsight] {}", String::from_utf8_lossy(&bytes));
                            }
                            _ => {}
                        }
                    }
                });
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
            // TODO: readiness wait, clean shutdown of granian process tree on exit
            if cfg.dev.mode {
                // tauri/ -> ../python-server (compile-time; dev layout only)
                let python_server_dir =
                    std::path::Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/../python-server"));

                println!(
                    "[python-server] dev mode: starting via uv in {}",
                    python_server_dir.display()
                );

                let (mut receiver_pyserver, _child_pyserver) = app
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
                    ])
                    .spawn()
                    .expect("Failed to start python-server (uv run granian) in dev mode");

                // Forward the python-server's stdout/stderr to ours.
                tauri::async_runtime::spawn(async move {
                    while let Some(event) = receiver_pyserver.recv().await {
                        match event {
                            CommandEvent::Stdout(bytes) => {
                                print!("[python-server] {}", String::from_utf8_lossy(&bytes));
                            }
                            CommandEvent::Stderr(bytes) => {
                                eprint!("[python-server] {}", String::from_utf8_lossy(&bytes));
                            }
                            _ => {}
                        }
                    }
                });
            } else {
                println!(
                    "[python-server] dev mode off; TODO: figure out how to start and bundle our python-server (:"
                );
            }
            // END python-server (dev)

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
        // RunEvent closure (instead of Builder::run) so we can stop pg0 on
        // exit. pg0 start daemonizes the postmaster (it reparents to init),
        // so nothing in our process tree tears it down — only `pg0 stop`,
        // which finds the postmaster via its pidfile, does. We don't care
        // whether we started it this run: if it's up, we stop it. Dev tool.
        //
        // this does not catch `CTRL + C`-ing the dev process, because that sends
        // a SIGINT, so our cleanup doesn't run
        .run(move |app, event| {
            if let RunEvent::ExitRequested { .. } = event {
                println!("[postgres] stopping pg0 instance {}", pg0_instance);
                let res = tauri::async_runtime::block_on(
                    app.shell()
                        .command(&pg0_bin_for_exit)
                        .arg("stop")
                        .arg("--name")
                        .arg(&pg0_instance)
                        .arg("--timeout")
                        .arg("5")
                        .status(),
                );
                match res {
                    Ok(s) if s.success() => {
                        println!("[postgres] pg0 instance {} stopped", pg0_instance);
                    }
                    Ok(s) => {
                        eprintln!(
                            "[postgres] pg0 stop exited with {:?} for instance {}",
                            s.code(),
                            pg0_instance
                        );
                    }
                    Err(e) => eprintln!("[postgres] pg0 stop failed to run: {}", e),
                }
            }
        });
}
