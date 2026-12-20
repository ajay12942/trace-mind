import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// The built UI is written to ../static and served by codemind-server.
// For UI development: run `codemind start --no-open`, then
//   CODEMIND_API=http://127.0.0.1:<port> npm run dev
export default defineConfig({
  plugins: [react()],
  base: '/',
  build: {
    outDir: '../static',
    emptyOutDir: true,
    chunkSizeWarningLimit: 2500,
  },
  server: {
    proxy: process.env.CODEMIND_API
      ? { '/api': { target: process.env.CODEMIND_API, changeOrigin: true } }
      : undefined,
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
  },
});
