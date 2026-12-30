import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const api = 'http://127.0.0.1:8010'
export default defineConfig({
  plugins: [react()],
  build: { assetsInlineLimit: 0 }, // la política CSP no admite fuentes incrustadas
  server: { proxy: { '/api': api, '/ingest': api } },
})
