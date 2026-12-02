import { fileURLToPath, URL } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv } from 'vite';

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  const apiProxyTarget = env.VITE_API_PROXY_TARGET || 'http://127.0.0.1:8787';

  // The daemon binds IPv4. The preview binds IPv6 on the same port so the browser's
  // localhost Host and Origin reach the daemon unchanged and pass its existing checks.
  const controlRoomPort = Number(env.VITE_CONTROL_ROOM_PORT || '8765');
  const controlRoomPreview = mode === 'control-room';
  if (
    controlRoomPreview &&
    (!Number.isInteger(controlRoomPort) || controlRoomPort < 1 || controlRoomPort > 65535)
  ) {
    throw new Error('VITE_CONTROL_ROOM_PORT must be a valid TCP port');
  }

  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target: apiProxyTarget,
          changeOrigin: false,
        },
      },
    },
    preview: controlRoomPreview
      ? {
          host: '::1',
          port: controlRoomPort,
          strictPort: true,
          cors: false,
          headers: {
            'Content-Security-Policy':
              "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
            'Cache-Control': 'no-store',
            'X-Content-Type-Options': 'nosniff',
            'X-Frame-Options': 'DENY',
            'Referrer-Policy': 'no-referrer',
            'Cross-Origin-Opener-Policy': 'same-origin',
            'Cross-Origin-Resource-Policy': 'same-origin',
          },
          proxy: {
            '/api': {
              target: 'http://127.0.0.1:' + controlRoomPort,
              changeOrigin: false,
            },
          },
        }
      : { host: '127.0.0.1', port: 4173, strictPort: true },
  };
});
