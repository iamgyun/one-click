import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    // Keep the browser Origin intact for the session API and the desktop relay.
    proxy: {
      '/api/': 'http://127.0.0.1:8000',
      '^/ws/desktop(?:\\?|$)': { target: 'ws://127.0.0.1:8000', ws: true },
    },
  },
});
