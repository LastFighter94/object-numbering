import { defineConfig } from 'vite';

export default defineConfig({
  base: './',
  server: {
    proxy: { '/api': { target: process.env.GIP_PLUGIN_DEV_GATEWAY || 'http://127.0.0.1:1', changeOrigin: false } },
  },
  build: { sourcemap: false },
});
