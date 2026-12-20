use tauri::Manager;
use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::CommandEvent;

mod download;

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // first, we invoke the default constructor
    // all the chained calls are methods on the Builder struct that modify it
    // and then return self, so we can just chain them
    tauri::Builder::default()
        // https://docs.rs/tauri/latest/tauri/struct.Builder.html#method.setup
        // we throw an inline function into the setup() method.
        // it takes a parameter app, which is an app handle
        // so later, this function will be invoked  by tauri and the app handle will be passed
        // and at that point, we can use the app handle to start child processes (:
        .setup(|app| {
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
            let (mut receiver_llama, mut _child_llama) = app
                .shell()
                .command(llama)
                // TODO: make this configurable
                .arg("--models-dir")
                .arg("./sidecars/cache")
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
            // check the port, warn about default credentials in serious setups, etc.
            let sidecar_command = app
                .shell()
                .sidecar("pg0")
                .unwrap()
                .arg("start");
            // receiver is a thing for command events coming out of the sidecar (stdout/err , termination)
            // child is a process handle for the child process; we can use that to e.g. terminate the process
            let (mut receiver_postgres, mut _child_postgres) = sidecar_command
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
