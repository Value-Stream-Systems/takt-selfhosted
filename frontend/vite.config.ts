import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { fileURLToPath } from 'node:url';

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      input: {
        main: fileURLToPath(new URL('./index.html', import.meta.url)),
        floor: fileURLToPath(new URL('./floor.html', import.meta.url)),
        warehouse: fileURLToPath(new URL('./warehouse.html', import.meta.url)),
        tasks: fileURLToPath(new URL('./tasks.html', import.meta.url)),
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      // dev-only; point at the deployed API when no local backend is running
      '/api': {
        target: process.env.VITE_API_TARGET || 'http://127.0.0.1:8000',
        changeOrigin: true,
        secure: true,
      },
    },
  },
});
