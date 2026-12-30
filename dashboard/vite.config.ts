import { defineConfig } from 'vite'

export default defineConfig({
  // inlined files would need looser page security rules, so everything stays a separate file
  build: { outDir: '../signalbox/dist', emptyOutDir: true, assetsInlineLimit: 0 },
  // npm run dev: pages from Vite, data from Signalbox. changeOrigin stays off so the Origin check still passes.
  server: { proxy: { '/api': { target: 'http://127.0.0.1:8080', changeOrigin: false } } },
})
