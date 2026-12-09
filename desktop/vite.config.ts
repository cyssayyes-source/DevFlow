import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

export default defineConfig({
  base: './',
  plugins: [react()],
  // Electron also emits into dist; rebuilding the renderer must preserve it.
  build: { emptyOutDir: false },
});
