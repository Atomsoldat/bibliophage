use std::time::Duration;

use tauri::Manager;
use tauri::RunEvent;
use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::CommandEvent;
// TODO: NoTls sounds like "NoGood"
use tokio_postgres::NoTls;

mod config;
mod download;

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

    // pg0 instance name the exit handler passes to `pg0 stop`. Cloned out of
    // cfg here because the RunEvent closure can't borrow cfg.
    let pg0_instance = cfg.database.name.clone();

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
                    .sidecar("pg0")
                    .expect("failed to resolve pg0 sidecar")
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
                        .sidecar("pg0")
                        .expect("failed to resolve pg0 sidecar")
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
