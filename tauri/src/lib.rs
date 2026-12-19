use tauri::Manager;
use tauri_plugin_shell::ShellExt;
use tauri_plugin_shell::process::CommandEvent;

mod download;

// Learn more about Tauri commands at https://tauri.app/develop/calling-rust/
#[tauri::command]
fn greet(name: &str) -> String {
    format!("Hello, {}! You've been greeted from Rust!", name)
}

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
            let (mut receiver, mut child) = app
                .shell()
                .command(llama)
                .spawn()
                .expect("Failed to start llama.cpp server");

            // BEGIN PREVIOUS SIDECAR ATTEMPT FOR HISTORICAL PURPOSES
            // TODO: robustify the sidecar handling; i.e.:
            // i start and sidecar is still there? -> nuke/reuse, do not recreate
            // i terminate and sidecar is not done shutting down? -> i wait until it is
            //let sidecar_command = app.shell().sidecar("llama-server").unwrap();
            // receiver is a thing for command events coming out of the sidecar (stdout/err , termination)
            // child is a process handle for the child process; we can use that to e.g. terminate the process
            //let (mut receiver, mut child) = sidecar_command
            //  .spawn()
            //  .expect("Failed to spawn llama-server sidecar");
            // END PREVIOUS SIDECAR ATTEMPT FOR HISTORICAL PURPOSES

            // this ayncronously waits for events coming out of our receiver we  got above
            // so whenever the child process prints stuff to stdout or stderr, we print that to our own stdout/err
            tauri::async_runtime::spawn(async move {
                while let Some(event) = receiver.recv().await {
                    match event {
                        CommandEvent::Stdout(bytes) => {
                            print!("[llama-server] {}", String::from_utf8_lossy(&bytes));
                        }
                        CommandEvent::Stderr(bytes) => {
                            eprint!("[llama-server] {}", String::from_utf8_lossy(&bytes));
                        }
                        // catch-all "do nothing"
                        _ => {}
                    }
                }
            });

            Ok(())
        })
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_opener::init())
        .invoke_handler(tauri::generate_handler![greet, download::download_model])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
