/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const API = 'http://127.0.0.1:8760'

// En desarrollo la API corre aparte (`partsmith serve`); instalada, ella misma sirve la web, así
// que no hace falta CORS. La API solo acepta órdenes de su propio origen: el proxy se lo pone.
export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    proxy: { '/api': { target: API, changeOrigin: true, headers: { origin: API } } },
  },
  build: { outDir: '../src/partsmith/static', emptyOutDir: true, chunkSizeWarningLimit: 700 },
  test: { environment: 'node', include: ['src/**/*.test.ts'] },
})
