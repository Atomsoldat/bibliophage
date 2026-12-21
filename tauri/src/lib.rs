use tauri::Manager;
use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::CommandEvent;

mod config;
mod download;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // Load the unified backend configuration (bibliophage.toml). This is the
    // single source of truth shared with the Python server: the ports and
    // credentials we start pg0 / llama-server with here must match the ones
    // the Python server connects with, so we pin them all explicitly from
    // this config rather than inheriting either binary's defaults.
    let cfg = config::load().expect("failed to load bibliophage.toml");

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
            let llama = app.path().resolve(
                "llama.cpp/llama-server",
                tauri::path::BaseDirectory::Resource,
            )?;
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

            if pg_external {
                println!(
                    "[postgres] database.external=true, skipping pg0 sidecar spawn \
                     and skipping extension installation; assuming {}:{} is already \
                     provisioned with the required extensions",
                    cfg.database.host, cfg.database.port
                );
            } else {
                // Start pg0 first (long-running server), then
                // install any required extensions as a blocking step, so the rest of
                // tauri does not come up until the database has the required extensions
                // (pgvector itself is bundled and auto-installed on `start` so we don't
                // need the installation code further down for it specifically,
                // but who knows what else we might need later
                let pg0_sidecar_command = app
                    .shell()
                    .sidecar("pg0")
                    .expect("failed to resolve pg0 sidecar")
                    // we pass this as an env var so it does not leak in e.g. ps output
                    .env("PG0_PASSWORD", pg_password)
                    .arg("start")
                    .arg("--port")
                    .arg(&pg_port)
                    .arg("--username")
                    .arg(&pg_user)
                    .arg("--database")
                    .arg(&pg_name)
                    .arg("--name")
                    .arg(&pg_name);

                // receiver is a thing for command events coming out of the sidecar (stdout/err , termination)
                // child is a process handle for the child process; we can use that to e.g. terminate the process
                let (mut receiver_postgres, mut _child_postgres) = pg0_sidecar_command
                    .spawn()
                    .expect("Failed to spawn pg0 sidecar");

                // this ayncronously waits for events coming out of our receiver we  got above
                // so whenever the child process prints stuff to stdout or stderr, we print that to our own stdout/err
                tauri::async_runtime::spawn(async move {
                    while let Some(event) = receiver_postgres.recv().await {
                        match event {
                            CommandEvent::Stdout(bytes) => {
                                print!("[postgres] {}", String::from_utf8_lossy(&bytes));
                            }
                            CommandEvent::Stderr(bytes) => {
                                eprint!("[postgres] {}", String::from_utf8_lossy(&bytes));
                            }
                            // catch-all "do nothing"
                            _ => {}
                        }
                    }
                });

                // BEGIN BLOCKING PG0 EXTENSION INSTALL
                // pgvector is bundled with pg0, but not active by default
                // block until pg0 is accepting connections, then install extensions
                // as a blocking step before setup() returns. Running it inside
                // block_on makes the whole thing synchronous with regard to tauri startup.
                {
                    let handle = app.handle().clone();
                    tauri::async_runtime::block_on(async move {
                        // readiness poll: up to ~30s (60 * 500ms)
                        let mut ready = false;
                        for _ in 0..60 {
                            if let Ok(output) = handle
                                .shell()
                                .sidecar("pg0")
                                .expect("failed to resolve pg0 sidecar")
                                .arg("info")
                                .arg("--name")
                                .arg(&pg_name)
                                .arg("--output")
                                .arg("json")
                                .output()
                                .await
                            {
                                let stdout = String::from_utf8_lossy(&output.stdout);
                                if let Ok(val) =
                                    serde_json::from_str::<serde_json::Value>(&stdout)
                                {
                                    if val.get("running").and_then(|v| v.as_bool())
                                        == Some(true)
                                    {
                                        ready = true;
                                        break;
                                    }
                                }
                            }
                            tokio::time::sleep(std::time::Duration::from_millis(500))
                                .await;
                        }
                        if !ready {
                            panic!("pg0 did not become ready within the timeout");
                        }

                        // blocking extension install. pgvector is already installed in pg0
                        // but must be activated
                        let status = handle
                            .shell()
                            .sidecar("pg0")
                            .expect("failed to resolve pg0 sidecar")
                            .arg("psql")
                            .arg("--name")
                            .arg(&pg_name)
                            .arg("-c")
                            .arg("CREATE EXTENSION IF NOT EXISTS vector;")
                            .status()
                            .await
                            .expect("Failed to execute vector extension creation SQL");
                        if !status.success() {
                            panic!(
                                "pg0 install-extension failed (exit {:?}); aborting startup",
                                status.code()
                            );
                        }
                        println!("[postgres] pgvector extension creation command executed successfully");
                    });
                }
                // END BLOCKING PG0 EXTENSION INSTALL
            }
            // END pg0 SIDECAR

            Ok(())
        })
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_opener::init())
        // here is where we register the tauri commands that other applications can invoke
        // TODO: this is neat as a demo, but goes against our grpc architecture, and this will not work, if the UI and
        // backend are ever split apart, so this needs to be reworked, unless there is a really compelling reason
        // to use the tauri way
        .invoke_handler(tauri::generate_handler![download::download_model])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
