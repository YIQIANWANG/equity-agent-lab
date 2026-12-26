import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          // Reuse the tree-shaken icons without a separate request for each shared icon.
          if (id.includes('/node_modules/lucide-react/')) return 'icons'
        },
      },
    },
  },
})
