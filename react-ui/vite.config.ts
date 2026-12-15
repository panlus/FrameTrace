import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { fileURLToPath, URL } from 'node:url';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  base: '/',
  // npm run build supplies a fresh staging path, verifies it, then publishes.
  // A direct vite build is also isolated from the currently working dist.
  build: { license: { fileName: 'assets/third-party-licenses.md' }, outDir: '../frontend/.dist-stage-manual', emptyOutDir: false, sourcemap: false },
  server: {
    host: '127.0.0.1',
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8765',
        changeOrigin: true,
        // Backend rejects cross-origin writes. Keep the browser on loopback;
        // translate the dev Origin to the proxied loopback origin only.
        configure(proxy) {
          proxy.on('proxyReq', (request, incoming) => {
            const origin = incoming.headers.origin;
            if (origin && /^http:\/\/(127\.0\.0\.1|localhost):\d+$/.test(origin)) {
              request.setHeader('Origin', 'http://127.0.0.1:8765');
            }
          });
        },
      },
    },
  },
});
