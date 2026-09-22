import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  base: '/',
  server: {
    port: 5559,
    strictPort: true,
    allowedHosts: ['bot2.dtempest.online'],
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:5001',
        changeOrigin: true,
      },
      '/auth': {
        target: 'http://127.0.0.1:5001',
        changeOrigin: true,
      },
    },
  },
})
