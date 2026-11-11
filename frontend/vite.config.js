import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// The browser only talks to this dev server; /api and /ws are forwarded to FastAPI.
const backend = process.env.LMW_BACKEND_URL || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [vue()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    strictPort: true,
    proxy: {
      '/api': { target: backend },
      '/ws': { target: backend.replace(/^http/, 'ws'), ws: true },
    },
  },
  preview: { host: '127.0.0.1', port: 4173 },
  test: { environment: 'node', include: ['src/**/*.test.js'] },
})
