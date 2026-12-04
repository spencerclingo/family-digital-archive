import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    host: '0.0.0.0',
    port: 5173,
    proxy: {
      '/stats': 'http://backend:8000',
      '/emails': 'http://backend:8000',
      '/attachments': 'http://backend:8000',
      '/search': 'http://backend:8000',
      '/sync': 'http://backend:8000',
      '/tags': 'http://backend:8000',
      '/backup': 'http://backend:8000',
    },
  },
})
