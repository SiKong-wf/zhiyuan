import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig({
  plugins: [vue(), tailwindcss()],
  server: {
    port: 5178,
    proxy: {
      '/api': {
        target: 'http://localhost:8088',
        changeOrigin: true,
      },
      '/ai': {
        target: 'http://localhost:8008',
        changeOrigin: true,
      },
      '/internal': {
        target: 'http://localhost:8008',
        changeOrigin: true,
      },
    },
  },
})
