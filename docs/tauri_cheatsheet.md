https://docs.rs/tauri/latest/tauri/all.html
https://docs.rs/tauri-plugin-shell/latest/tauri_plugin_shell/all.html



We are starting llama.cpp as a shell command. This is slightly different from a sidecar (Both end up returning a Command type, which we can then execute)
But using a command made it simpler to park the executable next to its required libraries.
