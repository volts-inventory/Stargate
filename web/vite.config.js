import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// `npm run build` writes to web/dist, which is exactly where `stargate serve`
// looks by default (see stargate/server.py:default_static_dir).
//
// `npm run dev` proxies /api to a `stargate serve` you start separately, so the
// dev server and the API share an origin. That keeps the browser from ever
// making a cross-origin request to the API — which the server would refuse.
export default defineConfig({
  plugins: [react()],
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    // Assets land in dist/assets/, which the server caches immutably.
    assetsDir: 'assets',
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: process.env.STARGATE_API || 'http://127.0.0.1:8765',
        changeOrigin: false,
      },
    },
  },
})
