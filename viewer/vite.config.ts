import { defineConfig } from 'vite'

export default defineConfig({
  base: './',
  server: {
    proxy: { '/api/': { target: 'http://127.0.0.1:8785', changeOrigin: true } },
  },
  build: {
    // Bundle the renderer separately so it stays cached across UI edits.
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [{ name: 'maplibre', test: /node_modules[\\/]maplibre-gl[\\/]/ }],
        },
      },
    },
    chunkSizeWarningLimit: 1200,
  },
})
