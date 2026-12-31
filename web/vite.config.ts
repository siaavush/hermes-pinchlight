import react from '@vitejs/plugin-react';
import {defineConfig} from 'vite';

declare const process: {env: Record<string, string | undefined>};

// Local development only: lets `npm run dev` talk to a running plugin without the login cookie.
const target = process.env.PINCHLIGHT_URL ?? 'http://127.0.0.1:8660';
const headers = process.env.PINCHLIGHT_TOKEN ? {Authorization: `Bearer ${process.env.PINCHLIGHT_TOKEN}`} : undefined;
const plugin = {target, headers};

export default defineConfig({
  plugins: [react()],
  // Committed and shipped with the plugin, so it stays readable for reviewers.
  build: {outDir: '../static', emptyOutDir: true, minify: false, cssMinify: false, chunkSizeWarningLimit: 2000},
  server: {
    proxy: {
      '/api': plugin,
      '/audio': plugin,
      '/media': plugin,
      '/ws': {...plugin, ws: true},
    },
  },
});
