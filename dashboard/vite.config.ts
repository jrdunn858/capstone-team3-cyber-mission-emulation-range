import { fileURLToPath, URL } from 'node:url'

import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import vueDevTools from 'vite-plugin-vue-devtools'

// Build and dev-server settings for the dashboard. https://vite.dev/config/
export default defineConfig({
  plugins: [
    // Compiles .vue single-file components.
    vue(),
    // Adds Vue DevTools to the dev server (not production builds), for inspecting stores.
    vueDevTools(),
  ],
  resolve: {
    alias: {
      // Lets imports use '@/...' for paths under src/, e.g. '@/api/client'.
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    // With mock mode off (npm run dev:api), send API requests to the local backend.
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
})
