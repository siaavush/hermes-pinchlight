import react from '@vitejs/plugin-react';
import {defineConfig} from 'vite';

declare const process: {env: Record<string, string | undefined>};

// Local development only: lets `npm run dev` talk to a running plugin. To sign in, run `hermes pinchlight link` and
// open http://localhost:5173/sign-in#k=CODE, then http://localhost:5173.
const target = process.env.PINCHLIGHT_URL ?? 'http://127.0.0.1:8660';
const plugin = {target};

export default defineConfig({
  plugins: [react()],
  // Committed and shipped with the plugin, so it stays readable for reviewers.
  build: {outDir: '../static', emptyOutDir: true, minify: false, cssMinify: false, chunkSizeWarningLimit: 2000},
  server: {
    proxy: {
      '/sign-in': plugin,
      '/login.js': plugin,
      '/api': plugin,
      '/audio': plugin,
      '/media': plugin,
      '/ws': {...plugin, ws: true},
    },
  },
});
