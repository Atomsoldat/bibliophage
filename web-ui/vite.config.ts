import tailwindcss from '@tailwindcss/vite'
// this plugin tells typescript to treat any imported .vue files as DefineComponent
// (Typescript wants types for everything, hence the name)
// only works for vite itself, hence the additional shims-vue.d.ts declaration file for everything else
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

import vueDevTools from 'vite-plugin-vue-devtools'

// BEGIN TAURI STUFF
import process from 'node:process'
const host = process.env.TAURI_DEV_HOST
// END TAURI STUFF


// https://vite.dev/config/
export default defineConfig({
  plugins: [
    vue(),
    vueDevTools({
      launchEditor: 'codium',
    }),
    tailwindcss(),
  ],
  // BEGIN TAURI STUFF
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: host || false,
    hmr: host ? { protocol: 'ws', host, port: 1421 } : undefined,
    watch: { ignored: ['/src-tauri/'] },
  },
  // END TAURI STUFF
})
