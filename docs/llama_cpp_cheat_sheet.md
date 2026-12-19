--ui,  --webui, --no-ui, --no-webui     whether to enable Llama Chat, the built-in chat app
--metrics                               enable prometheus compatible metrics endpoint (default: disabled)
--models-dir PATH                       directory containing models for the router server (default: disabled)



./tauri/sidecars/bin/llama-server-x86_64-unknown-linux-gnu --models-dir ./tauri/sidecars/cache
./tauri/sidecars/bin/llama-server-x86_64-unknown-linux-gnu --list-devices


llama.cpp can fetch models from hf by itself. That seems neat. Maybe we can rely on that instead of building our own code?

see if all required shared libraries are found
```
ldd tauri/sidecars/bin/llama-b13171/libggml-cuda.so
```

We will probably want to increase the context, llama.cpp allows doing that
