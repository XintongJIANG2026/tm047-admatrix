import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { lucideSelectedPlugin } from './lucide-selected.mjs'

export default defineConfig({ plugins: [lucideSelectedPlugin(), react()], server: { port: 5173, strictPort: true, proxy: { '/api': 'http://127.0.0.1:8765' } } })
